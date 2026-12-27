"""Odpovědi modelů pro výběr položek

- embeddingy (text RAG)
- rysy dokumentu (graph RAG)

Odpovědi jsou uložené v data/odpovedi_modelu, prompty jdou složit bez API
Model se volá jen když odpověď chybí a je to povolené (sloz.py --live) 
"""

from __future__ import annotations
import gzip
import hashlib
import json
import re
from pathlib import Path

SAVED = Path(__file__).resolve().parent / "data" / "odpovedi_modelu"
EMBEDDING_MODEL = "text-embedding-3-small"
SOL = "sol61"                    # jméno pro uložení rysů
SOL_MODEL = "gpt-6.1-sol"

# prompt pro výběr rysů (nesmi se změnit, ulozene odpovedi jsou dle nej)
FEATURE_PROMPT = """You will read a business process description. Decide which of the listed features the description
clearly has. Include a feature only if you can quote a short passage (a few words, copied exactly) from the
description that shows it; do not guess and do not include features that are merely possible. When unsure, leave the
feature out: every feature you include adds modelling constructs, and a construct the description does not need
makes the model worse. The meanings are written in Czech; for the following features use these stricter meanings:
- two-levels: the description presents one overall process that consists of three or more steps
- parallel-steps: the description says that some steps happen at the same time or in the meantime
- negative-condition: a step happens only if something does NOT exist or is NOT in some state, and the description
  says so explicitly ("only if no ...", "unless ..."); an ordinary decision with two outcomes is not this feature
- other-relation: the description states a lasting relation between two objects that is not part-of, kind-of or a
  property; a step that uses or produces several objects is not this feature
- trigger: the arrival, creation or state of an object (a message, request, signal) explicitly starts a step
  ("when the request arrives, ..."); a step that simply follows the previous step is not this feature
- automatic-start: the description says that one step automatically starts another step
- person-starts: the description says that a person starts the process or a step on their own initiative
- kind-of: the description names explicit kinds or subtypes of a thing
- attribute: the description names a property of an object with values that a step reads, sets or checks; a document
  or record that merely contains information is not this feature
- quantity: the description gives an explicit number of items or parts
- required-state: a step explicitly needs an object in a named state that is not simply the result of the step
  before it ("only approved invoices are paid")
- instance: the description names one specific individual of a class
- ordered-parts: the description states a fixed order of the parts of a whole
- object-operation: the description says that a process is a function performed by a specific object

Features (key: meaning):
{features}

Answer with a JSON list of objects, for example [{{"feature": "human-role", "quote": "the clerk checks"}}].

Description:
{text}
"""


def key(model: str, text: str) -> str:
    """Klíč uložené odpovědi (otisk modelu a textu)"""
    return hashlib.sha1(f"{model}␟{text}".encode("utf-8")).hexdigest()


# embeddingy (text RAG)

def embeddings(texts: dict[str, str], live: bool = False) -> dict[str, list[float]] | None:
    """Vektory textů (None když nějaký chybí a model se volat nesmí)"""
    path = SAVED / "embeddings.json.gz"
    saved = {}
    if path.exists():
        saved = json.loads(gzip.decompress(path.read_bytes()))

    missing = [text for text in texts.values() if key(EMBEDDING_MODEL, text) not in saved]
    if missing and not live:
        return None
    if missing:
        from langchain_openai import OpenAIEmbeddings
        model = OpenAIEmbeddings(model=EMBEDDING_MODEL)
        for start in range(0, len(missing), 100):        # po 100 textech
            part = missing[start:start + 100]
            for text, vector in zip(part, model.embed_documents(part)):
                saved[key(EMBEDDING_MODEL, text)] = vector
        data = json.dumps(saved, separators=(",", ":"))
        path.write_bytes(gzip.compress(data.encode("utf-8")))

    return {name: saved[key(EMBEDDING_MODEL, text)] for name, text in texts.items()}


# rysy dokumentu (graph RAG)

def ask_sol(prompt: str) -> str:
    """Odpověď GPT Sol (paid)"""
    from langchain_openai import ChatOpenAI
    answer = ChatOpenAI(model=SOL_MODEL, max_tokens=6000).invoke(prompt)
    return answer.content if isinstance(answer.content, str) else ""


def normalize(text: str) -> str:
    """Text bez interpunkce a velkých písmen pro porovnání citace"""
    text = re.sub(r"[^\w\s]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def read_features(answer: str, text: str, vocabulary: dict[str, str]) -> list[str]:
    """Rysy z odpovědi modelu (jen známé rysy s citací, která v dokumentu opravdu je)"""
    answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S)       # přemýšlení lokálního modelu
    found = re.search(r"\[.*\]", answer, flags=re.S)
    if not found:
        return []
    try:
        items = json.loads(found.group(0))
    except json.JSONDecodeError:
        return []

    text = normalize(text)
    features = []
    for item in items:
        if not isinstance(item, dict):
            continue
        feature = item.get("feature")
        quote = normalize(str(item.get("quote", "")))
        if feature in vocabulary and quote and quote in text and feature not in features:
            features.append(feature)
    return features


def features(text: str, vocabulary: dict[str, str], model: str = SOL, ask=None) -> list[str] | None:
    """Rysy dokumentu od daného modelu

    ask = funkce, která se modelu zeptá
    """
    meanings = [f"- {feature}: {meaning}" for feature, meaning in vocabulary.items()]
    prompt = FEATURE_PROMPT.format(features="\n".join(meanings), text=text.strip())
    path = SAVED / f"features_{model}.json"
    saved = {}
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))

    name = key(model, prompt)
    if name not in saved:
        if ask is None:
            return None
        saved[name] = read_features(ask(prompt), text, vocabulary)
        path.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
    return saved[name]
