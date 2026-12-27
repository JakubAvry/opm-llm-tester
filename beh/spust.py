"""Běhy měření (smyčka model -> validátor -> oprava)

Jeden běh:
- model dostane zmrazený prompt a napíše OPL
- validátor OPL zkontroluje
- při chybě E dostane model prompt znovu + svou poslední odpověď + hlášení chyb
- konec prvním OPL bez chyby E, nejvýš 5 volání

Výsledek běhu: vysledky/<folder>/<model>/<styl>/<dokument>_r<opakování>.json
Ukládá se po každém volání, hotové běhy se přeskočí a přerušené se dokončí

Použití:
python beh/spust.py <část>          část z konfigurace/experiment.yaml
--dry-run                           jen vypíše kolik běhů chybí
--max-usd 5                         strop útraty pro toto spuštění
--models x y                        jen tyto modely (stejně --styles, --documents a --runs)
"""

from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import modely
import validator

validator.prepare()
from opmvalid import VERSION, validate

REPO = Path(__file__).resolve().parents[1]

# opravné prompty (nesmí se změnit, modely dostaly přesně tohle)
REPAIR = """{prompt}

Your previous answer (OPL):
<opl>
{opl}
</opl>

The OPL validator (ISO 19450:2024) found these errors:
<errors>
{errors}
</errors>

Correct all the errors and output the complete corrected OPL model only.
"""
REPAIR_NONE = """{prompt}

Your previous answer (OPL):
<opl>
{opl}
</opl>

Your OPL model does not yet conform to ISO 19450:2024. Check it and output the complete corrected OPL model only.
"""


@dataclass
class Run:
    """Jeden běh"""
    model: str
    style: str
    document: str
    repetition: int
    feedback: str | None = None      # none, errors nebo hints (jen pokus se zpětnou vazbou)
    results: str = "behy"            # složka ve vysledky/

    def path(self) -> Path:
        folder = REPO / "vysledky" / self.results
        if self.feedback:
            folder = folder / self.feedback
        return folder / self.model / self.style / f"{self.document}_r{self.repetition}.json"


@dataclass
class Budget:
    """Útrata spuštění v USD"""
    limit: float
    spent: float = 0.0


# soubory běhů

def read_record(path: Path) -> dict | None:
    """Uložený běh"""
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save(path: Path, record: dict) -> None:
    """Uložení běhu (využívá dočasný soubor, při crashi nezůstane napůl zapsaný)"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for _ in range(20):              # na Windows může mít soubor chvíli otevřený jiný program
        try:
            temporary.replace(path)
            return
        except PermissionError:
            time.sleep(0.5)
    raise PermissionError(f"{path} nejde přepsat")


def is_done(run: Run) -> bool:
    record = read_record(run.path())
    return record is not None and record["status"] in ("passed", "failed")


# odpověď modelu a validátor

def remove_opl_tags(text: str) -> str:
    """Bez řádků <opl> a </opl> (modely je opisují z opravného promptu)"""
    return re.sub(r"^[ \t]*</?opl>[ \t]*$", "", text, flags=re.M).strip()


def extract(answer: str) -> str:
    """OPL z odpovědi modelu (bez thinkingu a značek kódu)"""
    answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S)
    code_blocks = re.findall(r"```[^\n`]*\n(.*?)```", answer, flags=re.S)
    if code_blocks:
        answer = "\n".join(block.strip() for block in code_blocks)
    return remove_opl_tags(answer)


def check(opl: str, profile: str) -> dict:
    """Hlášení validátoru a jejich počty"""
    result = validate.check(opl, profile, None)
    keys = ["code", "severity", "line", "column", "sentence", "message", "iso", "hint"]
    entries = []
    for entry in result["entries"]:
        entries.append({key: entry.get(key) for key in keys})

    report = {"sentences": result["sentences"], "unreadable": result["unreadable"]}
    for severity in ("E", "W", "I"):
        report[severity] = sum(entry["severity"] == severity for entry in entries)
    report["entries"] = entries
    return report


def error_lines(report: dict, hints: bool) -> str:
    """Chyby E pro opravný prompt (s radami nebo bez)"""
    lines = []
    for entry in report["entries"]:
        if entry["severity"] != "E":
            continue
        place = "model"
        if entry["line"]:
            place = f"line {entry['line']}, col {entry['column']}"
        line = f"E {entry['code']} {place}:"
        if entry["sentence"]:
            line += f' "{entry["sentence"]}"'
        line += f" {entry['message']}"
        if entry["iso"]:
            line += f" [ISO {entry['iso']}]"
        if hints and entry["hint"]:
            line += f" Fix: {entry['hint']}"
        lines.append(line)
    return "\n".join(lines)


def repair_prompt(prompt: str, last_call: dict, feedback: str | None) -> str:
    """Původní prompt + poslední OPL + zpětná vazba (v měření vždy chyby s radami)"""
    prompt = prompt.rstrip("\n")
    if feedback == "none":
        return REPAIR_NONE.format(prompt=prompt, opl=last_call["opl"])
    errors = error_lines(last_call["report"], hints=feedback != "errors")
    return REPAIR.format(prompt=prompt, opl=last_call["opl"], errors=errors)


# jeden běh

def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_record(run: Run, spec: dict, load: dict | None, prompt: str, config: dict) -> dict:
    """Záznam nového běhu (zatím bez volání)"""
    record = {
        "model": run.model,
        "model_id": spec["model"],
        "provider": spec["provider"],
        "settings": spec.get("settings", {}),
        "quant": spec.get("quant"),
        "load": load,
        "style": run.style,
        "document": run.document,
        "repetition": run.repetition,
        "prompt_sha256": fingerprint(prompt),
        "validator": VERSION,
        "profile": config["validator_profile"],
        "max_calls": config["max_calls"],
        "machine": modely.machine_name(),
        "started": now(),
        "status": "running",
        "calls": [],
    }
    if spec["provider"] == "local":
        record["model_file"] = modely.model_file(spec)
    if run.feedback:
        record["feedback"] = run.feedback
    return record


def first_answer(run: Run, prompt: str, profile: str) -> dict:
    """První odpověď převzatá z hlavního měření (pokus se zpětnou vazbou)"""
    source = Run(run.model, run.style, run.document, run.repetition).path()
    record = read_record(source)
    if record["prompt_sha256"] != fingerprint(prompt):
        raise RuntimeError(f"{source}: běh měl jiný prompt")
    first = record["calls"][0]
    call = {key: first[key] for key in ("seconds", "usage", "finish", "attempts", "raw", "opl")}
    call["n"] = 1
    call["kind"] = "generate"
    call["cost_usd"] = 0.0
    call["error"] = None
    call["reused_from"] = source.relative_to(REPO).as_posix()
    call["cost_usd_original"] = first["cost_usd"]
    call["validator_original"] = record["validator"]
    call["report"] = check(first["opl"], profile)
    return call


def next_call(message: str, number: int, spec: dict, load: dict | None, profile: str) -> dict:
    """Jedno volání modelu a kontrola jeho OPL"""
    result = modely.call(spec, message, modely.max_tokens(spec, message, load), load)
    call = {"n": number, "kind": "generate" if number == 1 else "repair"}
    for key in ("seconds", "usage", "cost_usd", "finish", "error", "attempts"):
        call[key] = result[key]
    call["raw"] = result["text"]
    if not call["error"]:
        call["opl"] = extract(call["raw"])
        call["report"] = check(call["opl"], profile)
    return call


def run_one(run: Run, part: dict, config: dict, budget: Budget) -> dict:
    """Celý běh, vrátí záznam"""
    path = run.path()
    spec = modely.models()[run.model]
    load = modely.load_settings(run.model) if spec["provider"] == "local" else None
    profile = config["validator_profile"]
    prompt = (REPO / "prompty" / run.style / f"{run.document}.txt").read_text(encoding="utf-8")

    record = read_record(path)
    if record is None or record["validator"] != VERSION:      # rozdělaný běh s jiným validátorem začne znovu
        record = new_record(run, spec, load, prompt, config)
        if part.get("reuse_first"):
            record["calls"].append(first_answer(run, prompt, profile))
            save(path, record)
    record["calls"] = [call for call in record["calls"] if not call["error"]]
    calls = record["calls"]

    while len(calls) < config["max_calls"]:
        message = prompt
        if calls:
            if calls[-1]["report"]["E"] == 0:
                break
            message = repair_prompt(prompt, calls[-1], run.feedback)
            if load and len(message) // 4 + 2048 > load["context_length"]:
                record["stopped"] = "repair prompt over the context"      # zacyklená odpověď se stovkami chyb
                print(f"oprava se nevejde do kontextu ({len(message)} znaků), běh končí", flush=True)
                break
        if budget.spent >= budget.limit:
            save(path, record)
            raise SystemExit("Strop útraty dosažen, běhy zastaveny")

        call = next_call(message, len(calls) + 1, spec, load, profile)
        calls.append(call)
        budget.spent += call["cost_usd"]
        if call["error"]:
            record["status"] = "technical_error"
            save(path, record)
            return record
        save(path, record)
        report = call["report"]
        print(f"volání {call['n']}: E {report['E']}, W {report['W']}, vět {report['sentences']}, "
              f"{call['seconds']} s, {call['usage']['output']} tokenů, {call['cost_usd']:.4f} USD", flush=True)

    passed = calls[-1]["report"]["E"] == 0
    record["status"] = "passed" if passed else "failed"
    record["finished"] = now()
    record["calls_to_pass"] = len(calls) if passed else None
    save(path, record)
    return record


# více běhů

def read_experiment() -> dict:
    return modely.read_config("experiment.yaml")


def plan(part: dict, config: dict, args: argparse.Namespace) -> list[Run]:
    """Běhy jedné části"""
    runs = []
    for model in args.models or part["models"]:
        for repetition in range(1, (args.runs or part.get("runs", 1)) + 1):
            for style in args.styles or part["styles"]:
                for document in args.documents or part.get("documents") or config["documents"]:
                    for feedback in part.get("feedback", [None]):
                        runs.append(Run(model, style, document, repetition, feedback, part.get("results", "behy")))
    return runs


def is_ready(model: str) -> bool:
    """Načte local model, u paid modelu zkontroluje key"""
    spec = modely.models()[model]
    if spec["provider"] != "local":
        key = modely.KEYS[spec["provider"]]
        if not os.environ.get(key):
            print(f"!! {model}: chybí klíč {key} (.env), běhy přeskočeny", flush=True)
            return False
        return True
    try:
        print(modely.load_local(spec, modely.load_settings(model)), flush=True)
        return True
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"!! {model}: {error}, běhy přeskočeny", flush=True)
        return False


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    config = read_experiment()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part", choices=list(config["parts"]), metavar="část")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-usd", type=float, default=config["budget_usd"])
    parser.add_argument("--models", nargs="+", choices=list(modely.models()))
    parser.add_argument("--styles", nargs="+")
    parser.add_argument("--documents", nargs="+")
    parser.add_argument("--runs", type=int)
    args = parser.parse_args()

    part = config["parts"][args.part]
    runs = plan(part, config, args)
    todo = [run for run in runs if not is_done(run)]
    print(f"Část {args.part}: {len(runs)} běhů, hotovo {len(runs) - len(todo)}, zbývá {len(todo)}")
    if args.dry_run:
        return 0

    modely.load_env()
    budget = Budget(args.max_usd)
    failures = 0
    ready = {}                       # model -> jde použít
    for run in todo:
        if run.model not in ready:
            ready[run.model] = is_ready(run.model)
        if not ready[run.model]:
            failures += 1
            continue

        name = f"{run.model} | {run.style} | {run.document} | r{run.repetition}"
        if run.feedback:
            name += f" | {run.feedback}"
        print(name, flush=True)
        start = time.time()
        try:
            record = run_one(run, part, config, budget)
        except Exception:            # jeden vadný běh nezastaví ostatní, příště se zkusí znovu
            print(f"!! {name}: pád\n{traceback.format_exc()}", flush=True)
            failures += 1
            continue
        print(f"-> {record['status']}, volání {len(record['calls'])}, {time.time() - start:.0f} s", flush=True)

    print(f"Hotovo, útrata {budget.spent:.4f} USD")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
