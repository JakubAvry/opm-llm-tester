"""Uložené běhy s verdikty validátoru 2.0.3

Čte vysledky/<složka> a ke každému běhu přidá přepočet (verdikty_2_0_3.json)
- verdikt běhu je podle přepočtu
- běh končí prvním voláním bez chyby E
- hlášení uložená v běhu jsou jen pro rozbor oprav

Dále popisky modelů a stylů do grafů a druhy chyb podle kapitol normy

Použití:
import data
runs = data.read_runs("behy")
"""

from __future__ import annotations
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import yaml
import rozbor           # zpřístupní validátor
import validator

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "vysledky"
VERDICTS = REPO / "analyza" / "verdikty_2_0_3.json"

# popisky modelů (sorted stejně jako v grafu)
MODEL_LABEL = {
    "qwen35-0.8b": "Qwen3.5 0.8B",
    "qwen35-2b": "Qwen3.5 2B",
    "qwen35-2b-think": "Qwen3.5 2B thinking",
    "qwen35-2b-think-long": "Qwen3.5 2B thinking (long output)",
    "qwen35-4b": "Qwen3.5 4B",
    "qwen35-4b-think": "Qwen3.5 4B thinking",
    "qwen35-4b-think-long": "Qwen3.5 4B thinking (long output)",
    "qwen35-9b": "Qwen3.5 9B",
    "qwen35-9b-think": "Qwen3.5 9B thinking",
    "qwen35-27b": "Qwen3.5 27B",
    "qwen4-35b": "Qwen4 35B",
    "qwen4-35b-think": "Qwen4 35B thinking high (LM Studio)",
    "qwen4-35b-low": "Qwen4 35B thinking low",
    "qwen4-35b-high": "Qwen4 35B thinking high",
    "gemma4-e2b": "Gemma 4 2B",
    "gemma4-e2b-think": "Gemma 4 2B thinking",
    "gemma4-e4b": "Gemma 4 4B",
    "gemma4-e4b-think": "Gemma 4 4B thinking",
    "gemma4-12b": "Gemma 4 12B",
    "gemma4-31b": "Gemma 4 31B",
    "gemini4h": "Gemini 4 Hydrogen",
    "sol62": "GPT Sol 6.2",
    "sonnet55": "Claude Sonnet 5.5",
}
STYLE_LABEL = {
    "bare": "bare prompt",
    "examples": "examples",
    "metamodel": "full metamodel",
    "fixed_extract": "fixed extract",
    "text_rag": "text RAG",
    "graph_rag": "graph RAG",
    "graph_rag_qwen4": "graph RAG, features by Qwen4",
}

# druh chyby podle článku normy
THINGS = "Things & names (6-7)"
PROCEDURAL = "Procedural links (8-9.4)"
CONTROL = "Control links (9.5)"
STRUCTURAL = "Structural links (10)"
LOGIC = "Multiplicity, logic, paths (11-13)"
REFINEMENT = "Refinement & OPD tree (14)"
OTHER = "Other"
UNREADABLE = "Unreadable sentence (cause unknown)"
KIND_BY_ARTICLE = {
    "6": THINGS,
    "7": THINGS,
    "8": PROCEDURAL,
    "9.1": PROCEDURAL,
    "9.2": PROCEDURAL,
    "9.3": PROCEDURAL,
    "9.4": PROCEDURAL,
    "9.5": CONTROL,
    "10": STRUCTURAL,
    "11": LOGIC,
    "12": LOGIC,
    "13": LOGIC,
    "14": REFINEMENT,
}

# pravidla, která validátor kontroluje jen v OPL s odstavci diagramů (SD:, SD1:)
PARAGRAPH_RULES = {
    "OPM-14-051", "OPM-14-061", "OPM-14-062", "OPM-14-066", "OPM-14-067", "OPM-14-068", "OPM-14-069",
    "OPM-14-076", "OPM-14-078", "OPM-14-079", "OPM-14-086", "OPM-14-091", "OPM-14-094", "OPM-B-002",
}


@dataclass
class SavedRun:
    """Jeden uložený běh"""
    name: str               # cesta ve složce bez přípony (model/styl/dokument_r1)
    record: dict            # celý záznam z vysledky/
    calls: list[dict]       # volání po první správnou odpověď
    verdicts: list[dict]    # přepočet těchto volání
    passed: bool            # poslední volání je bez chyby E


# čtení běhů

@lru_cache(maxsize=1)
def all_verdicts() -> dict:
    """Přepočet všech běhů {běh: [verdikt volání]}"""
    return json.loads(VERDICTS.read_text(encoding="utf-8"))


def calls_needed(verdicts: list[dict]) -> int:
    """Počet volání po první správnou odpověď (bez správné odpovědi všechna)"""
    for number, verdict in enumerate(verdicts, start=1):
        if verdict["E"] == 0:
            return number
    return len(verdicts)


def read_runs(folder: str) -> list[SavedRun]:
    """Hotové běhy jedné složky z vysledky/"""
    runs = []
    for path in sorted((RESULTS / folder).rglob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["status"] not in ("passed", "failed"):
            continue
        key = path.relative_to(RESULTS).as_posix()
        if key not in all_verdicts():
            raise SystemExit(f"Běh {key} není v přepočtu, spusť python analyza/prepocet.py")
        name = path.relative_to(RESULTS / folder).with_suffix("").as_posix()
        count = calls_needed(all_verdicts()[key])
        verdicts = all_verdicts()[key][:count]
        passed = verdicts[-1]["E"] == 0
        runs.append(SavedRun(name, record, record["calls"][:count], verdicts, passed))
    return runs


# modely a dokumenty

@lru_cache(maxsize=1)
def models() -> dict:
    """Modely z konfigurace/modely.yaml"""
    return yaml.safe_load((REPO / "konfigurace" / "modely.yaml").read_text(encoding="utf-8"))["models"]


def model_order(model: str) -> int:
    """Pořadí modelu v grafech"""
    return list(MODEL_LABEL).index(model)


def document_number(document: str) -> int:
    return int(document.removeprefix("case"))


def chart_order(run: SavedRun) -> tuple:
    """Klíč řazení běhů (model, styl, dokument, opakování)"""
    record = run.record
    return model_order(record["model"]), record["style"], document_number(record["document"]), record["repetition"]


def word_count(document: str) -> int:
    """Počet slov dokumentu"""
    path = next((REPO / "dokumenty").glob(f"{document}_*.md"))
    return len(path.read_text(encoding="utf-8").split())


# druhy chyb

@lru_cache(maxsize=1)
def articles() -> dict:
    """Článek normy ke každému pravidlu validátoru {kód: článek}"""
    path = validator.folder() / "katalog" / "pravidla.yaml"
    rules = yaml.safe_load(path.read_text(encoding="utf-8"))["rules"]
    return {rule["id"]: str(rule["iso"]) for rule in rules}


def error_kind(code: str) -> str:
    """Druh chyby (kapitola normy do které patří porušené pravidlo)"""
    if code in ("SYNTAX", "EMPTY"):
        return UNREADABLE
    article = articles().get(code, "")
    for prefix, kind in KIND_BY_ARTICLE.items():
        if article == prefix or article.startswith(prefix + "."):
            return kind
    return OTHER
