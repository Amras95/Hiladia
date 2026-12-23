"""Modo guía: convierte el perfil en instrucciones para cambiar las teclas en los ajustes del propio juego."""
from __future__ import annotations

from dataclasses import dataclass

from .actions import SPECIAL
from .keys import label
from .profile import Profile

# Qué control del juego corresponde a las acciones que resuelve Hiladia
_IN_GAME = {"advance": "Ir hacia delante (o «correr automáticamente», si existe)",
            "turn_left": "Girar la cámara a la izquierda", "turn_right": "Girar la cámara a la derecha",
            "look_up": "Mirar arriba", "look_down": "Mirar abajo"}
_ONLY_REMAP = {"layer", "list", "close"}

HINTS = [
    "«Alternar» en lugar de «mantener» para correr, agacharse y apuntar.",
    "Cámara automática o que siga al personaje.",
    "Ayuda de navegación: que la cámara o el personaje se orienten hacia el objetivo.",
    "Ayuda de apuntado y fijar al enemigo.",
    "Correr o avanzar automáticamente.",
    "Saltar o escalar automáticamente.",
    "Quitar las secuencias de pulsaciones rápidas, o que baste con una.",
    "Bajar la dificultad del combate por separado, si el juego lo permite.",
]


@dataclass(frozen=True)
class GuideRow:
    action: str
    text: str           # qué control buscar en los ajustes del juego
    key: str            # tecla que hay que ponerle ("" = no hay sitio cómodo)
    done: bool


def guide_rows(p: Profile, namer=label) -> list[GuideRow]:
    rows: list[GuideRow] = []
    seen: set[str] = set()

    def add(action: str, k: str) -> None:
        if not action or action in _ONLY_REMAP or action in seen:
            return
        seen.add(action)
        text = _IN_GAME.get(action) or p.action_name(action)
        rows.append(GuideRow(action, text, namer(k) if k else "", action in p.guide_done))

    for k, acts in p.bindings.items():
        add(acts[0], k)
    for acts in p.bindings.values():
        add(acts[1], "")
    for action in p.list_items:
        add(action, "")
    return [r for r in rows if r.action in SPECIAL or r.action in p.actions]
