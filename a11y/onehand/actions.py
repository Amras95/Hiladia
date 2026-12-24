"""Catálogo de acciones. Las teclas del jugador piden acciones; cada acción sabe qué tecla del juego enviar.

Tenerlas en medio permite que otra capa (la mirada) pida las mismas acciones sin pasar por el teclado.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .keys import MODIFIERS, WHEEL, is_valid, key


@dataclass
class Action:
    name: str
    chord: list[str] = field(default_factory=list)   # modificadores y UNA tecla del juego ([] = sin tecla todavía)
    toggle: bool = False                             # una pulsación la deja puesta y otra la suelta


# Acciones que resuelve el motor, sin tecla propia del juego
SPECIAL = {"advance": "Avanzar", "layer": "Cambiar de capa", "list": "Lista de acciones",
           "turn_left": "Girar a la izquierda", "turn_right": "Girar a la derecha",
           "look_up": "Mirar arriba", "look_down": "Mirar abajo", "close": "Cerrar la lista",
           "menu_mode": "Modo menú"}
MOVES = ("move_forward", "move_back", "move_left", "move_right")
# En modo menú, las teclas de andar y girar hacen de flechas
MENU_KEYS = {"advance": "move_forward", "turn_left": "move_left", "turn_right": "move_right",
             "look_up": "move_forward", "look_down": "move_back"}
# Abren un grupo de habilidades; con él abierto, las mismas cuatro teclas usan las suyas
GROUPS = ("group1", "group2", "group3", "group4")
TURNS = {"turn_left": (-1, 0), "turn_right": (1, 0), "look_up": (0, -1), "look_down": (0, 1)}


def defaults() -> dict[str, Action]:
    """Teclas más habituales en los juegos. En cada perfil se cambian por las del juego."""
    def a(name, *names, toggle=False):
        return Action(name, [key(n) for n in names], toggle)
    return {
        "move_forward": a("Ir hacia delante", "W"), "move_back": a("Ir hacia atrás", "S"),
        "move_left": a("Ir a la izquierda", "A"), "move_right": a("Ir a la derecha", "D"),
        "attack": a("Atacar", "mouse:left"), "aim": a("Apuntar", "mouse:right", toggle=True),
        "interact": a("Interactuar", "E"), "cancel": a("Cancelar o volver"), "jump": a("Saltar", "Espacio"), "reload": a("Recargar", "R"),
        "run": a("Correr", "Mayús", toggle=True), "crouch": a("Agacharse", "Ctrl", toggle=True),
        "inventory": a("Inventario", "I"), "map": a("Mapa", "M"), "menu": a("Menú del juego", "Esc"),
        "slot1": a("Objeto 1", "1"), "slot2": a("Objeto 2", "2"), "slot3": a("Objeto 3", "3"),
        "keep_walking": a("Seguir andando", "W", toggle=True),
        "game_turn_left": a("Tecla del juego para girar a la izquierda"),
        "game_turn_right": a("Tecla del juego para girar a la derecha"),
    }


def valid_chord(chord) -> bool:
    """Una pulsación, una acción: modificadores y una sola tecla, nunca varias teclas ni una secuencia."""
    if not isinstance(chord, list) or not all(is_valid(k) for k in chord) or len(set(chord)) != len(chord):
        return False
    main = [k for k in chord if k not in MODIFIERS]
    if any(k in WHEEL for k in main) and len(chord) > 1:
        return False
    return len(main) == 1 or (not main and len(chord) <= 1)


def order_chord(chord: list[str]) -> list[str]:
    """Primero los modificadores: es el orden en el que hay que pulsarlos."""
    return sorted(chord, key=lambda k: k not in MODIFIERS)
