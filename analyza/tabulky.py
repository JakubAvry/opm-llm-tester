"""Tabulky z uložených běhů (analyza/data/*.csv), čte je notebook grafy.ipynb

Hlavní měření (vysledky/behy)
- behy.csv      běhy: model, styl, dokument, výsledek, počty chyb, čas, tokeny, cena
- volani.csv        volání: chyby podle přepočtu, čas, tokeny
- chyby.csv     kódy chyb E v každém volání
- prvni_chyby.csv       kódy chyb E první odpovědi podle přepočtu
- konstrukce.csv        druhy vět první odpovědi a chyby v nich
- opravy.csv        opravná volání: opravené a nové chyby, odebrané a přidané věty
- opravy_chyb.csv       každá chybná věta: co s ní oprava udělala a jak dopadla

Další měření
- nove.csv      neviděné dokumenty
- graphrag_lokalne.csv      graph RAG s rysy od Qwen4
- rysy.csv      rysy dokumentů od Sol a od Qwen4
- pokus.csv, pokus_volani.csv, pokus_opravy_chyb.csv        pokus se zpětnou vazbou (none, errors, hints)
- kalibrace.csv     stejné běhy na dvou strojích

- log_behu.md     log hlavního měření (každý běh volání po volání)

- výsledky běhů dle přepočtu (validátor 2.0.3)
- průběh oprav dle hlášení, která model dostal

Použití:
python analyza/tabulky.py
"""

from __future__ import annotations
import csv
import json
import sys
from collections import Counter
import data
import rozbor
import spust
from data import SavedRun

TABLES = data.REPO / "analyza" / "data"
LOG = data.REPO / "analyza" / "log_behu.md"
FEEDBACK_LABEL = {"none": "A: not yet correct", "errors": "B: errors", "hints": "C: errors + hints"}
DEFAULT_VALUES = "OPM-7-017"        # varování na výchozí hodnoty, které píše OPCloud (physical, systemic)


# pomocné funkce

def write(name: str, rows: list[dict]) -> None:
    """Zapíše tabulku analyza/data/<name>.csv"""
    TABLES.mkdir(exist_ok=True)
    with open(TABLES / f"{name}.csv", "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def collect(rows_of, runs: list[SavedRun]) -> list[dict]:
    """Řádky všech běhů za sebou"""
    rows = []
    for run in runs:
        rows.extend(rows_of(run))
    return rows


def total(calls: list[dict], key: str) -> float:
    return sum(call[key] for call in calls)


def tokens(calls: list[dict], kind: str) -> int:
    return sum(call["usage"][kind] for call in calls)


def errors_per_100(verdict: dict) -> float:
    """Chyby E na 100 vět"""
    return round(100 * verdict["E"] / max(verdict["sentences"], 1), 3)


# běhy

def model_columns(model: str) -> dict:
    return {"model": model, "label": data.MODEL_LABEL[model], "order": data.model_order(model)}


def has_thinking(spec: dict) -> bool:
    return bool(spec.get("settings", {}).get("thinking"))


def model_group(spec: dict) -> str:
    if spec["provider"] != "local":
        return "flagship"
    return "local + thinking" if has_thinking(spec) else "local"


def warnings_without_defaults(verdict: dict) -> int:
    """Varování W bez výchozích hodnot OPCloudu"""
    return sum(code != DEFAULT_VALUES for code in verdict["warnings"])


def richness(opl: str) -> dict:
    """Bohatost modelu (druhy vět, počet diagramů a hloubka rozkladu)"""
    groups = set(rozbor.groups(opl)) - {rozbor.UNREADABLE, rozbor.OTHER}
    depths = [0]
    for opd in rozbor.opds(opl):
        if opd != "SD":
            depths.append(opd.count(".") + 1)       # SD1 = 1, SD1.1 = 2
    return {
        "final_kinds": len(groups),
        "final_opds": len(rozbor.opds(opl)),
        "final_depth": max(depths),
    }


def run_row(run: SavedRun) -> dict:
    """Řádek behy.csv"""
    record = run.record
    calls = run.calls
    first, last = calls[0], calls[-1]
    first_verdict, last_verdict = run.verdicts[0], run.verdicts[-1]
    spec = data.models()[record["model"]]
    final_groups = rozbor.groups(last["opl"])
    kept = rozbor.retained(first, last) if len(calls) > 1 else None

    row = {
        "run": run.name,
        **model_columns(record["model"]),
        "machine": record["machine"],
        "family": spec["family"],
        "params": spec.get("params_b"),
        "group": model_group(spec),
        "thinking": int(has_thinking(spec)),
        "style": record["style"],
        "style_label": data.STYLE_LABEL[record["style"]],
        "doc": record["document"],
        "words": data.word_count(record["document"]),
        "rep": record["repetition"],
        "passed": int(run.passed),
        "calls": len(calls),
        "calls_to_pass": len(calls) if run.passed else None,
        "first_ok": int(first_verdict["E"] == 0),
        "first_E": first_verdict["E"],
        "first_sent": first_verdict["sentences"],
        "first_E100": errors_per_100(first_verdict),
        "final_E": last_verdict["E"],
        "final_W": last_verdict["W"],
        "final_Wnd": warnings_without_defaults(last_verdict),
        "final_E100": errors_per_100(last_verdict),
        "final_sent": last_verdict["sentences"],
        "final_linked": int(any(group in final_groups for group in rozbor.PROCESS_LINKS)),
        "first_ok_same": int(set(first_verdict["codes"]) <= data.PARAGRAPH_RULES),
        "retained": None if kept is None else round(kept, 3),
        "cost": round(total(calls, "cost_usd"), 5),
        "first_cost": round(first["cost_usd"], 5),
        "seconds": round(total(calls, "seconds"), 1),
        "tokens_in": tokens(calls, "input"),
        "tokens_out": tokens(calls, "output"),
        "tokens_reasoning": tokens(calls, "reasoning"),
        "first_reasoning": first["usage"]["reasoning"],
        "final_kinds": None,
        "final_opds": None,
        "final_depth": None,
    }
    if run.passed:
        row.update(richness(last["opl"]))
    return row


# volání a chyby

def call_rows(run: SavedRun) -> list[dict]:
    """Řádky volani.csv"""
    rows = []
    for number, (call, verdict) in enumerate(zip(run.calls, run.verdicts), start=1):
        rows.append({
            "run": run.name,
            "call": number,
            "kind": "generate" if number == 1 else "repair",
            "E": verdict["E"],
            "sentences": verdict["sentences"],
            "seconds": call["seconds"],
            "tokens_out": call["usage"]["output"],
            "reasoning": call["usage"]["reasoning"],
        })
    return rows


def error_rows(run: SavedRun) -> list[dict]:
    """Řádky chyby.csv"""
    rows = []
    for number, call in enumerate(run.calls, start=1):
        codes = Counter(error["code"] for error in rozbor.errors(call))
        for code, count in codes.items():
            rows.append({"run": run.name, "call": number, "code": code, "kind": data.error_kind(code), "count": count})
    return rows


def first_error_rows(run: SavedRun) -> list[dict]:
    """Řádky prvni_chyby.csv"""
    rows = []
    for code, count in Counter(run.verdicts[0]["codes"]).items():
        rows.append({"run": run.name, "code": code, "kind": data.error_kind(code), "count": count})
    return rows


def construct_rows(run: SavedRun) -> list[dict]:
    """Řádky konstrukce.csv"""
    opl = spust.extract(run.calls[0]["raw"])            # stejný text jako v přepočtu
    sentences = rozbor.groups(opl)
    errors = rozbor.errors_by_group(opl, run.verdicts[0])
    rows = []
    for group in sorted(set(sentences) | set(errors)):
        rows.append({"run": run.name, "construct": group, "sentences": sentences[group], "errors": errors[group]})
    return rows


# opravy

def repair_rows(run: SavedRun) -> list[dict]:
    """Řádky opravy.csv"""
    rows = []
    for number in range(1, len(run.calls)):
        change = rozbor.repair(run.calls[number - 1], run.calls[number])
        row = {"run": run.name, "call": number + 1}
        for key in ("fixed", "new", "removed", "added"):
            row[key] = change[key]
        rows.append(row)
    return rows


def codes_by_sentence(call: dict) -> dict:
    """Kódy chyb E u každé věty {věta: {kódy}}"""
    codes = {}
    for error in rozbor.errors(call):
        if error["sentence"]:
            codes.setdefault(rozbor.normalized(error["sentence"]), set()).add(error["code"])
    return codes


def repaired_error_rows(run: SavedRun) -> list[dict]:
    """Řádky opravy_chyb.csv"""
    rows = []
    for number in range(1, len(run.calls)):
        before, after = run.calls[number - 1], run.calls[number]
        old = Counter(rozbor.normalized_sentences(before["opl"]))
        new = Counter(rozbor.normalized_sentences(after["opl"]))
        added = list((new - old).elements())
        codes_after = codes_by_sentence(after)

        for error in rozbor.errors(before):
            if not error["sentence"]:
                continue
            sentence = rozbor.normalized(error["sentence"])
            if sentence in new:
                action = "untouched"
                result_sentence = sentence
            else:
                result_sentence = rozbor.most_similar(sentence, added)
                action = "rewritten" if result_sentence else "deleted"

            codes = codes_after.get(result_sentence, set())
            if action == "deleted":
                result = "deleted"
            elif error["code"] in codes:
                result = "same error"
            elif codes:
                result = "other error"
            else:
                result = "clean"
            rows.append({
                "run": run.name,
                "call": number,
                "code": error["code"],
                "kind": data.error_kind(error["code"]),
                "action": action,
                "result": result,
                "after_codes": " ".join(sorted(codes)),
            })
    return rows


# log běhů (log_behu.md)

def run_log(run: SavedRun) -> list[str]:
    """Jeden běh volání po volání"""
    record = run.record
    title = [data.MODEL_LABEL[record["model"]], data.STYLE_LABEL[record["style"]], record["document"],
             f"běh {record['repetition']}"]
    result = "správně" if run.passed else "nesprávně"
    header = f"## {' · '.join(title)}: {result} po {len(run.calls)} voláních"
    if record["status"] == "passed" and not run.passed:
        header += " (podle validátoru 2.0 správně, proto běh skončil)"
    if run.passed and run.calls[-1]["report"]["E"] > 0:
        header += " (původní validátor ještě hlásil chyby)"

    lines = [header, ""]
    for number, call in enumerate(run.calls, start=1):
        report = call["report"]
        line = f"{number}. E {report['E']}, W {report['W']}, vět {report['sentences']}"
        codes = Counter(error["code"] for error in rozbor.errors(call))
        if codes:
            line += ": " + ", ".join(f"{code} x{count}" for code, count in codes.most_common())
        if number > 1:
            change = rozbor.repair(run.calls[number - 2], call)
            line += (f" · opraveno {change['fixed']}, nově {change['new']}; "
                     f"chybné věty přepsané {change['wrong_rewritten']}, smazané {change['wrong_deleted']}, "
                     f"ponechané {change['wrong_untouched']}; "
                     f"vět odebráno {change['removed']}, přidáno {change['added']}")
        lines.append(line)
    lines.append("")
    return lines


def write_log(runs: list[SavedRun]) -> None:
    lines = [
        "# Log běhů hlavního měření",
        "",
        "Každý běh po voláních: chyby E (kódy), varování W, počet vět",
        "",
        "U oprav: co se opravilo, co nově vzniklo a co se stalo s chybnými větami",
        "",
        "Výsledek v nadpisu je podle validátoru 2.0.3, chyby u volání podle hlášení, která model dostal",
        "",
    ]
    for run in runs:
        lines += run_log(run)
    LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")


# pokus se zpětnou vazbou

def experiment_row(run: SavedRun) -> dict:
    """Řádek pokus.csv"""
    record = run.record
    first_cost = run.calls[0]["cost_usd_original"]
    return {
        "run": run.name,
        "pair": run.name.removeprefix(record["feedback"] + "/"),
        "feedback": record["feedback"],
        "feedback_label": FEEDBACK_LABEL[record["feedback"]],
        **model_columns(record["model"]),
        "style": record["style"],
        "style_label": data.STYLE_LABEL[record["style"]],
        "doc": record["document"],
        "rep": record["repetition"],
        "machine": record["machine"],
        "passed": int(run.passed),
        "calls": len(run.calls),
        "calls_to_pass": len(run.calls) if run.passed else None,
        "first_E": run.verdicts[0]["E"],
        "final_E": run.verdicts[-1]["E"],
        "cost": round(first_cost + total(run.calls, "cost_usd"), 5),
        "seconds": round(total(run.calls, "seconds"), 1),
    }


def experiment_call_rows(run: SavedRun) -> list[dict]:
    """Řádky pokus_volani.csv"""
    feedback = run.record["feedback"]
    rows = []
    previous = None
    for number, (call, verdict) in enumerate(zip(run.calls, run.verdicts), start=1):
        opl = call["opl"].strip()
        rows.append({
            "run": run.name,
            "pair": run.name.removeprefix(feedback + "/"),
            "feedback": feedback,
            "call": number,
            "E": verdict["E"],
            "sentences": verdict["sentences"],
            "seconds": call["seconds"],
            "tokens_out": call["usage"]["output"],
            "cost": call["cost_usd"],
            "same_as_previous": int(opl == previous),
        })
        previous = opl
    return rows


def experiment_error_rows(run: SavedRun) -> list[dict]:
    """Řádky pokus_opravy_chyb.csv"""
    rows = repaired_error_rows(run)
    for row in rows:
        row["feedback"] = run.record["feedback"]
    return rows


# ostatní tabulky

def calibration_rows() -> list[dict]:
    """Řádky kalibrace.csv"""
    cloud = data.read_runs("kalibrace_gcp")
    measurement = {run.name: run for run in data.read_runs("behy")}
    experiment = {run.name: run for run in data.read_runs("pokus_hlaseni")}
    rows = []
    for run in cloud:
        sources = {
            "gcp1": run,
            "pc1 measurement": measurement[run.name],
            "pc1 variant C": experiment[f"hints/{run.name}"],
        }
        for source, same_run in sources.items():
            first_verdict = same_run.verdicts[0]
            rows.append({
                "pair": run.name,
                "source": source,
                "machine": same_run.record["machine"],
                "doc": same_run.record["document"],
                "rep": same_run.record["repetition"],
                "passed": int(same_run.passed),
                "calls": len(same_run.calls),
                "first_E": first_verdict["E"],
                "first_sentences": first_verdict["sentences"],
                "seconds": round(total(same_run.calls, "seconds"), 1),
                "tokens_out": tokens(same_run.calls, "output"),
            })
    return rows


def feature_rows() -> list[dict]:
    """Řádky rysy.csv"""
    prompts = data.REPO / "prompty"
    documents = [path.stem for path in (prompts / "graph_rag_qwen4").glob("*.txt")]
    rows = []
    for document in sorted(documents, key=data.document_number):
        features = {}
        texts = {}
        for style in ("graph_rag", "graph_rag_qwen4"):
            record = json.loads((prompts / "zaznamy_vyberu" / f"{style}_{document}.json").read_text(encoding="utf-8"))
            features[style] = set(record["features"])
            texts[style] = (prompts / style / f"{document}.txt").read_text(encoding="utf-8")
        sol, qwen4 = features["graph_rag"], features["graph_rag_qwen4"]
        rows.append({
            "doc": document,
            "sol": len(sol),
            "qwen4": len(qwen4),
            "shared": len(sol & qwen4),
            "jaccard": round(len(sol & qwen4) / len(sol | qwen4), 3),
            "same_prompt": int(texts["graph_rag"] == texts["graph_rag_qwen4"]),
            "only_sol": " ".join(sorted(sol - qwen4)),
            "only_qwen4": " ".join(sorted(qwen4 - sol)),
        })
    return rows


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")

    runs = sorted(data.read_runs("behy"), key=data.chart_order)
    write("behy", [run_row(run) for run in runs])
    write("volani", collect(call_rows, runs))
    write("chyby", collect(error_rows, runs))
    write("prvni_chyby", collect(first_error_rows, runs))
    write("konstrukce", collect(construct_rows, runs))
    write("opravy", collect(repair_rows, runs))
    write("opravy_chyb", collect(repaired_error_rows, runs))
    write_log(runs)
    print(f"hlavní měření: {len(runs)} běhů", flush=True)

    experiment = data.read_runs("pokus_hlaseni")
    write("pokus", [experiment_row(run) for run in experiment])
    write("pokus_volani", collect(experiment_call_rows, experiment))
    write("pokus_opravy_chyb", collect(experiment_error_rows, experiment))
    print(f"pokus se zpětnou vazbou: {len(experiment)} běhů", flush=True)

    unseen = sorted(data.read_runs("nove_dokumenty"), key=data.chart_order)
    write("nove", [run_row(run) for run in unseen])
    local_features = sorted(data.read_runs("graph_rag_lokalne"), key=data.chart_order)
    write("graphrag_lokalne", [run_row(run) for run in local_features])
    write("rysy", feature_rows())
    write("kalibrace", calibration_rows())

    rozbor.save_cache()
    print("Zapsáno analyza/data/*.csv a analyza/log_behu.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
