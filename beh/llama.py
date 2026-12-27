"""Local modely přes llama.cpp

Proti LM Studiu umí:
- thinking levely
- thinking limit, po kterém musí model odpovědět
- MTP (multi token prediction)
    - model si dokáže tokeny předpovídat sám -> stejná odpověď, většinou o dost rychlejší

Zde se spouští/zastavuje server, proměnné prostředí:
- LLAMA_SERVER (program, default ~/llama.cpp/aktualni/llama-server)
- LLAMA_MODELS (složka se soubory modelů, default ~/modely)
- LLAMA_SERVER_URL (adresa, default http://127.0.0.1:8090/v1)
"""

from __future__ import annotations
import json
import os
import signal
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

TEMP = Path(tempfile.gettempdir())
LOG = TEMP / "llama-server.log"
PID_FILE = TEMP / "llama-server.pid"
LIMIT_MESSAGE = "\n\nI have thought about it long enough. Now I write the complete OPL model.\n"


# dotazy na server

def url() -> str:
    return os.environ.get("LLAMA_SERVER_URL", "http://127.0.0.1:8090/v1").rstrip("/")


def ask(path: str, data: dict | None = None) -> dict | None:
    """Dotaz na server mimo chat (no answer = None)"""
    body = json.dumps(data).encode("utf-8") if data else None
    request = urllib.request.Request(url().removesuffix("/v1") + path, data=body,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def context(model: str) -> int | None:
    """Délka kontextu (nemá model = None)"""
    server = ask("/props") or {}
    loaded = server.get("model_alias") or ask("/v1/models") # starší verze jméno v /props nemá
    if model not in str(loaded):
        return None
    return server.get("default_generation_settings", {}).get("n_ctx")


def model_file(spec: dict) -> dict:
    """Soubor modelu a verze llama.cpp (do záznamu běhu)"""
    path = model_path(spec)
    parts = [path]
    if "-00001-of-" in path.name:   # velký model je ve více souborech
        parts = path.parent.glob(path.name.replace("-00001-of-", "-*-of-"))
    server = ask("/props") or {}
    return {
        "publisher": spec["file"].split("/")[0],
        "key": path.name,
        "format": "gguf",
        "quantization": spec["quant"],
        "size_bytes": sum(part.stat().st_size for part in parts if part.exists()),
        "engine": f"llama.cpp {server.get('build_info')}",
    }


# přemýšlení

def thinking_limit(settings: dict) -> dict:
    """Thinking limit do požadavku na server"""
    return {"reasoning_budget_tokens": settings["thinking_budget"], "reasoning_budget_message": LIMIT_MESSAGE}


def thinking_tokens(output_tokens: int, text: str) -> int:
    """Thinking tokeny (všechny bez tokenů viditelné odpovědi)"""
    answer = ask("/tokenize", {"content": text})
    if answer is None:
        return 0
    return max(output_tokens - len(answer["tokens"]), 0)


# spuštění a zastavení serveru

def model_path(spec: dict) -> Path:
    folder = Path(os.environ.get("LLAMA_MODELS", Path.home() / "modely"))
    return folder / Path(spec["file"]).name


def command(spec: dict, load: dict) -> list[str]:
    """Příkaz pro spuštění serveru"""
    program = os.environ.get("LLAMA_SERVER", str(Path.home() / "llama.cpp" / "aktualni" / "llama-server"))
    host, port = url().removeprefix("http://").removesuffix("/v1").split(":")
    layers = 99 if load["gpu"] in ("max", "auto") else load["gpu"]      # vrstvy na kartě, 99 = všechny
    sampling = spec["sampling"]
    parts = [
        program, "-m", model_path(spec), "--alias", spec["model"], "--host", host, "--port", port,
        "-c", load["context_length"], "-np", load["parallel"], "-fit", "off", "-ngl", layers, "--cache-ram", 2048,
        "--spec-type", "draft-mtp", "--spec-draft-n-max", load["mtp"],
        "--temp", sampling["temperature"], "--top-p", sampling["top_p"], "--top-k", sampling["top_k"],
        "--min-p", sampling["min_p"],
    ]
    return [str(part) for part in parts]


def is_running(pid: int) -> bool:
    """Check zda běží pod tímto číslem llama-server"""
    if os.name == "nt":
        found = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True)
        return "llama-server" in found.stdout
    try:
        return b"llama-server" in Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False


def stop() -> None:
    """Zastaví server spuštěný odsud"""
    if PID_FILE.exists():
        pid = int(PID_FILE.read_text())
        if is_running(pid):
            os.kill(pid, signal.SIGTERM)
            for _ in range(60):
                if not is_running(pid):
                    break
                time.sleep(1)
            time.sleep(3)               # GPU paměť se uvolní o chvíli později
        PID_FILE.unlink()
    if ask("/health") is not None:
        raise RuntimeError(f"na {url()} běží cizí server, nezastavuji ho")


def start(spec: dict, load: dict) -> str:
    """Spustí server s modelem, vrátí řádek do výpisu"""
    stop()
    parts = command(spec, load)
    libraries = f"{Path(parts[0]).resolve().parent}:{os.environ.get('LD_LIBRARY_PATH', '')}"
    with open(LOG, "w", encoding="utf-8") as log:
        process = subprocess.Popen(parts, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                   env={**os.environ, "LD_LIBRARY_PATH": libraries})
    PID_FILE.write_text(str(process.pid))
    wait_for_model(process, spec["model"])

    length = context(spec["model"])
    if not length or length < load["context_length"]:
        raise RuntimeError(f"model {spec['model']} má kontext jen {length}")
    effort = spec["settings"]["reasoning_effort"]
    server = ask("/props") or {}
    levels = server.get("chat_template_caps", {}).get("reasoning_effort_levels", [])
    if effort not in levels:
        raise RuntimeError(f"model {spec['model']} nezná úroveň přemýšlení {effort}, jen {levels}")
    return f"načten {spec['model']} (llama.cpp) s kontextem {length}, přemýšlení {effort}"


def wait_for_model(process: subprocess.Popen, model: str) -> None:
    """Čeká na načtení modelu (max. 20 min.)"""
    for _ in range(1200):
        if process.poll() is not None:
            PID_FILE.unlink(missing_ok=True)
            end_of_log = LOG.read_text(encoding="utf-8", errors="replace")[-400:]
            raise RuntimeError(f"model {model} se nenačetl: {end_of_log}")
        health = ask("/health")
        if health and health.get("status") == "ok":
            return
        time.sleep(1)
    stop()
    raise RuntimeError(f"model {model} se nenačetl do 20 minut")
