"""Věrnost obsahu (kolik z textu dokumentu je v generated OPL)

Porovnává OPL s referencí dokumentu (dokumenty/reference, ruční anotace)
- PET: activities označené v textu, jejich data a performers
- BPMN: tasks nakresleného modelu, performer = lane

Pro první a poslední odpověď každého běhu:
- activities, matched       activities z reference, z toho nalezené v modelu
- perf_n, perf_ok       nalezené activities s performerem, z toho se správným
- steps, steps_matched      steps modelu (procesy bez rozkladu), z toho odpovídající nějaké activity
- actors, actors_found      actors z reference, z toho nalezené mezi objects modelu

Párování activities a steps je podle slov (slova.py), pro všechny modely stejné
Steps a objects přečtených OPL jsou v cache (analyza/.mezipamet/vernost.jsonl)

Použití:
python analyza/vernost.py       zapíše analyza/data/vernost.csv
"""

from __future__ import annotations
import csv
import hashlib
import json
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import data
import slova
import spust
from opmvalid import VERSION, parser, rdf
from rdflib import RDF

REFERENCES = data.REPO / "dokumenty" / "reference"
TABLE = data.REPO / "analyza" / "data" / "vernost.csv"
CACHE = data.REPO / "analyza" / ".mezipamet" / "vernost.jsonl"
SOURCES = {                         # složka ve vysledky/ -> označení v tabulce
    "behy": "measurement",
    "pokus_hlaseni": "experiment",
    "nove_dokumenty": "unseen",
    "graph_rag_lokalne": "local_features",
}


@dataclass
class Activity:
    """Activity z reference"""
    verb: str
    data: str
    performer: str
    verbs: set[str]                 # kořeny slov pro porovnání
    data_words: set[str]
    performer_words: set[str]


@dataclass
class Step:
    """Step modelu (proces, který se dál nerozkládá)"""
    name: str
    words: set[str]
    verbs: set[str]
    performer_words: set[str]       # agents a instruments


@dataclass
class Reference:
    """Reference jednoho dokumentu"""
    activities: list[Activity]
    actors: list[str]


@dataclass
class Answer:
    """První nebo poslední odpověď běhu"""
    run: data.SavedRun
    source: str
    answer: str                     # first nebo final
    errors: int
    opl: str


# reference

def make_activity(verb: str, data: str, performer: str, more_verbs: list[str]) -> Activity:
    more = {slova.stem(word) for word in more_verbs}
    return Activity(verb, data, performer, slova.activity_verbs(verb, data) | more,
                    slova.content_words(data) - more, slova.content_words(performer))


def read_pet(path: Path) -> Reference:
    """Reference z PET"""
    document = json.loads(path.read_text(encoding="utf-8"))
    activities = [make_activity(item["verb"], item["data"], item["performer"], []) for item in document["activities"]]
    return Reference(activities, document["actors"])


def task_activity(name: str, lane: str) -> Activity:
    """BPMN task jako activity (první slovo = sloveso, zbytek = data)"""
    words = name.split()
    verb_length = 1
    if len(words) > 2 and words[1].lower() in slova.PARTICLES:
        verb_length = 2                                 # Hand over | buzzer
    more_verbs = []                                     # fill form and send request
    for position in range(verb_length, len(words) - 2):
        if words[position].lower() == "and":
            more_verbs.append(words[position + 1])
    return make_activity(" ".join(words[:verb_length]), " ".join(words[verb_length:]), lane, more_verbs)


def read_bpmn(path: Path) -> Reference:
    """Reference z modelu BPMN (tasks a lanes)"""
    lanes = []
    lane_of = {}                    # id tasku -> lane
    pools = []
    tasks = []                      # (id, jméno)
    for element in ET.parse(path).iter():
        kind = element.tag.split("}")[-1]               # bez jmenného prostoru
        name = " ".join(element.get("name", "").split())
        if not name:
            continue
        if kind == "lane":
            lanes.append(name)
            for child in element:
                if child.tag.endswith("}flowNodeRef"):
                    lane_of[child.text.strip()] = name
        elif kind == "participant":
            pools.append(name)
        elif kind.lower().endswith("task") or kind == "callActivity":
            tasks.append((element.get("id"), name))
    activities = [task_activity(name, lane_of.get(task_id, "")) for task_id, name in tasks]
    return Reference(activities, sorted(set(lanes or pools)))


def read_references() -> dict[str, Reference]:
    """Reference všech dokumentů {dokument: reference}"""
    references = {}
    for path in sorted(REFERENCES.glob("case*.*")):
        references[path.stem] = read_pet(path) if path.suffix == ".json" else read_bpmn(path)
    return references


# odpovědi modelů

def read_answers(references: dict[str, Reference]) -> list[Answer]:
    """První a poslední odpověď běhů na dokumentech s referencí"""
    answers = []
    for folder, source in SOURCES.items():
        for run in data.read_runs(folder):
            if run.record["document"] not in references:
                continue
            for name, position in (("first", 0), ("final", -1)):
                opl = spust.remove_opl_tags(run.calls[position]["opl"])
                answers.append(Answer(run, source, name, run.verdicts[position]["E"], opl))
    return answers


def structure(opl: str) -> dict:
    """Steps modelu s performers (agents, instruments) a objects modelu"""
    graph = rdf.convert(parser.read(opl))
    opm = rdf.OPM

    def name(node) -> str:
        return str(graph.value(node, opm.name) or "")

    performers = {}                 # proces -> jména agents a instruments
    for link_type in (opm.AgentLink, opm.InstrumentLink):
        for link in graph.subjects(RDF.type, link_type):
            process = graph.value(link, opm.process)
            if process is not None:
                performers.setdefault(process, set()).add(name(graph.value(link, opm.object)))

    refined = set(graph.objects(None, opm.subprocessOf))
    steps = {}
    for process in graph.subjects(RDF.type, opm.Process):
        if process not in refined:
            steps[name(process)] = sorted(performers.get(process, []))
    objects = {name(thing) for thing in graph.subjects(RDF.type, opm.Object)}
    return {"steps": steps, "objects": sorted(objects)}


def cache_key(opl: str) -> str:
    return hashlib.sha256(f"{VERSION}|{opl}".encode("utf-8")).hexdigest()


def read_structures(opls: set[str]) -> dict[str, dict]:
    """Struktura každého OPL {opl: structure}, nové OPL se přečtou ve více procesech"""
    cache = {}
    if CACHE.exists():
        for line in CACHE.read_text(encoding="utf-8").splitlines():
            key, value = json.loads(line)
            cache[key] = value

    todo = sorted((opl for opl in opls if cache_key(opl) not in cache), key=len)
    if todo:
        print(f"Čtení {len(todo)} OPL", flush=True)
        CACHE.parent.mkdir(exist_ok=True)
        with open(CACHE, "a", encoding="utf-8") as file, ProcessPoolExecutor(8) as pool:
            for number, (opl, value) in enumerate(zip(todo, pool.map(structure, todo)), start=1):
                cache[cache_key(opl)] = value
                file.write(json.dumps([cache_key(opl), value], ensure_ascii=False) + "\n")
                if number % 200 == 0:
                    print(f"hotovo {number} z {len(todo)}", flush=True)
    return {opl: cache[cache_key(opl)] for opl in opls}


# párování activities a steps

@dataclass
class Pair:
    """Activity a step, které k sobě můžou patřit"""
    activity: int       # pořadí activity v referenci
    step: str
    level: int      # 3 = stejné sloveso, 2 = synonymum, 1 = podstatné jméno
    shared: int     # počet společných slov dat
    performer: int      # 1 = sedí i performer
    verbs: set[str]     # slovesa stepu, která activity pokrývají
    has_data: bool      # activity má data

    def rank(self) -> tuple:
        """Klíč řazení (nejlepší dvojice první)"""
        return -(self.level + self.shared + self.performer), -self.shared, -self.performer, self.activity, self.step


def make_step(name: str, performers: list[str]) -> Step:
    return Step(name, slova.content_words(name), slova.step_verbs(name), slova.content_words(" ".join(performers)))


def different_particle(activity: Activity, step: Step, verb: str) -> bool:
    """Stejné sloveso s jinou částicí (set up a set off)"""
    in_step = slova.step_particles(step.name).get(verb)
    in_text = [word for word in slova.tokens(activity.verb.lower()) if word in slova.PARTICLES]
    return bool(in_step and in_text and in_step != in_text[0])


def compare(activity: Activity, step: Step) -> tuple[int, set[str]]:
    """Úroveň shody (0 = nepatří k sobě) a slovesa stepu, která activity pokrývají"""
    shared = activity.data_words & step.words

    # 3: stejné sloveso
    verbs = {verb for verb in step.verbs if slova.same_as_any(verb, activity.verbs)}
    verbs = {verb for verb in verbs if not different_particle(activity, step, verb)}
    meaningful = activity.verbs - slova.LIGHT_STEMS
    if verbs and (shared or any(slova.same_as_any(verb, meaningful) for verb in verbs)):
        return 3, verbs

    # 2: synonymum
    if shared or not activity.data_words:
        verbs = {verb for verb in step.verbs if any(slova.synonyms(verb, other) for other in activity.verbs)}
        if verbs:
            return 2, verbs

    # 1: podstatné jméno ze slovesa (insure parcel = Parcel Insurance Taking)
    if shared:
        for verb in activity.verbs - activity.data_words:
            if len(verb) >= 5 and slova.same_as_any(verb, step.words):
                return 1, set()

    # 1: step pojmenovaný podle dat (formulate a treatment plan = Treatment Planning)
    noun = slova.head_noun(activity.data)
    if noun and slova.same_as_any(noun, step.verbs) and shared - {noun}:
        return 1, set()
    return 0, set()


def covers_another(pair: Pair, used: set[str]) -> bool:
    """Smí step, který už activity má, pokrýt další (used = jeho použitá slovesa)"""
    if pair.verbs - used:
        return True                                     # jiným slovesem (Order Checking And Selecting)
    if pair.level >= 2 and pair.shared:
        return True                                     # stejným slovesem se svými daty
    return pair.level == 3 and not pair.has_data        # opakovaná activity bez dat


def match(reference: Reference, model: dict) -> dict[int, str]:
    """Step ke každé nalezené activity {pořadí activity: step}"""
    steps = [make_step(name, performers) for name, performers in model["steps"].items()]
    pairs = []
    for number, activity in enumerate(reference.activities):
        for step in steps:
            level, verbs = compare(activity, step)
            if level == 0:
                continue
            shared = len(activity.data_words & step.words)
            who = step.words | step.performer_words
            performer = int(any(slova.same_as_any(word, who) for word in activity.performer_words))
            pairs.append(Pair(number, step.name, level, shared, performer, verbs, bool(activity.data_words)))

    matched = {}
    used = {}                       # step -> slovesa, která už něco pokrývají
    for pair in sorted(pairs, key=Pair.rank):
        if pair.activity in matched:
            continue
        if pair.step in used and not covers_another(pair, used[pair.step]):
            continue
        matched[pair.activity] = pair.step
        used[pair.step] = used.get(pair.step, set()) | pair.verbs
    return matched


# míry

def score(reference: Reference, model: dict) -> dict:
    """Míry věrnosti jedné odpovědi"""
    matched = match(reference, model)

    with_performer = 0
    performer_ok = 0
    for number, step in matched.items():
        wanted = reference.activities[number].performer_words
        if wanted:
            linked = slova.content_words(" ".join(model["steps"][step]))        # agents a instruments stepu
            with_performer += 1
            performer_ok += any(slova.same_as_any(word, linked) for word in wanted)

    object_words = {slova.stem(word) for name in model["objects"] for word in slova.tokens(name)}
    actors = [slova.head_noun(actor) for actor in reference.actors]
    actors = [actor for actor in actors if actor]
    return {
        "activities": len(reference.activities),
        "matched": len(matched),
        "perf_n": with_performer,
        "perf_ok": performer_ok,
        "steps": len(model["steps"]),
        "steps_matched": len(set(matched.values())),
        "actors": len(actors),
        "actors_found": sum(slova.same_as_any(actor, object_words) for actor in actors),
    }


def row(answer: Answer, scores: dict) -> dict:
    """Řádek vernost.csv"""
    record = answer.run.record
    return {
        "run": answer.run.name,
        "source": answer.source,
        "feedback": record.get("feedback", ""),
        "model": record["model"],
        "style": record["style"],
        "doc": record["document"],
        "rep": record["repetition"],
        "answer": answer.answer,
        "calls": len(answer.run.calls),
        "E": answer.errors,
        "passed": int(answer.run.passed),
        **scores,
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    references = read_references()
    answers = read_answers(references)
    print(f"Odpovědí {len(answers)}, dokumentů s referencí {len(references)}", flush=True)
    structures = read_structures({answer.opl for answer in answers})

    rows = []
    scores = {}                     # první a poslední odpověď je často stejná
    for answer in answers:
        document = answer.run.record["document"]
        key = (document, answer.opl)
        if key not in scores:
            scores[key] = score(references[document], structures[answer.opl])
        rows.append(row(answer, scores[key]))
    with open(TABLE, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Zapsáno analyza/data/vernost.csv ({len(rows)} řádků)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
