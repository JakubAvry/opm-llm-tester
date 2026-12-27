"""Složení promptů ze znalostní báze (prompty/<styl>/<dokument>.txt)

Styly:
- bare (jen instrukce)
- examples (+ tři ukázky)
- metamodel (+ celá příručka a tři ukázky)
- fixed_extract (+ začátek příručky, pevný výtah)
- text_rag (+ položky nejpodobnější dokumentu)
- graph_rag (+ položky podle rysů dokumentu, rysy vybral GPT Sol)
- graph_rag_qwen4 (+ položky podle rysů dokumentu, rysy vybral local Qwen4)

Výběry mají rozpočet 4 500 tokenů, na konci každého promptu je dokument

Použití:
python sestaveni/sloz.py --kontrola     složí prompty a porovná se zmrazenými
python sestaveni/sloz.py --zapis        zapíše prompty a záznamy výběru (prompty/zaznamy_vyberu/)

--styly a b     jen tyto styly
--live          chybějící odpovědi modelů si vyžádá
"""

from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import baze
import vyber
import vyhledani

BUDGET = 4500
FIXED_STYLES = ["bare", "examples", "metamodel"]
# styly graph RAG a model, který pro ně vybral rysy
FEATURE_MODELS = {"graph_rag": vyhledani.SOL, "graph_rag_qwen4": "qwen4-35b-low"}
STYLES = FIXED_STYLES + ["fixed_extract", "text_rag", "graph_rag", "graph_rag_qwen4"]

# verze příručky, na kterých prompty stojí
EXAMPLES_VERSION = "1.2"         # styl examples
SELECTION_VERSION = "1.9"        # výběry
FULL_VERSION = "1.12"            # celá příručka
CONSTRAINTS_FROM = "1.10"        # od této verze má příručka omezení OPCloudu


def ask_qwen4(prompt: str) -> str:
    """Odpověď lokálního Qwen4 (model se načte sám)"""
    import modely
    name = FEATURE_MODELS["graph_rag_qwen4"]
    spec = modely.models()[name]
    load = modely.load_settings(name)
    result = modely.call(spec, prompt, modely.max_tokens(spec, prompt, load), load)
    if result["error"]:
        raise SystemExit(f"{name}: {result['error']}")
    return result["text"]


# prompt bez dokumentu

def fixed_prompt(style: str) -> str:
    """Styly stejné pro všechny dokumenty"""
    kb = baze.load()
    prompt = baze.instruction()
    if style == "bare":
        return prompt
    version = EXAMPLES_VERSION
    if style == "metamodel":
        version = FULL_VERSION
        reference = baze.render(kb, "metamodel", version).strip()
        prompt += f"\n\n{baze.INTRO}\n<opl_reference>\n{reference}\n</opl_reference>"
    examples = baze.render(kb, "examples", version).strip()
    return prompt + f"\n\n{baze.EXAMPLES_INTRO}\n<examples>\n{examples}\n</examples>\n"


def opcloud_constraints(base: baze.Base, features: set[str]) -> list[str]:
    """Omezení OPCloudu k rysům dokumentu"""
    chosen = []
    for item, block in base.raw.items():
        if block["type"] not in ("rule", "template") or not features & vyber.features_of(base, item):
            continue
        since = baze.since_at(block, FULL_VERSION)
        if since and baze.ver(since) >= baze.ver(CONSTRAINTS_FROM):
            chosen.append(item)
    return chosen


def selected_prompt(style: str, text: str, live: bool = False, ask: dict | None = None) -> tuple[str, dict]:
    """Styly s výběrem položek pro dokument + záznam výběru

    ask = {model: funkce která se ho zeptá na rysy}
    """
    base = baze.Base(SELECTION_VERSION)
    features = set()
    constraints = []

    if style == "fixed_extract":
        items, examples = vyber.rank_fixed(base)
    elif style == "text_rag":
        texts = {item: vyber.item_text(base, item) for item in vyber.candidates(base) + base.bank}
        texts["document"] = text
        vectors = vyhledani.embeddings(texts, live)
        if vectors is None:
            raise SystemExit("Embeddingy nejsou uložené, spusť s --live (klíč OpenAI)")
        document_vector = vectors.pop("document")
        items, examples = vyber.rank_text(base, document_vector, vectors)
    else:
        model = FEATURE_MODELS[style]
        found = vyhledani.features(text, base.kb["vocabulary"]["features"], model, (ask or {}).get(model))
        if found is None:
            raise SystemExit(f"Rysy od {model} nejsou uložené, spusť s --live")
        features = set(found)
        items, examples = vyber.rank_graph(base, features)
        constraints = opcloud_constraints(base, features)

    result = vyber.compose(base, items, examples, BUDGET)
    prompt = result["prompt"]
    if constraints:
        lines = [baze.text_for(base.raw[item], FULL_VERSION).rstrip() for item in constraints]
        prompt += "\nOPCloud constraints:\n" + "\n".join(lines) + "\n"

    record = {"style": style, "budget": BUDGET, "tokens": baze.tokens(prompt), "features": sorted(features)}
    if style == "graph_rag_qwen4":
        record["feature_model"] = FEATURE_MODELS[style]
    record["templates"] = [item for item in result["blocks"] if item.startswith("tmpl.")]
    record["rules"] = [item for item in result["blocks"] if item.startswith("rule.")]
    record["examples"] = result["examples"]
    record["addon"] = constraints
    return prompt, record


# celý prompt a soubory

def attach(prompt: str, name: str, text: str) -> str:
    """Prompt + dokument"""
    return f"{prompt.strip()}\n\n--- Attached file: {name} ---\n{text.strip()}\n--- End of attached file ---\n"


def save(style: str, case: str, message: str, record: dict | None) -> None:
    """Zápis promptu a záznamu výběru"""
    folder = REPO / "prompty" / style
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{case}.txt").write_text(message, encoding="utf-8", newline="\n")
    if record:
        records = REPO / "prompty" / "zaznamy_vyberu"
        records.mkdir(parents=True, exist_ok=True)
        data = json.dumps(record, ensure_ascii=False, indent=1)
        (records / f"{style}_{case}.json").write_text(data + "\n", encoding="utf-8")


def is_same(style: str, case: str, message: str) -> bool:
    """Je prompt bajt po bajtu stejný jako zmrazený?"""
    path = REPO / "prompty" / style / f"{case}.txt"
    return path.exists() and path.read_bytes() == message.encode("utf-8")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--kontrola", action="store_true")
    mode.add_argument("--zapis", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--styly", nargs="+", choices=STYLES, default=STYLES)
    args = parser.parse_args()

    ask = {}
    if args.live:
        sys.path.insert(0, str(REPO / "beh"))
        import modely
        modely.load_env()
        ask = {vyhledani.SOL: vyhledani.ask_sol, FEATURE_MODELS["graph_rag_qwen4"]: ask_qwen4}

    different = 0
    for path in sorted((REPO / "dokumenty").glob("case*.md")):
        case = path.name.split("_")[0]
        text = path.read_text(encoding="utf-8")
        for style in args.styly:
            record = None
            if style in FIXED_STYLES:
                prompt = fixed_prompt(style)
            else:
                prompt, record = selected_prompt(style, text, args.live, ask)
            message = attach(prompt, path.name, text)
            if args.zapis:
                save(style, case, message, record)
                print(f"{case:7} {style:15} zapsáno  {baze.tokens(message)} tokenů", flush=True)
                continue
            same = is_same(style, case, message)
            if not same:
                different += 1
            print(f"{case:7} {style:15} {'shodné' if same else 'JINÉ'}  {baze.tokens(message)} tokenů")

    if args.kontrola and different == 0:
        print("Všechny prompty shodné se zmrazenými")
    elif args.kontrola:
        print(f"Rozdílných promptů: {different}")
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
