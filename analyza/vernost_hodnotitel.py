"""Kontrola párování věrnosti (vernost.py) na 80 náhodných activities

Vzorek: 40 activities se step + 40 activities bez stepu
1. posoudit: dvě independent AI posoudí každou activity bez znalosti pravidel párování
2. sporne: vypíše do CSV activities, kde judge s párováním nesouhlasí + 10 kontrolních
3. sloupec human v CSV vyplní člověk (yes/no/unclear)
4. vysledek: % správnosti párování

Soubory v analyza/kontrola_vernosti
- judge_sol62.json, judge_gemini4h.json     odpovědi judges
- sporne.csv        sporné activities a rozhodnutí člověka

Použití:
python analyza/vernost_hodnotitel.py vysledek
python analyza/vernost_hodnotitel.py sporne
python analyza/vernost_hodnotitel.py posoudit --judge sol62 --max-usd 1
"""

from __future__ import annotations
import argparse
import csv
import json
import math
import random
import re
import sys
from pathlib import Path
import data
import modely
import vernost

FOLDER = data.REPO / "analyza" / "kontrola_vernosti"
DISPUTED = FOLDER / "sporne.csv"
SEED = 4        # náhodný výběr activities
SAMPLE = 40     # activities se stepem a stejně tolik bez stepu
CONTROLS = 10   # activities, kde judges s párováním souhlasí
JUDGES = ["sol62", "gemini4h"]

# prompty pro judges
RULE = """You check a matching between a process description and a process model.

The text below describes a business process. People annotated the activities in it: a verb copied from the text, the
data it acts on and who performs it. A model of the process was generated from the text; its steps are processes named
like "Invoice Checking", each with the agents and instruments linked to it (who or what does the step).

Decide as a careful reader of the text. A step represents an activity when it is recognizably this activity: it does
the same action on the same thing, even if it is named with other words. A step named for two actions ("Order Checking
And Selecting") represents both. A step does not represent the activity when it is a different action that only shares
a word, and also not when it is only a general step under which this activity might happen among other things (for
example "Invoice Processing" for noting the cost center of an invoice, or "Staff Meeting" for assigning patients at
the meeting): the model must show this activity, not only contain a place for it. The verb and the data of an
annotation are copied from the text and may be a pronoun ("it", "these"): find the sentence in the text to see what is
meant. Answer "unclear" only if the text does not make it possible to decide."""
ACTIVITY = """{rule}

TEXT:
{text}

ACTIVITY: verb "{verb}", data "{data}", performer "{performer}"

"""
QUESTION_MATCHED = """STEP OF THE MODEL: "{step}" (agents and instruments: {performers})
OTHER STEPS OF THE MODEL:
{steps}

Question: does the step "{step}" represent this activity?
Reply with JSON only: {{"answer": "yes" | "no" | "unclear", "reason": "<one short sentence>"}}"""
QUESTION_UNMATCHED = """STEPS OF THE MODEL:
{steps}

Question: does one of these steps represent this activity? If yes, give its exact name.
Reply with JSON only: {{"answer": "present" | "absent" | "unclear", "step": "<exact step name or null>", \
"reason": "<one short sentence>"}}"""


# vzorek

def make_sample() -> dict:
    """Náhodné activities z posledních odpovědí (metamodel/graph RAG) + texty jejich dokumentů"""
    references = vernost.read_references()
    answers = []
    for answer in vernost.read_answers(references):
        if answer.source == "measurement" and answer.answer == "final":
            if answer.run.record["style"] in ("metamodel", "graph_rag"):
                answers.append(answer)
    structures = vernost.read_structures({answer.opl for answer in answers})

    matched = []
    unmatched = []
    for answer in answers:
        document = answer.run.record["document"]
        steps = structures[answer.opl]["steps"]
        found = vernost.match(references[document], structures[answer.opl])
        for number, activity in enumerate(references[document].activities):
            step = found.get(number)
            item = {
                "kind": "matched" if step else "unmatched",
                "run": answer.run.name,
                "doc": document,
                "verb": activity.verb,
                "data": activity.data,
                "performer": activity.performer,
                "step": step,
                "agents": steps[step] if step else [],
                "steps": list(steps),
                "step_agents": steps,
            }
            (matched if step else unmatched).append(item)

    generator = random.Random(SEED)
    chosen = generator.sample(matched, SAMPLE) + generator.sample(unmatched, SAMPLE)
    generator.shuffle(chosen)
    items = [{"id": number, **item} for number, item in enumerate(chosen, start=1)]
    documents = {}
    for document in sorted({item["doc"] for item in items}):
        path = next((data.REPO / "dokumenty").glob(f"{document}_*.md"))
        documents[document] = path.read_text(encoding="utf-8")
    return {"items": items, "documents": documents}


# odpovědi judges

def description(item: dict) -> str:
    """Popis activity"""
    return f"{item['run']}|{item['verb']}|{item['data']}|{item['kind']}|{item['step']}"


def judge_path(judge: str) -> Path:
    return FOLDER / f"judge_{judge}.json"


def read_judge(judge: str, items: list[dict]) -> dict:
    """Uložené odpovědi jednoho judge"""
    path = judge_path(judge)
    if not path.exists():
        return {"seed": SEED, "items": {}}
    saved = json.loads(path.read_text(encoding="utf-8"))
    for item in items:
        answer = saved["items"].get(str(item["id"]))
        if answer and answer["activity"] != description(item):
            raise SystemExit(f"Activity {item['id']} je jiná, než jakou {judge} posoudil (změnilo se párování)")
    return saved


def confirms(item: dict, answer: dict) -> bool:
    """Souhlasí judge s párováním"""
    return answer["answer"] == ("yes" if item["kind"] == "matched" else "absent")


def disputed_and_controls(items: list[dict]) -> tuple[set[int], set[int]]:
    """Activities, kde aspoň jeden judge nesouhlasí + kontrolní activities"""
    confirmed = {item["id"] for item in items}
    for judge in JUDGES:
        answers = read_judge(judge, items)["items"]
        if len(answers) < len(items):
            raise SystemExit(f"{judge} ještě neposoudil všechny activities")
        for item in items:
            if not confirms(item, answers[str(item["id"])]):
                confirmed.discard(item["id"])
    disputed = {item["id"] for item in items} - confirmed
    controls = random.Random(SEED + 1000).sample(sorted(confirmed), CONTROLS)
    return disputed, set(controls)


# 1. posouzení (placené)

def steps_text(item: dict) -> str:
    """Steps modelu do promptu"""
    lines = []
    for step in item["steps"]:
        if step != item["step"]:
            performers = ", ".join(item["step_agents"][step]) or "none"
            lines.append(f'- "{step}" (agents and instruments: {performers})')
    return "\n".join(lines) or "(no steps)"


def make_prompt(item: dict, text: str) -> str:
    activity = ACTIVITY.format(rule=RULE, text=text.strip(), verb=item["verb"], data=item["data"],
                               performer=item["performer"] or "not given")
    question = QUESTION_MATCHED if item["kind"] == "matched" else QUESTION_UNMATCHED
    return activity + question.format(step=item["step"], steps=steps_text(item),
                                      performers=", ".join(item["agents"]) or "none")


def parse(text: str | None, item: dict) -> dict | None:
    """Odpověď judge (None = není to požadovaný JSON)"""
    found = re.search(r"\{.*\}", text or "", re.S)
    if not found:
        return None
    try:
        reply = json.loads(found.group(0))
    except json.JSONDecodeError:
        return None
    allowed = ["yes", "no", "unclear"] if item["kind"] == "matched" else ["present", "absent", "unclear"]
    if reply.get("answer") not in allowed:
        return None
    return {
        "answer": reply["answer"],
        "step": reply.get("step") if reply["answer"] == "present" else None,
        "reason": str(reply.get("reason", ""))[:400],
    }


def ask(spec: dict, item: dict, text: str) -> dict:
    """Jedna activity (neplatná odp. = 1 retry)"""
    cost = 0.0
    answer = None
    for _ in range(2):
        result = modely.call(spec, make_prompt(item, text), max_tokens=4000)
        cost += result["cost_usd"]
        answer = parse(result["text"], item)
        if answer:
            break
    if not answer:
        answer = {"answer": "unclear", "step": None, "reason": "no valid reply"}
    return {**answer, "kind": item["kind"], "activity": description(item), "cost_usd": round(cost, 6)}


def judge_sample(judge: str, max_usd: float) -> None:
    """Judge posoudí activities, které ještě nemá"""
    sample = make_sample()
    saved = read_judge(judge, sample["items"])
    modely.load_env()
    spec = modely.models()[judge]
    saved["judge"] = spec["model"]
    spent = 0.0
    for item in sample["items"]:
        if str(item["id"]) in saved["items"]:
            continue
        if spent >= max_usd:
            print("Strop útraty dosažen")
            break
        answer = ask(spec, item, sample["documents"][item["doc"]])
        spent += answer["cost_usd"]
        saved["items"][str(item["id"])] = answer
        judge_path(judge).write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"activity {item['id']}: {answer['answer']}, {answer['cost_usd']:.4f} USD", flush=True)
    print(f"Posouzeno {len(saved['items'])} z {len(sample['items'])}, útrata {spent:.3f} USD")


# 2. sporné activities

def write_disputed() -> None:
    """Sporné a kontrolní activities do CSV"""
    if DISPUTED.exists():
        raise SystemExit(f"{DISPUTED.name} už existuje, rozhodnutí by se přepsala")
    items = make_sample()["items"]
    disputed, controls = disputed_and_controls(items)
    answers = {judge: read_judge(judge, items)["items"] for judge in JUDGES}
    rows = []
    for item in items:
        if item["id"] not in disputed | controls:
            continue
        row = {key: item[key] for key in ("id", "doc", "verb", "data", "performer", "step")}
        for judge in JUDGES:                    # yes = párování je správně
            answer = answers[judge][str(item["id"])]
            if answer["answer"] == "unclear":
                row[judge] = "unclear"
            else:
                row[judge] = "yes" if confirms(item, answer) else "no"
        row["human"] = ""
        row["human_step"] = ""                  # step, který párování nenašlo
        row["run"] = item["run"]
        row["model_steps"] = "; ".join(item["steps"])
        rows.append(row)
    with open(DISPUTED, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Zapsáno {DISPUTED.name} ({len(disputed)} sporných a {len(controls)} kontrolních activities)")


# 3. výsledek

def interval(right: int, count: int) -> str:
    """95% interval podílu (Wilson)"""
    z = 1.96
    share = right / count
    width = z * math.sqrt(share * (1 - share) / count + z * z / (4 * count * count))
    low = (share + z * z / (2 * count) - width) / (1 + z * z / count)
    high = (share + z * z / (2 * count) + width) / (1 + z * z / count)
    return f"{100 * low:.0f}-{100 * high:.0f} %"


def print_result() -> None:
    """V kolika procentech je párování správně"""
    items = make_sample()["items"]
    disputed, controls = disputed_and_controls(items)
    with open(DISPUTED, encoding="utf-8", newline="") as file:
        decisions = {int(row["id"]): row["human"] for row in csv.DictReader(file)}
    if "" in decisions.values():
        raise SystemExit(f"V {DISPUTED.name} není vyplněný celý sloupec human")
    agreed = sum(decisions[number] == "yes" for number in controls)
    print(f"Kontrolní activities: člověk souhlasí s judges v {agreed} z {len(controls)}")

    groups = {"step nalezen": ["matched"], "step nenalezen": ["unmatched"], "celkem": ["matched", "unmatched"]}
    for name, kinds in groups.items():
        count = {"yes": 0, "no": 0, "unclear": 0}
        for item in items:
            if item["kind"] in kinds:
                count[decisions.get(item["id"], "yes")] += 1         # mimo CSV = oba judges souhlasí
        decided = count["yes"] + count["no"]
        print(f"{name}: správně {count['yes']}, špatně {count['no']}, nejasné {count['unclear']}, "
              f"shoda {100 * count['yes'] / decided:.0f} % ({interval(count['yes'], decided)})")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["posoudit", "sporne", "vysledek"], metavar="krok")
    parser.add_argument("--judge", choices=JUDGES, default="sol62")
    parser.add_argument("--max-usd", type=float, default=1.0)
    args = parser.parse_args()

    if args.action == "posoudit":
        judge_sample(args.judge, args.max_usd)
    elif args.action == "sporne":
        write_disputed()
    else:
        print_result()
    return 0


if __name__ == "__main__":
    sys.exit(main())
