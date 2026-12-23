"""Teclas de partida de juegos conocidos. Se pueden cambiar después en «Teclas del juego».

Sin esto, Hiladia envía las teclas más habituales, y un juego con otras parece que no hace caso.
"""
from __future__ import annotations

from dataclasses import dataclass

from .actions import Action, defaults
from .keys import key
from .profile import Profile


@dataclass(frozen=True)
class KnownGame:
    name: str
    marks: tuple[str, ...]                       # trozos del título o del programa, en minúsculas
    actions: dict[str, tuple[str, str, bool]]    # acción -> nombre, tecla del juego, si se queda puesta
    extra_list: tuple[str, ...] = ()
    camera_keys: bool = False                    # el juego gira la cámara con teclas propias


KNOWN = (
    # Fuente: magicgameworld.com, «Final Fantasy VII Rebirth PC Keyboard Controls Guide» (consultada el 23-12-2026)
    KnownGame("Final Fantasy VII Rebirth", ("final fantasy vii rebirth", "ff7rebirth"), {
        "interact": ("Interactuar / confirmar", "F", False),
        "jump": ("Esquivar / acción del terreno", "Espacio", False),
        "aim": ("Defenderse", "V", True),
        "reload": ("Menú de comandos / cancelar", "C", False),
        "run": ("Correr", "R", False),
        "crouch": ("Menú de atajos / agarrar", "Ctrl", True),
        "inventory": ("Llamar a la montura / bajar", "G", False),
        "map": ("Mapa", "Tab", False),
        "slot1": ("Atajo 1", "1", False), "slot2": ("Atajo 2", "2", False), "slot3": ("Atajo 3", "3", False),
        "lock_on": ("Fijar objetivo", "H", False),
        "unique": ("Habilidad única", "Mayús", True),
        "next_target": ("Siguiente objetivo", "Q", False),
        "game_turn_left": ("Tecla del juego para girar a la izquierda", "J", False),
        "game_turn_right": ("Tecla del juego para girar a la derecha", "L", False),
        "game_look_up": ("Tecla del juego para mirar arriba", "I", False),
        "game_look_down": ("Tecla del juego para mirar abajo", "K", False),
    }, ("reload", "aim", "lock_on", "unique", "slot1", "slot2", "slot3"), camera_keys=True),
)


def find(*names: str) -> KnownGame | None:
    text = " | ".join(names).lower()
    return next((g for g in KNOWN if any(m in text for m in g.marks)), None)


def apply(p: Profile, game: KnownGame | None) -> bool:
    """Pone las teclas del juego una sola vez y sin tocar las que ya se hubieran cambiado a mano."""
    if game is None or p.known_keys == game.name:
        return False
    base = defaults()
    for aid, (name, k, toggle) in game.actions.items():
        if aid not in p.actions or p.actions[aid] == base.get(aid):
            p.actions[aid] = Action(name, [key(k)], toggle)
    p.list_items += [a for a in game.extra_list if a not in p.list_items]
    if game.camera_keys and p.turn_method == "mouse":
        p.turn_method = "keys"
    p.known_keys = game.name
    p.validate()
    return True
