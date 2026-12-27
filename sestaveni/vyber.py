"""Výběr položek znalostní báze do promptu

Styly:
- pevný výtah (začátek příručky + tři pevné ukázky)
- text RAG (položky a ukázky nejpodobnější dokumentu)
- graph RAG (položky a ukázky podle rysů dokumentu)

Vše má stejný základ a rozpočet tokenů

Graf je přímo znalostní báze:
- uzly = položky, ukázky z banky a rysy
- hrany = features, links, parent, points_to, corrects_to, illustrates

Zde se určí výběr a pořadí, text z nich skládá baze.py
"""

from __future__ import annotations
import math
from baze import Base, assemble

# základ, který je v každém výběru
CORE_SECTIONS = {"h.1"}
CORE_SUBSECTIONS = {"h.3.6", "h.3.8"}
CORE_ITEMS = {
    "tmpl.agent", "tmpl.instrument", "tmpl.consumption", "tmpl.result", "tmpl.effect", "tmpl.change", "tmpl.states",
    "wording.agent-per-process", "state.names-from-document", "state.created-needs-initial", "state.decision-changes",
    "state.remedy-changes", "scope.only-stated", "scope.in.external-steps",
}
RULE_SECTION = "h.4"
EXAMPLE_SHARE = 0.25     # část rozpočtu pro ukázky

# rysy, které má skoro každý dokument
COMMON_FEATURES = {"human-role", "system-or-tool", "creates-object"}
# rysy, které určují stavbu celého modelu a jejich šablona
STRUCTURE_FEATURES = {"two-levels": "tmpl.zoom", "parallel-steps": "tmpl.zoom-parallel"}
# rysy, které určují chování procesů
BEHAVIOR_FEATURES = {
    "required-state", "conditional-step", "automatic-start", "trigger", "decision-two-outcomes", "alternative-outputs",
    "negative-condition", "alternative-tools", "time-limit", "person-state", "person-starts", "parallel-steps",
    "default-state",
}


# základ a zbytek příručky

def core_ids(base: Base) -> list[str]:
    """Položky pro každý prompt"""
    core = ["h.title", "intro.purpose"]
    for block in base.blocks:
        if block.type == "layout":
            continue
        if block.section in CORE_SECTIONS or block.subsection in CORE_SUBSECTIONS or block.id in CORE_ITEMS:
            core.append(block.id)
    return core
 

def candidates(base: Base) -> list[str]:
    """Položky pro výběr (vše kromě základu)"""
    core = core_ids(base)
    return [block.id for block in base.blocks if block.type != "layout" and block.id not in core]


# pevný výtah

def rank_fixed(base: Base) -> tuple[list[str], list[str]]:
    """Položky v pořadí příručky + pevné ukázky"""
    return candidates(base), base.fixed_examples


# text RAG

def item_text(base: Base, item: str) -> str:
    """Text položky nebo ukázky pro embedding"""
    if item in base.by_id:
        return base.by_id[item].text
    return base.example_text(item)


def cosine(a: list[float], b: list[float]) -> float:
    """Podobnost dvou vektorů (1 = stejný směr)"""
    dot = sum(x * y for x, y in zip(a, b))
    length_a = math.sqrt(sum(x * x for x in a))
    length_b = math.sqrt(sum(x * x for x in b))
    return dot / (length_a * length_b)


def rank_text(base: Base, document_vector: list[float], vectors: dict) -> tuple[list[str], list[str]]:
    """Položky a ukázky od nejpodobnější dokumentu"""
    similarity = {item: cosine(document_vector, vector) for item, vector in vectors.items()}
    items = sorted(candidates(base), key=similarity.get, reverse=True)
    examples = sorted(base.bank, key=similarity.get, reverse=True)
    return items, examples


# graph RAG: hrany

def features_of(base: Base, item: str) -> set[str]:
    """Rysy, ke kterým položka patří"""
    return set(base.raw[item].get("features", []))


def links_of(base: Base, item: str) -> set[str]:
    """Druhy vazeb OPL, kterých se položka týká"""
    return set(base.raw[item].get("links", []))


def targets_of(base: Base, item: str, edges: list[str]) -> set[str]:
    """Položky, na které z položky vedou dané hrany"""
    targets = set()
    for edge in edges:
        value = base.raw[item].get(edge, [])
        if isinstance(value, str):       # parent je jen jeden
            value = [value]
        targets.update(value)
    return targets


# graph RAG: výběr

def score_items(base: Base, features: set[str]) -> dict[str, int]:
    """Body položek podle spojení s rysy dokumentu

    - položka má rys dokumentu (2 + počet společných rysů)
    - vede na ni hrana z takové položky (1)
    - vede z ní hrana na takovou položku (1)
    - týká se stejného druhu vazby jako vybraná šablona (1)
    """
    items = candidates(base)
    direct = {item for item in items if features & features_of(base, item)}
    linked = set()
    links = set()
    for item in direct:
        linked |= targets_of(base, item, ["parent", "points_to", "corrects_to", "illustrates"])
        if item.startswith("tmpl."):
            links |= links_of(base, item)

    scores = {}
    for item in items:
        score = 0
        if item in direct:
            score += 2 + len(features & features_of(base, item))
        if item in linked:
            score += 1
        if targets_of(base, item, ["points_to", "corrects_to", "illustrates"]) & direct:
            score += 1
        if links & links_of(base, item):
            score += 1
        if score > 0:
            scores[item] = score
    return scores


def place_rules(base: Base, items: list[str], features: set[str]) -> list[str]:
    """Pravidla hned za první šablonu, které se týkají"""
    core = core_ids(base)
    suggested = []                       # šablony k rysům dokumentu
    for block in base.blocks:
        if block.type == "template" and features & features_of(base, block.id):
            suggested.append(block.id)

    first = []
    after = {}                           # šablona -> pravidla za ní
    placed = set()
    for block in base.blocks:
        if block.section != RULE_SECTION or block.type != "rule":
            continue
        rule = block.id
        templates = [template for template in suggested if links_of(base, rule) & links_of(base, template)]
        chosen = [item for item in items if item in templates]
        if any(template in core for template in templates):
            first.append(rule)
            placed.add(rule)
        elif chosen:
            after.setdefault(chosen[0], []).append(rule)
            placed.add(rule)

    ordered = first
    for item in items:
        if item not in placed:
            ordered.append(item)
            ordered.extend(after.get(item, []))
    return ordered


def choose_examples(base: Base, items: list[str], features: set[str]) -> list[str]:
    """Ukázky z banky, předvedou co nejvíc vybraných šablon a méně běžných rysů

    Vždy se vezme ta co ukáže nejvíc toho, co ještě chybí
    """
    features = features - COMMON_FEATURES
    missing = features | {item for item in items if item.startswith("tmpl.")}
    pool = list(base.bank)
    examples = []
    while pool:
        ranking = []
        for example in pool:
            shown = features_of(base, example) | targets_of(base, example, ["illustrates"])
            ranking.append((len(shown & missing), len(features_of(base, example) & features), example))
        gain, _, best = max(ranking)
        if gain == 0 and examples:
            break
        examples.append(best)
        pool.remove(best)
        missing -= features_of(base, best) | targets_of(base, best, ["illustrates"])
    return examples


def behavior_first(base: Base, items: list[str], features: set[str]) -> list[str]:
    """Šablony k rysům chování dopředu, aby se vešlo do rozpočtu

    Rys s jednou nebo dvěma šablonami je dá obě a mají přednost, rys s více šablonami dá jen první
    """
    front = set()
    small = set()                        # šablony rysů, které mají nejvýš dvě
    for feature in features & BEHAVIOR_FEATURES:
        templates = []
        for block in base.blocks:
            if block.type == "template" and feature in features_of(base, block.id):
                templates.append(block.id)
        chosen = [item for item in items if item in templates]
        if len(templates) <= 2:
            front.update(chosen)
            small.update(templates)
        else:
            front.update(chosen[:1])

    start = 0
    while start < len(items) and items[start].startswith("rule."):
        start += 1
    rules, others = items[:start], items[start:]
    preferred = [item for item in others if item in front and item in small]
    preferred += [item for item in others if item in front and item not in small]
    return rules + preferred + [item for item in others if item not in front]


def structure_first(items: list[str], features: set[str]) -> list[str]:
    """Šablony pro určení stavby celého modelu"""
    front = [template for feature, template in STRUCTURE_FEATURES.items() if feature in features]
    return front + [item for item in items if item not in front]


def rank_graph(base: Base, features: set[str]) -> tuple[list[str], list[str]]:
    """Položky a ukázky podle rysů dokumentu"""
    scores = score_items(base, features)
    items = sorted(scores, key=scores.get, reverse=True)
    items = place_rules(base, items, features)
    examples = choose_examples(base, items, features)
    items = behavior_first(base, items, features)
    items = structure_first(items, features)
    return items, examples


# složení promptu

def compose(base: Base, items: list[str], examples: list[str], budget: int) -> dict:
    """Základ + položky, pak ukázky do celého rozpočtu"""
    reserve = int(budget * EXAMPLE_SHARE)
    without_examples = assemble(base, items, [], budget - reserve, core=core_ids(base))
    return assemble(base, without_examples["items"], examples, budget)
