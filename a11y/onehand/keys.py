"""Identificadores de teclas y botones.

Las teclas se guardan por su posición física (código de exploración), no por la letra: así una distribución vale
con cualquier idioma de teclado. "k011" es la tecla de la W; "k11d", el Ctrl derecho (0x100 = tecla extendida).
"""
from __future__ import annotations

import re

_SCAN = {
    "Esc": 0x01, "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06, "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A,
    "0": 0x0B, "Retroceso": 0x0E, "Tab": 0x0F, "Q": 0x10, "W": 0x11, "E": 0x12, "R": 0x13, "T": 0x14, "Y": 0x15,
    "U": 0x16, "I": 0x17, "O": 0x18, "P": 0x19, "Intro": 0x1C, "Ctrl": 0x1D, "A": 0x1E, "S": 0x1F, "D": 0x20,
    "F": 0x21, "G": 0x22, "H": 0x23, "J": 0x24, "K": 0x25, "L": 0x26, "Mayús": 0x2A, "Z": 0x2C, "X": 0x2D, "C": 0x2E,
    "V": 0x2F, "B": 0x30, "N": 0x31, "M": 0x32, "Mayús der.": 0x36, "Alt": 0x38, "Espacio": 0x39, "Bloq Mayús": 0x3A,
    "F1": 0x3B, "F2": 0x3C, "F3": 0x3D, "F4": 0x3E, "F5": 0x3F, "F6": 0x40, "F7": 0x41, "F8": 0x42, "F9": 0x43,
    "F10": 0x44, "F11": 0x57, "F12": 0x58, "Intro num.": 0x11C, "Ctrl der.": 0x11D, "Alt Gr": 0x138, "Inicio": 0x147,
    "Arriba": 0x148, "Izquierda": 0x14B, "Derecha": 0x14D, "Fin": 0x14F, "Abajo": 0x150, "Supr": 0x153,
    "Windows": 0x15B, "Windows der.": 0x15C,
    # teclado numérico: varios juegos antiguos se manejan con él
    "7 num.": 0x47, "8 num.": 0x48, "9 num.": 0x49, "- num.": 0x4A, "4 num.": 0x4B, "5 num.": 0x4C, "6 num.": 0x4D,
    "+ num.": 0x4E, "1 num.": 0x4F, "2 num.": 0x50, "3 num.": 0x51, "0 num.": 0x52, ". num.": 0x53, "* num.": 0x37,
    "/ num.": 0x135,
}
_NAMES = {v: k for k, v in _SCAN.items()}
MOUSE = {"mouse:left": "Clic izquierdo", "mouse:right": "Clic derecho", "mouse:middle": "Botón central",
         "mouse:x1": "Botón lateral 1", "mouse:x2": "Botón lateral 2",
         "mouse:wheel_up": "Rueda arriba", "mouse:wheel_down": "Rueda abajo"}
WHEEL = frozenset({"mouse:wheel_up", "mouse:wheel_down"})
_KEY_RE = re.compile(r"k[01][0-9a-f]{2}")


def from_scan(code: int) -> str:
    code &= 0x1FF
    return f"k{0x36 if code == 0x136 else code:03x}"      # Windows marca Mayús derecha como extendida sin serlo


def scan_of(key: str) -> int:
    return int(key[1:], 16)


def key(name: str) -> str:
    """key("W") -> "k011"; los botones ("mouse:left") se devuelven tal cual."""
    return name if name in MOUSE else from_scan(_SCAN[name])


def is_valid(k) -> bool:
    return isinstance(k, str) and (k in MOUSE or (_KEY_RE.fullmatch(k) is not None and scan_of(k) & 0xFF != 0))


def label(k: str) -> str:
    if k in MOUSE:
        return MOUSE[k]
    return _NAMES.get(scan_of(k), f"Tecla {k[1:]}")


ESC, ENTER, NUM_ENTER = key("Esc"), key("Intro"), key("Intro num.")
WINDOWS_KEYS = frozenset(map(key, ("Windows", "Windows der.")))
ALT_KEYS = frozenset(map(key, ("Alt", "Alt Gr")))
CTRL_KEYS = frozenset(map(key, ("Ctrl", "Ctrl der.")))
SHIFT_KEYS = frozenset(map(key, ("Mayús", "Mayús der.")))
MODIFIERS = WINDOWS_KEYS | ALT_KEYS | CTRL_KEYS | SHIFT_KEYS

# Filas del teclado, para saber si dos teclas están pegadas
_ROWS = ["1234567890", "QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM"]
_POS = {key(c): (r, i + r * 0.5) for r, row in enumerate(_ROWS) for i, c in enumerate(row)}


def adjacent(a: str, b: str) -> bool:
    if a == b or a not in _POS or b not in _POS:
        return False
    (r1, x1), (r2, x2) = _POS[a], _POS[b]
    return abs(r1 - r2) <= 1 and abs(x1 - x2) <= 1.0
