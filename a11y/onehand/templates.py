"""Plantillas de partida. Cada perfil se puede cambiar entero después."""
from __future__ import annotations

from .keys import key
from .profile import Profile

TEMPLATES = {"reduced": "Movilidad reducida (pocas teclas juntas)", "general": "General"}
MODES = {"keyboard": "Solo teclado", "switch": "Alternar teclado y ratón", "mouse": "Solo ratón"}
REDUCED_ROLES = ["advance", "turn_left", "turn_right", "interact", "list", "move_back", "look_up", "look_down"]
ESSENTIAL = 5       # con las primeras ya se puede jugar; las demás se pueden saltar
_LIST = ["jump", "attack", "interact", "run", "crouch", "inventory", "map", "menu"]


def _bind(rows) -> dict[str, list[str]]:
    return {key(k): [a, b] for k, a, b in rows}


def reduced(game: str = "General") -> Profile:
    """W, A, S, D y sus vecinas, sin mover la mano. Se cambian pulsando otras en el asistente."""
    return Profile(game=game, template="reduced", list_items=[a for a in _LIST if a != "interact"],
                   bindings=_bind(zip("WADEQSRF", REDUCED_ROLES, [""] * 8)), repeat_ms=150, min_press_ms=80,
                   hold_extends=True, turn_px=200, turn_speed=1200)


def general(game: str = "General", hand: str = "left", mode: str = "keyboard") -> Profile:
    common = dict(steer_walking=mode != "switch", game=game, template="general", hand=hand, mode=mode, advance="auto", turn_mode="hold",
                  any_key_stops=False, list_items=list(_LIST), pause_key=key("F1" if hand == "left" else "F12"))
    if mode == "mouse":
        return Profile(**{**common, "list_items": ["attack", *[a for a in _LIST if a != "attack"]]}, bindings=_bind([
            ("mouse:right", "advance", ""), ("mouse:middle", "list", ""),
            ("mouse:x1", "interact", ""), ("mouse:x2", "jump", "")]))
    second = (["look_up", "turn_left", "look_down", "turn_right"] if mode == "keyboard"
              else ["slot1", "slot2", "map", "slot3"])
    move = ["move_forward", "move_left", "move_back", "move_right"]
    keys = "WASDQERFG" if hand == "left" else "IJKLUOYHN"
    rest = [("attack", "aim"), ("interact", "inventory"), ("jump", "reload"), ("run", "crouch"), ("keep_walking", "list")]
    rows = [(k, a, b) for k, (a, b) in zip(keys, [*zip(move, second), *rest])]
    return Profile(**common, bindings=_bind([*rows, ("Espacio", "layer", "layer")]))


def build(template: str, game: str = "General", hand: str = "left", mode: str = "keyboard") -> Profile:
    return reduced(game) if template == "reduced" else general(game, hand, mode)
