"""Přepočet verdiktů (validátorem 2.0.3)

Běhy proběhly s validátorem 2.0 až 2.0.2, po přepočtu jsou všechny modely posouzené stejně
- OPL se vezme znovu ze surové odpovědi modelu (beh/spust.py)
- modely se nevolají

Výstup: analyza/verdikty_2_0_3.json (běh -> seznam volání)
- E, W, sentences, unreadable     počty chyb, varování, vět a nečitelných vět
- codes       kódy chyb E
- places      u každé chyby pořadí věty (null = chyba celého modelu)
- warnings    kódy varování W

Hotové odpovědi jsou v cache (analyza/.mezipamet), stejná odpověď se kontroluje jen jednou

Použití:
python analyza/prepocet.py
--workers 8   kolik odpovědí se kontroluje najednou (default 5)
"""

from __future__ import annotations
import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "beh"))
import validator

VALIDATOR = validator.prepare()
import spust
from opmvalid import VERSION, parser, validate

RESULTS = REPO / "vysledky"
CACHE = REPO / "analyza" / ".mezipamet" / "prepocet.jsonl"
VERDICTS = REPO / "analyza" / "verdikty_2_0_3.json"


@dataclass
class Call:
    """Jedno volání ke kontrole"""
    key: str            # klíč v cache (stejná odpověď = stejný klíč)
    opl: str
    profile: str


# cache

def validator_fingerprint() -> str:
    """Otisk kódu a katalogu validátoru"""
    digest = hashlib.sha256()
    files = sorted((VALIDATOR / "opmvalid").glob("*"))
    files.append(VALIDATOR / "katalog" / "pravidla.yaml")
    for file in files:
        if file.suffix in (".py", ".lark", ".ttl", ".yaml"):
            digest.update(file.read_bytes().replace(b"\r\n", b"\n"))      # stejný otisk na Win i Linuxu
    return digest.hexdigest()[:12]


def read_cache() -> dict:
    """Hotové odpovědi {klíč: verdikt}"""
    done = {}
    if CACHE.exists():
        for line in CACHE.read_text(encoding="utf-8").splitlines():
            key, verdict = json.loads(line)
            done[key] = verdict
    return done


# čtení běhů

def read_runs(fingerprint: str) -> dict:
    """Volání všech hotových běhů {běh: [Call]}"""
    runs = {}
    for path in sorted(RESULTS.rglob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["status"] not in ("passed", "failed"):
            continue
        run = path.relative_to(RESULTS).as_posix()
        runs[run] = []
        for call in record["calls"]:
            opl = spust.extract(call["raw"])
            opl_hash = hashlib.sha256(opl.encode("utf-8")).hexdigest()[:16]
            key = f"{opl_hash}#{record['profile']}#{fingerprint}"
            runs[run].append(Call(key, opl, record["profile"]))
    return runs


# kontrola

def check(call: Call) -> dict:
    """Verdikt jedné odpovědi"""
    report = validate.check(call.opl, call.profile, None)
    errors = [entry for entry in report["entries"] if entry["severity"] == "E"]
    errors.sort(key=lambda entry: entry["code"])
    warnings = [entry["code"] for entry in report["entries"] if entry["severity"] == "W"]

    place_of = {}           # (řádek, věta) -> pořadí věty
    for number, sentence in enumerate(parser.read(call.opl).sentences):
        place_of[sentence.line, sentence.text] = number
    return {
        "validator": VERSION,
        "E": len(errors),
        "W": len(warnings),
        "sentences": report["sentences"],
        "unreadable": report["unreadable"],
        "codes": [error["code"] for error in errors],
        "places": [place_of.get((error["line"], error["sentence"])) for error in errors],
        "warnings": sorted(warnings),
    }


def check_all(calls: list[Call], done: dict, workers: int) -> None:
    """Zkontroluje odpovědi ve více procesech, verdikty přidá do done a do cache"""
    start = time.time()
    CACHE.parent.mkdir(exist_ok=True)
    with open(CACHE, "a", encoding="utf-8") as cache, ProcessPoolExecutor(workers) as pool:
        waiting = {}                 # úloha -> klíč odpovědi
        for call in calls:
            waiting[pool.submit(check, call)] = call.key
        for number, task in enumerate(as_completed(waiting), start=1):
            key = waiting[task]
            done[key] = task.result()
            cache.write(json.dumps([key, done[key]], ensure_ascii=False) + "\n")
            cache.flush()
            if number % 100 == 0 or number == len(calls):
                minutes = (time.time() - start) / 60
                print(f"hotovo {number} z {len(calls)}, {minutes:.0f} min", flush=True)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int, default=5)
    args = parser.parse_args()

    done = read_cache()
    runs = read_runs(validator_fingerprint())
    calls = {}              # klíč -> volání (stejné odpovědi jen jednou)
    for run_calls in runs.values():
        for call in run_calls:
            calls[call.key] = call
    todo = [call for call in calls.values() if call.key not in done]
    todo.sort(key=lambda call: len(call.opl), reverse=True)     # dlouhé první, jinak by se na ně čekalo na konci
    print(f"Běhů {len(runs)}, různých odpovědí {len(calls)}, v cache {len(calls) - len(todo)}, zbývá {len(todo)}",
          flush=True)
    if todo:
        check_all(todo, done, args.workers)

    verdicts = {}
    for run, run_calls in runs.items():
        verdicts[run] = [done[call.key] for call in run_calls]
    VERDICTS.write_text(json.dumps(verdicts, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Zapsáno {VERDICTS.relative_to(REPO).as_posix()}, validátor {VERSION}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
