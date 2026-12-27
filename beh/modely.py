"""Volání modelů

- vlajkové přes API
- lokální přes LM Studio nebo llama.cpp (llama.py)

Modely a konfigurace jsou v konfigurace/modely.yaml
Načtení na daném stroji ve stroje.yaml
API keys se berou z prostředí nebo ze souboru .env
"""

from __future__ import annotations
import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
import yaml
import llama

REPO = Path(__file__).resolve().parents[1]
KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "google": "GOOGLE_API_KEY"}
WAIT = [0, 10, 30]               # sekundy před 1., 2. a 3. pokusem
API_MAX_TOKENS = 32000


# konfigurace

def load_env() -> None:
    """Klíče ze souboru .env do prostředí"""
    for path in (REPO / ".env", REPO.parent / ".env"):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
        return


def read_config(name: str) -> dict:
    return yaml.safe_load((REPO / "konfigurace" / name).read_text(encoding="utf-8"))


def models() -> dict:
    """Všechny modely"""
    return read_config("modely.yaml")["models"]


def machine_name() -> str:
    return os.environ.get("OPM_MACHINE", "pc1")


def load_settings(name: str) -> dict:
    """Jak local model načíst"""
    machines = read_config("stroje.yaml")["machines"]
    if machine_name() not in machines:
        raise SystemExit(f"Stroj {machine_name()} (OPM_MACHINE) není v konfigurace/stroje.yaml")
    machine = machines[machine_name()]
    config = read_config("modely.yaml")
    settings = dict(config["local_load"])
    settings.update(machine.get("local_load", {}))
    settings.update(config["models"][name].get("load", {}))
    settings.update(machine.get("models", {}).get(name, {}))
    return settings


def max_tokens(spec: dict, prompt: str, load: dict | None) -> int:
    """Limit odpovědi (u lokálních podle volného místa v contextu)"""
    if spec["provider"] != "local":
        return API_MAX_TOKENS
    free = load["context_length"] - len(prompt) // 3 - 512
    return max(1024, min(spec.get("max_output", 16000), free))


# volání

def chat_model(spec: dict, max_tokens: int):
    """Model v Langchainu"""
    settings = spec.get("settings", {})
    if spec["provider"] == "openai":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=spec["model"], reasoning_effort=settings["reasoning_effort"],
                          max_tokens=max_tokens, timeout=1200, max_retries=0)
    if spec["provider"] == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=spec["model"], effort=settings["effort"],
                             max_tokens=max_tokens, timeout=1200, max_retries=0)
    if spec["provider"] == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=spec["model"], thinking_level=settings["thinking_level"],
                                      max_output_tokens=max_tokens, timeout=1200, max_retries=0)

    # local servery mají stejný styl API jako OpenAI
    from langchain_openai import ChatOpenAI
    url = lm_studio_url()
    extra = None
    if uses_llama(spec):
        url = llama.url()
        extra = llama.thinking_limit(settings)
    effort = "none"                     # bez thinking
    timeout = 5400
    if settings.get("thinking"):
        effort = settings.get("reasoning_effort")
        timeout = 10800
    return ChatOpenAI(model=spec["model"], base_url=url, api_key="local", reasoning_effort=effort,
                      max_tokens=max_tokens, timeout=timeout, max_retries=0, extra_body=extra)


def call(spec: dict, prompt: str, max_tokens: int, load: dict | None = None) -> dict:
    """Jedno volání modelu (tech. error = ještě dva pokusy)"""
    from langchain_core.messages import HumanMessage
    model = chat_model(spec, max_tokens)
    error = None
    for attempt, wait in enumerate(WAIT, start=1):
        time.sleep(wait)
        start = time.time()
        try:
            if load:
                ensure_loaded(spec, load)
            message = model.invoke([HumanMessage(content=prompt)])
            text = text_of(message)
            usage = usage_of(message)
            if uses_llama(spec) and not usage["reasoning"]:         # llama.cpp hlásí jen tokeny celkem
                usage["reasoning"] = llama.thinking_tokens(usage["output"], text)
            return {"text": text, "usage": usage, "cost_usd": price(spec, usage),
                    "seconds": round(time.time() - start, 1), "finish": finish_of(message), "error": None,
                    "attempts": attempt}
        except Exception as ex:             # síť, limity, server
            error = f"{type(ex).__name__}: {ex}"[:500]
    return {"text": "", "usage": {"input": 0, "output": 0, "cached": 0, "reasoning": 0}, "cost_usd": 0.0,
            "seconds": 0.0, "finish": None, "error": error, "attempts": len(WAIT)}


def text_of(message) -> str:
    """Text odpovědi"""
    if isinstance(message.content, str):
        return message.content
    text = ""
    for part in message.content:
        if isinstance(part, dict) and part.get("type") == "text":
            text += part.get("text", "")
    return text


def usage_of(message) -> dict:
    """Spotřebované tokeny"""
    usage = message.usage_metadata or {}
    input_details = usage.get("input_token_details") or {}
    output_details = usage.get("output_token_details") or {}
    return {
        "input": usage.get("input_tokens", 0),
        "output": usage.get("output_tokens", 0),
        "cached": input_details.get("cache_read") or 0,
        "reasoning": output_details.get("reasoning") or 0,
    }


def finish_of(message) -> str | None:
    """Proč odpověď skončila"""
    metadata = message.response_metadata or {}
    return metadata.get("finish_reason") or metadata.get("stop_reason")


def price(spec: dict, usage: dict) -> float:
    """Cena volání v USD"""
    if "price" not in spec:
        return 0.0
    prices = spec["price"]              # USD za milion tokenů
    new_input = max(usage["input"] - usage["cached"], 0)
    cost = new_input * prices["input"] + usage["cached"] * prices["cached"] + usage["output"] * prices["output"]
    return round(cost / 1e6, 6)


# lokální modely

def uses_llama(spec: dict) -> bool:
    return spec.get("server") == "llama.cpp"


def lm_studio_url() -> str:
    return os.environ.get("LOCAL_LLM_URL", "http://127.0.0.1:1234/v1").rstrip("/")


def lm_studio_get(path: str) -> dict:
    """Dotaz na server LM Studia (empty slovník když neodpovídá)"""
    address = lm_studio_url().removesuffix("/v1") + path
    try:
        with urllib.request.urlopen(address, timeout=20) as response:
            return json.load(response)
    except (OSError, ValueError):
        return {}


def lms_path() -> str | None:
    """Příkaz lms (LM Studio z cmd)"""
    if shutil.which("lms"):
        return shutil.which("lms")
    for name in ("lms.exe", "lms"):
        path = Path.home() / ".lmstudio" / "bin" / name
        if path.exists():
            return str(path)
    return None


def loaded_context(spec: dict) -> int | None:
    """Délka kontextu načteného modelu (None když načtený není)"""
    if uses_llama(spec):
        return llama.context(spec["model"])
    for model in lm_studio_get("/api/v0/models").get("data", []):
        if model.get("id") == spec["model"] and model.get("state") == "loaded":
            return model.get("loaded_context_length")
    return None


def model_file(spec: dict) -> dict | None:
    """Soubor modelu, který server používá (do záznamu běhu)"""
    if uses_llama(spec):
        return llama.model_file(spec)
    for model in lm_studio_get("/api/v1/models").get("models", []):
        names = [model.get("key")]
        for loaded in model.get("loaded_instances") or []:
            names.append(loaded.get("id"))
        if spec["model"] in names:
            return {
                "publisher": model.get("publisher"),
                "key": model.get("key"),
                "format": model.get("format"),
                "quantization": (model.get("quantization") or {}).get("name"),
                "size_bytes": model.get("size_bytes"),
            }
    return None


def load_local(spec: dict, load: dict) -> str:
    """Uvolní kartu a načte model, vrátí řádek do výpisu"""
    lms = lms_path()
    if lms:
        subprocess.run([lms, "unload", "--all"], capture_output=True, timeout=300)
    if uses_llama(spec):
        return llama.start(spec, load)
    if not lms:
        return "příkaz lms není k dispozici, model si načte server sám (zkontroluj délku kontextu)"

    command = [lms, "load", spec["model"], "-c", str(load["context_length"]), "--parallel", str(load["parallel"]), "-y"]
    if load["gpu"] != "auto":
        command += ["--gpu", str(load["gpu"])]
    result = subprocess.run(command, capture_output=True, text=True, timeout=1800)
    context = loaded_context(spec)
    if result.returncode != 0 or not context:
        raise RuntimeError(f"model {spec['model']} se nenačetl: {(result.stderr or result.stdout)[-400:]}")
    if context < load["context_length"]:
        raise RuntimeError(f"model {spec['model']} má kontext jen {context}")
    return f"načten {spec['model']} s kontextem {context}"


def ensure_loaded(spec: dict, load: dict) -> None:
    """Načte model znovu, když ho server mezitím ztratil"""
    context = loaded_context(spec)
    if not context or context < load["context_length"]:
        print(f"   model není načtený (kontext {context}): {load_local(spec, load)}", flush=True)
