"""«Sin esfuerzo»: reparte los controles de un juego entre las teclas cómodas de una persona, con reglas fijas."""
from __future__ import annotations

import copy
from dataclasses import replace

from .actions import MOVES, TURNS
from .keys import ESC, _POS, _ROWS, key
from .person import Person
from .profile import Profile

# De la acción más necesaria a la menos
FREE = ["advance", "turn_left", "turn_right", "interact", "list", "move_back", "jump", "attack"]
FIXED = ["interact", "move_forward", "move_back", "move_left", "move_right", "list", "menu_mode", "cancel", "menu"]
_ALIAS = {"advance": "move_forward", "turn_left": "move_left", "turn_right": "move_right"}


def _crosses() -> list[dict[str, str]]:
    """Grupos de cuatro teclas con forma de flechas: W A S D, I J K L, las flechas, el teclado numérico…"""
    found = [("Arriba", "Izquierda", "Abajo", "Derecha"), ("8 num.", "4 num.", "2 num.", "6 num."),
             ("8 num.", "4 num.", "5 num.", "6 num.")]
    for above, row in zip(_ROWS, _ROWS[1:]):
        for up in (0, 1):                 # las filas están torcidas: sobre la S quedan la W y la E
            found += [(above[i + up], row[i - 1], row[i], row[i + 1]) for i in range(1, len(row) - 1)]
    return [dict(zip(MOVES_ORDER, map(key, names))) for names in found]


MOVES_ORDER = ("move_forward", "move_left", "move_back", "move_right")
_CROSSES = _crosses()


def _place(keys: list[str], actions: list[str]) -> dict[str, str]:
    """acción -> tecla. Las direcciones van donde la mano las espera; el resto, por comodidad."""
    side = {_ALIAS.get(a, a): a for a in actions if _ALIAS.get(a, a) in MOVES}
    whole = [c for c in _CROSSES if set(c.values()) <= set(keys)]
    spots = min(whole, key=lambda c: sum(map(keys.index, c.values())), default={})    # `keys` va de más a menos cómoda
    if not spots:                         # tres en fila: izquierda, avanzar, derecha
        spots = next(({"move_left": c["move_left"], "move_forward": c["move_back"], "move_right": c["move_right"]}
                      for c in _CROSSES if "move_back" not in side
                      and {c["move_left"], c["move_back"], c["move_right"]} <= set(keys)), {})
    placed = {side[m]: k for m, k in spots.items() if m in side}
    free = [k for k in keys if k not in placed.values()]
    placed |= dict(zip([a for a in actions if a not in placed], free))
    for first, second, axis in (("move_left", "move_right", 1), ("move_forward", "move_back", 0)):
        if not spots and first in side and second in side and side[first] != "advance":
            a, b = placed[side[first]], placed[side[second]]
            if a in _POS and b in _POS and _POS[a][axis] > _POS[b][axis]:
                placed[side[first]], placed[side[second]] = b, a
    return placed


TURN_PX = 600                         # cada toque gira más que en las otras plantillas: hacen falta menos
SCAN_MS = 2000                        # con una o dos teclas, la lista avanza sola
PAUSE_KEYS = [key(f"F{n}") for n in (1, 12, 11, 10, 9, 8, 7, 6, 5)]     # siempre queda una: hay ocho teclas como mucho


def order(person: Person, fixed_camera: bool) -> list[str]:
    if fixed_camera:                  # quien puede mantener anda manteniendo: no le hace falta el modo menú
        return [a for a in FIXED if a != "menu_mode" or person.hold != "yes"]
    if person.mouse == "yes":         # la cámara se gira con el ratón: esas teclas quedan para otras cosas
        return [a for a in FREE if a not in TURNS] + [a for a in FREE if a in TURNS]
    return FREE


def build(person: Person, base: Profile, fixed_camera: bool) -> Profile:
    """Perfil nuevo que conserva las teclas del juego y los permisos de `base`."""
    wanted = [a for a in order(person, fixed_camera) if a not in base.absent]
    last = [] if fixed_camera else ["menu_mode"]
    if base.auto_menu and "menu_mode" in wanted:      # cambia solo: su tecla queda para otra cosa
        wanted.remove("menu_mode")
        last = ["menu_mode"]
    # si faltan acciones para tantas teclas, se completan con las de la lista
    spare = [a for a in base.actions if a in base.list_items and a not in (*wanted, *base.absent, *MOVES)]
    n = len(person.keys)
    on_keys = [*wanted, *spare][:n]
    if fixed_camera and n == 5:           # andar en las cuatro direcciones; usar queda la primera de la lista
        on_keys = [*MOVES, "list"]
    elif "list" not in on_keys:
        on_keys[-1:] = ["list"]
    useless = {"advance", *TURNS} if fixed_camera else {"move_forward", "move_left", "move_right"}
    extra = [] if fixed_camera else ["look_up", "look_down"]
    items = [a for a in dict.fromkeys([*wanted, *(a for a in base.list_items if a != "menu_mode"), *extra,
                                       *[a for g in base.groups for a in g["items"] if a],
                                       *last])
             if a not in on_keys and a not in useless and a not in base.absent and a != "list"]
    emergency = base.emergency_key if base.emergency_key not in person.keys else ESC
    pause = next(k for k in (base.pause_key, *PAUSE_KEYS) if k not in person.keys and k != emergency)
    taps, scan = person.hold != "yes", n < 3
    p = replace(copy.deepcopy(base), template="effortless", mode="keyboard", fixed_camera=fixed_camera,
                bindings={}, list_items=items, groups=[], pause_key=pause, emergency_key=emergency,
                advance="auto", turn_mode="step", directions=taps, tap_only=taps, hold_extends=not taps,
                # con una o dos teclas, abrir la lista ya detiene: si no, habría que esperar a que llegara «Avanzar»
                any_key_stops=scan, turn_without_stop=True, steer_walking=False, layer_mode="oneshot",
                turn_px=base.turn_px if base.template == "effortless" else max(base.turn_px, TURN_PX),
                scan_ms=SCAN_MS if scan else 0, ignore_neighbors=True, chat_pause=False, list_keep_open=False,
                min_press_ms=person.min_press_ms, repeat_ms=person.repeat_ms)
    place = {k: a for a, k in _place(person.keys, on_keys).items()}
    p.bindings = {k: [place[k], ""] for k in person.keys if k in place}
    p.validate()
    return p
