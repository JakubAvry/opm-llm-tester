"""Rozbor odpovědí

- každá věta OPL dostane druh podle pravidla gramatiky, kterým ji validátor přečetl
- u opravy: kolik chyb zmizelo a přibylo + co se stalo s chybnými větami

Přečtené věty jsou v cache (analyza/.mezipamet/vety.json.gz)
"""

from __future__ import annotations
import difflib
import gzip
import hashlib
import json
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "beh"))
import validator

validator.prepare()
from opmvalid import VERSION, parser

CACHE = REPO / "analyza" / ".mezipamet" / "vety.json.gz"
SIMILAR = 0.6           # od této podobnosti je věta přepsaná, jinak smazaná

# druh věty podle slova ve jménu pravidla gramatiky (platí první shoda)
GROUPS = {
    "Properties (essence, affiliation)": ["property"],
    "Conditions and events": ["cond", "event"],
    "Refinement (in-zoom, unfold)": ["zoom", "unfold", "refine", "diagram"],
    "Invocation and exceptions": ["invocation", "exception"],
    "States and values": ["state", "value"],
    "Structural links": ["aggregation", "exhibition", "gen_", "instance", "tagged"],
    "Procedural links": ["agent", "instrument", "result", "change", "effect", "consumption"],
}
OTHER = "Other"
UNREADABLE = "Unreadable"
PROCESS_LINKS = ["Procedural links", "Conditions and events", "Invocation and exceptions"]


class Sentence(NamedTuple):
    """Jedna věta OPL"""
    line: int
    text: str
    group: str


# čtení vět

def group_of(rule: str | None) -> str:
    """Druh věty podle pravidla gramatiky (None = nečitelná věta)"""
    if rule is None:
        return UNREADABLE
    for group, words in GROUPS.items():
        if any(word in rule.lower() for word in words):
            return group
    return OTHER


def rule_of(tree) -> str:
    """Pravidlo gramatiky, kterým je věta přečtená"""
    while tree.data == "start":
        tree = tree.children[0]
    return str(tree.data)


@lru_cache(maxsize=1)
def cache() -> dict:
    """Přečtené věty {klíč: [(řádek, věta, pravidlo)]}"""
    if CACHE.exists():
        return json.loads(gzip.decompress(CACHE.read_bytes()))
    return {}


def save_cache() -> None:
    CACHE.parent.mkdir(exist_ok=True)
    text = json.dumps(cache(), ensure_ascii=False)
    CACHE.write_bytes(gzip.compress(text.encode("utf-8")))


def sentences(opl: str) -> list[Sentence]:
    """Věty OPL a jejich druhy"""
    key = hashlib.sha1(f"{VERSION}|{opl}".encode("utf-8")).hexdigest()
    if key not in cache():
        rows = []
        for sentence in parser.read(opl).sentences:
            rule = rule_of(sentence.tree) if sentence.ok else None
            rows.append((sentence.line, sentence.text, rule))
        cache()[key] = rows
    return [Sentence(line, text, group_of(rule)) for line, text, rule in cache()[key]]


def groups(opl: str) -> Counter:
    """Počet vět podle druhu"""
    return Counter(sentence.group for sentence in sentences(opl))


def opds(opl: str) -> list[str]:
    """Označení diagramů (SD, SD1, SD1.1)"""
    labels = []
    for line in opl.splitlines():
        match = parser.PARAGRAPH.match(line)
        if match:
            labels.append(match.group(1))
    return labels


# chyby

def errors(call: dict) -> list[dict]:
    """Chyby E z hlášení, které volání dostalo"""
    return [entry for entry in call["report"]["entries"] if entry["severity"] == "E"]


def errors_by_group(opl: str, verdict: dict) -> Counter:
    """Počet chyb E podle druhu věty (dle přepočtu)"""
    rows = sentences(opl)
    counts = Counter()
    for place in verdict["places"]:         # pořadí věty s chybou, None = chyba celého modelu
        counts["Model level" if place is None else rows[place].group] += 1
    return counts


# porovnání dvou odpovědí

def normalized(text: str) -> str:
    """Věta pro porovnání (bez tečky, malými písmeny)"""
    return " ".join(text.split()).rstrip(".").lower()


def normalized_sentences(opl: str) -> list[str]:
    return [normalized(sentence.text) for sentence in sentences(opl)]


def most_similar(sentence: str, candidates: list[str]) -> str | None:
    """Nejpodobnější věta (None = žádná není dost podobná)"""
    best = None
    best_ratio = 0.0
    for candidate in candidates:
        matcher = difflib.SequenceMatcher(None, sentence, candidate)
        if matcher.quick_ratio() < SIMILAR:         # rychlý horní odhad, přesný výpočet je pomalý
            continue
        ratio = matcher.ratio()
        if ratio >= SIMILAR and ratio > best_ratio:
            best = candidate
            best_ratio = ratio
    return best


def repair(before: dict, after: dict) -> dict:
    """Co udělalo jedno opravné volání"""
    codes_before = Counter(error["code"] for error in errors(before))
    codes_after = Counter(error["code"] for error in errors(after))
    old = Counter(normalized_sentences(before["opl"]))
    new = Counter(normalized_sentences(after["opl"]))
    removed = list((old - new).elements())
    added = list((new - old).elements())
    wrong = {normalized(error["sentence"]) for error in errors(before) if error["sentence"]}

    rewritten = 0
    deleted = 0
    candidates = list(added)
    for sentence in removed:
        if sentence not in wrong:
            continue
        replacement = most_similar(sentence, candidates)
        if replacement:
            rewritten += 1
            candidates.remove(replacement)
        else:
            deleted += 1

    return {
        "fixed": (codes_before - codes_after).total(),
        "new": (codes_after - codes_before).total(),
        "removed": len(removed),
        "added": len(added),
        "wrong_rewritten": rewritten,
        "wrong_deleted": deleted,
        "wrong_untouched": sum(sentence in new for sentence in wrong),
    }


def retained(first: dict, last: dict) -> float | None:
    """Podíl vět první odpovědi, které zůstaly v poslední"""
    old = Counter(normalized_sentences(first["opl"]))
    new = Counter(normalized_sentences(last["opl"]))
    if not old:
        return None
    return (old & new).total() / old.total()
