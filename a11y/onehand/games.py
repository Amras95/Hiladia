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
    fixed_camera: bool = False
    absent: tuple[str, ...] = ()                 # acciones habituales que este juego no tiene
    blue_menus: bool = False                     # sus menús, combates y diálogos son cuadros azules (ver menus.py)
    added: tuple[str, ...] = ()                  # acciones que llegaron después: se añaden a los perfiles que ya había
    rev: int = 1                                 # sube cada vez que se añaden
    pause_key: str = ""                          # si el juego usa la de partida para otra cosa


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
    # Fuente: la pantalla «Comandos asignados» (F9) del propio juego, el 24-12-2026
    KnownGame("Final Fantasy VII (Steam Edition)", ("final fantasy vii steam edition",), {
        "interact": ("Confirmar", "Espacio", False), "cancel": ("Cancelar", "C", False), "menu": ("Menú", "X", False),
        "run": ("Correr (sí/no)", "Mayús", True), "flee": ("Huir del combate (sí/no)", "Ctrl+E", True),
        "no_encounters": ("Sin encuentros (sí/no)", "F2", False), "easy": ("Batallas más fáciles (sí/no)", "F1", False),
        "speed": ("Velocidad x3 (sí/no)", "F3", False), "switch": ("Cambiar", "Z", False),
        "targets": ("Cambiar punto de vista / blancos", "T", False), "view": ("Cambiar punto de vista", "G", False),
        "map": ("Cambiar mapa", "M", False), "pause_game": ("Pausa / ir a «Seleccionar» al poner nombres", "P", False),
    }, ("run", "flee", "no_encounters", "easy", "speed", "switch", "targets", "view", "map", "pause_game"), fixed_camera=True,
        absent=("attack", "aim", "jump", "reload", "crouch", "inventory", "slot1", "slot2", "slot3", "keep_walking"),
        blue_menus=True, pause_key="F12", added=("run", "flee"), rev=2),
)


def find(*names: str) -> KnownGame | None:
    text = " | ".join(names).lower()
    return next((g for g in KNOWN if any(m in text for m in g.marks)), None)


def has_menus(p: Profile) -> bool:
    """¿Sabe Hiladia reconocer en pantalla los menús de este juego?"""
    return any(g.blue_menus for g in KNOWN if g.name == p.known_keys)


def _action(name: str, keys: str, toggle: bool) -> Action:
    return Action(name, [key(k) for k in keys.split("+")], toggle)


def _extend(p: Profile, game: KnownGame) -> None:
    """Añade a un perfil ya hecho lo que se ha preparado después, sin cambiar sus teclas."""
    if p.known_rev >= game.rev:
        return
    new = [a for a in game.added if a not in p.list_items and not p.key_for(a)]
    for a in game.added:
        p.actions[a] = _action(*game.actions[a])
    p.absent = [a for a in p.absent if a not in game.added]
    at = max((p.list_items.index(a) + 1 for a in ("cancel", "menu") if a in p.list_items), default=0)
    p.list_items[at:at] = new
    p.known_rev = game.rev


def apply(p: Profile, game: KnownGame | None) -> bool:
    """Pone las teclas del juego una sola vez y sin tocar las que ya se hubieran cambiado a mano."""
    if game is None:
        return False
    if p.known_keys == game.name:
        _extend(p, game)
        return False
    base = defaults()
    for aid, (name, k, toggle) in game.actions.items():
        if aid not in p.actions or p.actions[aid] == base.get(aid):
            p.actions[aid] = _action(name, k, toggle)
    p.list_items = [a for a in dict.fromkeys([*game.extra_list, *p.list_items] if game.absent else
                                             [*p.list_items, *game.extra_list]) if a not in game.absent]
    p.absent += [a for a in game.absent if a not in p.absent]
    p.fixed_camera = p.fixed_camera or game.fixed_camera
    if game.pause_key and key(game.pause_key) not in p.bindings:
        p.pause_key = key(game.pause_key)
    p.auto_menu = p.auto_menu or game.blue_menus
    if game.camera_keys and p.turn_method == "mouse":
        p.turn_method = "keys"
    p.known_keys, p.known_rev = game.name, game.rev
    p.validate()
    return True
