"""Lo que le resulta cómodo a quien juega: vale para todos los juegos y no sale de este PC.

Va fuera de la carpeta de los perfiles, porque hay juegos que se llaman «Persona». Solo se guarda qué teclas son
cómodas y unos tiempos: nada de diagnósticos ni de lo que se pulsa.
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .keys import ESC, WINDOWS_KEYS, is_valid

log = logging.getLogger(__name__)
FILE, VERSION, MAX_KEYS = "onehand_persona.json", 1, 8
ANSWERS = ("no", "little", "yes")
BRUSH, REPEAT = 80, 300               # ms: roce y repetición si no se han medido


def usable(k) -> bool:
    return is_valid(k) and not k.startswith("mouse:") and k != ESC and k not in WINDOWS_KEYS


@dataclass
class Person:
    keys: list[str] = field(default_factory=list)    # de la más cómoda a la menos
    hold: str = "no"                                 # ¿puede mantener una tecla?
    mouse: str = "no"
    min_press_ms: int = BRUSH
    repeat_ms: int = REPEAT
    version: int = VERSION

    def __post_init__(self) -> None:
        keys = self.keys if isinstance(self.keys, list) else []
        self.keys = list(dict.fromkeys(k for k in keys if usable(k)))[:MAX_KEYS]
        self.hold = self.hold if self.hold in ANSWERS else "no"
        self.mouse = self.mouse if self.mouse in ANSWERS else "no"
        for name, lo, hi, default in (("min_press_ms", 0, 80, BRUSH), ("repeat_ms", 150, 600, REPEAT)):
            v = getattr(self, name)
            setattr(self, name, max(lo, min(hi, v)) if type(v) is int else default)


def timing(taps: list[tuple[float, float]]) -> tuple[int, int]:
    """De unos toques (pulsar, soltar), qué cuenta como roce y qué como repetición sin querer."""
    if len(taps) < 2:
        return BRUSH, REPEAT
    shortest = min(up - down for down, up in taps)
    pause = min(b[0] - a[1] for a, b in zip(taps, taps[1:]))
    return max(0, min(80, round(shortest * 500))), max(150, min(600, round(pause * 500)))


def load(folder: Path) -> Person | None:
    f = Path(folder) / FILE
    if not f.exists():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if data.get("version", VERSION) > VERSION:
            return None                              # de una Hiladia más nueva: no se toca
        p = Person(**{k: data[k] for k in asdict(Person()) if k in data})
        if p.keys:
            return p
        raise ValueError("sin teclas")
    except Exception as exc:
        log.warning("Datos de la persona dañados (%s); se aparta una copia", type(exc).__name__)
        try:
            f.replace(f.with_suffix(".json.bak"))
        except OSError:
            pass
        return None


def save(p: Person, folder: Path) -> None:
    f = Path(folder) / FILE
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(asdict(p), indent=2), encoding="utf-8")
    tmp.replace(f)


def delete(folder: Path) -> None:
    for suffix in (".json", ".json.bak", ".json.tmp"):
        (Path(folder) / FILE).with_suffix(suffix).unlink(missing_ok=True)
