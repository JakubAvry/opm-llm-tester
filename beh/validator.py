"""Validátor OPL pro měření

Hledá se ve složce opm-validation (cloned repo validátoru) vedle tohoto repa, nebo v proměnné prostředí OPM_VALIDATOR
Je potřeba verze 2.0.x (nejméně 2.0.3)

Použití:
import validator
validator.prepare()
from opmvalid import validate
"""

from __future__ import annotations
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MIN_VERSION = (2, 0, 3)
URL = "https://github.com/JakubAvry/opm-validation"


def folder() -> Path:
    """Složka s validátorem"""
    if os.environ.get("OPM_VALIDATOR"):
        return Path(os.environ["OPM_VALIDATOR"])
    return REPO.parent / "opm-validation"


def prepare() -> Path:
    """Zpřístupní validátor pro import a zkontroluje jeho verzi"""
    path = folder()
    if not (path / "opmvalid" / "__init__.py").exists():
        raise SystemExit(f"Validátor nenalezen ve složce {path}\n"
                         f"Naklonuj {URL} vedle tohoto repa, nebo nastav proměnnou OPM_VALIDATOR")
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

    import opmvalid
    version = tuple(int(part) for part in opmvalid.VERSION.split("."))
    if version[:2] != MIN_VERSION[:2] or version < MIN_VERSION:
        raise SystemExit(f"Validátor ve složce {path} má verzi {opmvalid.VERSION}, je potřeba 2.0.x (nejméně 2.0.3)")
    return path
