"""Plantillas de partida. Cada perfil se puede cambiar entero después."""
from __future__ import annotations

from .actions import GROUPS, Action
from .keys import key
from .profile import Profile

TEMPLATES = {"reduced": "Movilidad reducida (pocas teclas juntas)", "general": "General", "mmo": "MMORPG (habilidades en grupos)",
             "effortless": "Sin esfuerzo (un toque para cada cosa)"}
MODES = {"keyboard": "Solo teclado", "switch": "Alternar teclado y ratón", "mouse": "Solo ratón"}
REDUCED_ROLES = ["advance", "turn_left", "turn_right", "interact", "list", "move_back", "look_up", "look_down"]
ESSENTIAL = 5       # con las primeras ya se puede jugar; las demás se pueden saltar
_LIST = ["jump", "attack", "interact", "run", "crouch", "inventory", "map", "menu"]


def _bind(rows) -> dict[str, list[str]]:
    return {key(k): [a, b] for k, a, b in rows}


def reduced(game: str = "General", hand: str = "left") -> Profile:
    """W, A, S, D y sus vecinas (o I, J, K, L), sin mover la mano. Se cambian pulsando otras en el asistente."""
    left = hand == "left"
    return Profile(game=game, template="reduced", hand=hand, pause_key=key("F1" if left else "F12"), list_items=[a for a in _LIST if a != "interact"],
                   bindings=_bind(zip("WADEQSRF" if left else "IJLOUKYH", REDUCED_ROLES, [""] * 8)), repeat_ms=150, min_press_ms=80,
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


def mmo(game: str = "General", hand: str = "left") -> Profile:
    """Cuatro teclas para dieciséis habilidades: la primera pulsación abre un grupo y la segunda usa una de las suyas."""
    left = hand == "left"
    p = Profile(game=game, template="mmo", hand=hand, turn_mode="hold", turn_method="mouse_right", advance="auto",
                any_key_stops=False, chat_pause=True, pause_key=key("F1" if left else "F12"))
    p.actions["next_target"] = Action("Siguiente objetivo", [key("Tab")])
    names = ["Atacar", "Curar", "Defensa", "Otros"]
    chords = [[c] for c in "1234567890"] + [["Ctrl", c] for c in "123456"]      # las barras habituales
    for n, chord in enumerate(chords):
        p.actions[f"skill{n + 1}"] = Action(f"{names[n // 4]} {n % 4 + 1}", [key(c) for c in chord])
    p.groups = [{"name": name, "items": [f"skill{i * 4 + j}" for j in range(1, 5)]} for i, name in enumerate(names)]
    p.list_items = ["jump", "inventory", "map", "run", "menu"]
    move = ["move_forward", "move_left", "move_back", "move_right"]
    p.bindings = _bind([*[(k, a, "") for k, a in zip("WASD" if left else "IJKL", move)],
                        *[(k, a, "") for k, a in zip("QERF" if left else "UOYH", GROUPS)],
                        ("Espacio", "next_target", ""), ("T" if left else "P", "interact", ""),
                        ("C" if left else "M", "keep_walking", ""), ("G" if left else "N", "list", "")])
    return p


def build(template: str, game: str = "General", hand: str = "left", mode: str = "keyboard") -> Profile:
    if template == "mmo":
        return mmo(game, hand)
    return reduced(game, hand) if template == "reduced" else general(game, hand, mode)
