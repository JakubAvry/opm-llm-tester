"""Celé vyhodnocení

1. tabulky.py       běhy -> analyza/data/*.csv a log_behu.md
2. vernost.py       věrnost obsahu -> analyza/data/vernost.csv
3. grafy.ipynb      spustí všechny buňky, obrázky uloží do analyza/grafy

Použití:
python analyza/vse.py
--jen-grafy     jen notebook (tabulky zůstanou)
"""

from __future__ import annotations
import argparse
import subprocess
import sys
from pathlib import Path
import nbformat
from nbclient import NotebookClient

FOLDER = Path(__file__).resolve().parent


def run_script(name: str) -> None:
    print(f"{name}:", flush=True)
    subprocess.run([sys.executable, str(FOLDER / name)], check=True)


def run_notebook() -> None:
    """Spustí notebook a uloží ho i s výstupy"""
    print("grafy.ipynb:", flush=True)
    path = FOLDER / "grafy.ipynb"
    notebook = nbformat.read(path, as_version=4)
    client = NotebookClient(notebook, timeout=600, kernel_name="python3", resources={"metadata": {"path": str(FOLDER)}})
    client.execute()
    nbformat.write(notebook, path)
    print("Hotovo, obrázky v analyza/grafy")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--jen-grafy", action="store_true")
    args = parser.parse_args()

    if not args.jen_grafy:
        run_script("tabulky.py")
        run_script("vernost.py")
    run_notebook()
    return 0


if __name__ == "__main__":
    sys.exit(main())
