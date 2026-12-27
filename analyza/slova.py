"""Porovnávání slov pro věrnost obsahu (vernost.py)

Text dokumentu a steps modelu píšou to stejné, ale jinak: "approves the invoice" a "Invoice Approving"
- slova se porovnávají podle kořene (approves, approving, approval)
- slovesa i podle synonym (send = forward)
- procesy v OPL mají sloveso na -ing
"""

from __future__ import annotations
import os
import re

STOP_WORDS = {
    "the", "a", "an", "of", "and", "or", "to", "for", "in", "on", "by", "with", "from", "at", "as", "into",
    "his", "her", "their", "its", "is", "are", "be", "been", "this", "that", "these", "those", "all", "any",
    "some", "set", "i", "we", "you", "he", "she", "they", "it", "me", "us", "them", "my", "our", "your",
}
PREPOSITIONS = {"for", "of", "with", "from", "to", "in", "at", "on", "by", "about", "into", "including", "without"}
PARTICLES = {"over", "up", "off", "out", "back", "on", "in", "down", "away", "through"}      # set up, send back

IRREGULAR = {
    "sent": "send", "went": "go", "gone": "go", "made": "make", "gave": "give", "given": "give", "took": "take",
    "taken": "take", "got": "get", "wrote": "write", "written": "write", "brought": "bring", "bought": "buy",
    "told": "tell", "sold": "sell", "paid": "pay", "held": "hold", "found": "find", "kept": "keep",
    "left": "leave", "met": "meet", "did": "do", "done": "do", "does": "do", "has": "have", "had": "have",
    "chose": "choose", "chosen": "choose", "began": "begin", "begun": "begin", "drew": "draw", "drawn": "draw",
}
SYNONYMS = [
    {"send", "forward", "pass", "transmit", "transfer", "deliver", "dispatch", "go", "give", "hand"},
    {"return", "resend"},
    {"check", "review", "examine", "inspect", "verify", "audit", "assess", "evaluate", "control"},
    {"create", "prepare", "generate", "produce", "draft", "compose", "write"},
    {"inform", "notify", "tell", "report", "communicate"},
    {"receive", "get", "obtain", "collect"},
    {"approve", "accept", "authorize", "authorise", "confirm"},
    {"reject", "decline", "refuse", "deny"},
    {"register", "record", "enter", "log", "file", "document", "add"},
    {"fill", "fulfill", "complete"},
]
# slovesa bez vlastního významu (makes the audit = auditing)
LIGHT_VERBS = {"make", "do", "perform", "give", "take", "have", "issue", "conduct", "proceed", "execute",
               "start", "complete", "provide"}


# kořeny slov

def tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z]+", text)


def stem(word: str) -> str:
    """Kořen slova (approves -> approv, planned -> plan)"""
    word = word.lower()
    word = IRREGULAR.get(word, word)
    if len(word) <= 4:
        return word
    for suffix in ("ings", "ing", "ied", "ies", "ed", "es", "s", "e"):
        if word.endswith(suffix):
            root = word.removesuffix(suffix)
            if suffix in ("ied", "ies"):
                return root + "y"                       # carried -> carry
            if suffix in ("ings", "ing", "ed") and len(root) >= 4:
                if root[-1] == root[-2] and root[-1] not in "aeioulsfz":
                    return root[:-1]                    # planned -> plan
            return root
    return word


def content_words(text: str) -> set[str]:
    """Kořeny významových slov"""
    return {stem(word) for word in tokens(text) if word.lower() not in STOP_WORDS}


def head_noun(text: str) -> str | None:
    """Hlavní podstatné jméno: poslední slovo před předložkou (the approval for payment -> approval)"""
    words = tokens(text)
    phrase = words
    for position, word in enumerate(words):
        if position > 0 and word.lower() in PREPOSITIONS:
            phrase = words[:position]
            break
    for candidates in (phrase, words):
        nouns = [word for word in candidates if word.lower() not in STOP_WORDS]
        if nouns:
            return stem(nouns[-1])
    return None


# porovnání

def same(a: str, b: str) -> bool:
    """Stejné slovo podle kořene (insur a insuranc, clarify a clarification)"""
    if a == b or a + "e" == b or b + "e" == a:
        return True
    shorter = min(len(a), len(b))
    common = len(os.path.commonprefix([a, b]))
    if shorter >= 4 and common == shorter:
        return True
    return common >= 5 and common >= 0.7 * shorter


def same_as_any(word: str, words: set[str]) -> bool:
    return any(same(word, other) for other in words)


SYNONYM_STEMS = [{stem(verb) for verb in verbs} for verbs in SYNONYMS]


def synonyms(a: str, b: str) -> bool:
    """Stejné sloveso nebo slovesa z jedné skupiny synonym"""
    if same(a, b):
        return True
    for group in SYNONYM_STEMS:
        if same_as_any(a, group) or same_as_any(b, group):
            return same_as_any(a, group) and same_as_any(b, group)
    return False


# slovesa

LIGHT_STEMS = {stem(verb) for verb in LIGHT_VERBS} | {stem(verb + "s") for verb in LIGHT_VERBS} | LIGHT_VERBS


def step_verbs(name: str) -> set[str]:
    """Slovesa ze jména stepu: slova na -ing na konci nebo před and / or a částicí (Order Preparing And Sending)"""
    words = tokens(name)
    verbs = set()
    for word, following in zip(words, words[1:] + [""]):
        if word.lower().endswith("ing") and following.lower() in PARTICLES | {"and", "or", ""}:
            verbs.add(stem(word))
    return verbs or content_words(name)


def step_particles(name: str) -> dict:
    """Částice za slovesem ve jménu stepu (Buzzer Setting Up -> {set: up})"""
    words = tokens(name)
    particles = {}
    for word, following in zip(words, words[1:]):
        if word.lower().endswith("ing") and following.lower() in PARTICLES:
            particles[stem(word)] = following.lower()
    return particles


def activity_verbs(text: str, data: str) -> set[str]:
    """Slovesa activity z textu dokumentu"""
    words = [word.lower() for word in tokens(text)]
    verbs = set()
    for word in words:
        if word == "set" or word not in PARTICLES | STOP_WORDS:
            verbs.add(stem(word))
    if not verbs:
        verbs = content_words(text)
    if "back" in words:                                 # sent back = return
        verbs.add("return")
    if re.search(r"\b(pass|passed|passes|hand|handed|hands)\b.*\b(on|over)\b", text.lower()):
        verbs.add("forward")
    noun = head_noun(data)
    if noun and any(stem(word) in LIGHT_STEMS for word in words):
        verbs.add(noun)                                 # makes the audit = auditing
    return verbs
