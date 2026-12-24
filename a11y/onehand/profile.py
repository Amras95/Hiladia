"""Perfil de un juego: qué tecla pide cada acción y con qué ajustes. Un archivo JSON por juego."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .actions import GROUPS, SPECIAL, TURNS, Action, defaults, order_chord, valid_chord
from .keys import ESC, WINDOWS_KEYS, is_valid, key

log = logging.getLogger(__name__)
VERSION = 1
CHOICES = {"template": ("reduced", "general", "mmo", "effortless"), "hand": ("left", "right"), "mode": ("keyboard", "switch", "mouse"),
           "route": ("guide", "remap"), "advance": ("step", "auto"), "turn_mode": ("step", "hold"),
           "turn_method": ("mouse", "mouse_right", "keys"), "layer_mode": ("oneshot", "hold")}
RANGES = {"step_ms": (100, 3000), "turn_px": (10, 3000), "turn_ms": (50, 1000), "turn_speed": (50, 5000),
          "repeat_ms": (0, 2000), "min_press_ms": (0, 1000), "emergency_ms": (500, 5000),
          "scan_ms": (0, 10000)}


@dataclass
class Profile:
    game: str = "General"
    template: str = "reduced"
    hand: str = "left"
    mode: str = "keyboard"            # keyboard (solo teclado) | switch (alternar) | mouse (solo ratón)
    route: str = "guide"              # guide (no toca nada) | remap (cambia las teclas)
    single_player: bool = False       # sin marcar se trata como juego en línea: no hay tramos con duración fija
    risk_accepted: bool = False
    bindings: dict[str, list[str]] = field(default_factory=dict)   # tecla -> [acción, acción de la 2.ª capa] ("" = nada)
    actions: dict[str, Action] = field(default_factory=defaults)
    list_items: list[str] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)   # [] o cuatro {"name", "items"}, con cuatro acciones cada uno
    advance: str = "step"             # step (tramo corto) | auto (andar seguido)
    step_ms: int = 600
    turn_mode: str = "step"           # step (un paso por pulsación) | hold (gira mientras se mantiene)
    turn_method: str = "mouse"
    turn_px: int = 300                # depende de la sensibilidad de cada juego
    turn_ms: int = 200                # paso con las teclas de girar del juego
    turn_speed: int = 1500            # píxeles por segundo al mantener
    steer_walking: bool = True        # yendo hacia delante, «izquierda» y «derecha» giran la cámara
    hold_extends: bool = False        # un toque hace un paso; mantener sigue andando o girando hasta soltar
    any_key_stops: bool = True
    turn_without_stop: bool = False
    layer_mode: str = "oneshot"       # oneshot (pulsar y soltar) | hold (mantener)
    list_keep_open: bool = False
    group_keep_open: bool = False     # el grupo sigue abierto tras usar una habilidad
    scan_ms: int = 0                  # la lista avanza sola cada tanto y cualquier tecla usa la marcada (0 = no)
    directions: bool = False          # un toque anda en una dirección y otro para
    tap_only: bool = False            # mantener una tecla hace lo mismo que tocarla
    fixed_camera: bool = False        # el juego no deja girar la cámara (solo cambia el reparto de «Sin esfuerzo»)
    auto_menu: bool = False           # el modo menú se pone y se quita solo al ver los menús del juego (ver menus.py)
    repeat_ms: int = 0
    min_press_ms: int = 0
    ignore_neighbors: bool = False
    pause_key: str = key("F1")
    emergency_key: str = ESC
    emergency_ms: int = 2000
    chat_pause: bool = False
    absent: list[str] = field(default_factory=list)   # acciones que este juego no tiene
    known_keys: str = ""              # juego conocido cuyas teclas ya se han puesto (ver games.py)
    known_rev: int = 1                # hasta qué ampliación de esas teclas tiene
    guide_done: list[str] = field(default_factory=list)
    version: int = VERSION

    def __post_init__(self) -> None:
        self.validate()

    # ------------------------------------------------------------- consulta
    @property
    def walks_by_steps(self) -> bool:
        return self.advance == "step" and self.single_player

    def action_name(self, action: str) -> str:
        if action in SPECIAL:
            return SPECIAL[action]
        if action in GROUPS and self.groups:
            return self.groups[GROUPS.index(action)]["name"]
        a = self.actions.get(action)
        return a.name if a else ""

    def known(self, action: str) -> bool:
        return action in SPECIAL or action in self.actions or (action in GROUPS and bool(self.groups))

    def key_for(self, action: str, layer: int = 0) -> str:
        return next((k for k, acts in self.bindings.items() if acts[layer] == action), "")

    # -------------------------------------------------------------- cambios
    def assign(self, k: str, action: str, layer: int = 0) -> None:
        """Pone una acción en una tecla. La acción deja la tecla que tuviera en esa capa."""
        if not self.assignable(k):
            raise ValueError("Esa tecla está reservada")
        for other in list(self.bindings):
            if action and self.bindings[other][layer] == action:
                self.bindings[other][layer] = ""
        self.bindings.setdefault(k, ["", ""])[layer] = action
        self.bindings = {b: a for b, a in self.bindings.items() if any(a)}

    def assignable(self, k: str) -> bool:
        return is_valid(k) and k not in (self.emergency_key, self.pause_key, ESC) and k not in WINDOWS_KEYS

    def add_custom(self, name: str, chord: list[str]) -> str:
        if not name.strip() or not chord or not valid_chord(chord):
            raise ValueError("Hace falta un nombre y una combinación de una sola tecla con sus modificadores")
        n = 1
        while f"custom{n}" in self.actions:
            n += 1
        self.actions[f"custom{n}"] = Action(name.strip()[:60], order_chord(chord))
        return f"custom{n}"

    def validate(self) -> None:
        """Deja el perfil utilizable aunque el archivo se haya editado a mano."""
        base = {f.name: f for f in fields(self)}
        for name, options in CHOICES.items():
            if getattr(self, name) not in options:
                setattr(self, name, base[name].default)
        for name, (lo, hi) in RANGES.items():
            v = getattr(self, name)
            ok = isinstance(v, (int, float)) and not isinstance(v, bool)
            setattr(self, name, max(lo, min(hi, int(v))) if ok else base[name].default)
        if 0 < self.scan_ms < 500:
            self.scan_ms = 500
        if not isinstance(self.known_rev, int):
            self.known_rev = 1
        if not isinstance(self.known_keys, str):
            self.known_keys = ""
        for name, f in base.items():
            if isinstance(f.default, bool):
                setattr(self, name, getattr(self, name) is True)
        if not is_valid(self.emergency_key) or self.emergency_key.startswith("mouse:"):
            self.emergency_key = ESC
        if not is_valid(self.pause_key) or self.pause_key == self.emergency_key:
            self.pause_key = key("F1")
        for a in self.actions.values():
            a.chord = order_chord(a.chord) if a.chord and valid_chord(a.chord) else []
        groups = [g for g in self.groups if isinstance(g, dict)] if isinstance(self.groups, list) else []
        self.groups = []
        for i in range(len(GROUPS) if groups else 0):        # siempre cuatro, aunque falte alguno en el archivo
            g = groups[i] if i < len(groups) else {}
            items = g.get("items") if isinstance(g.get("items"), list) else []
            self.groups.append({"name": str(g.get("name") or "").strip()[:40] or f"Grupo {i + 1}",
                                "items": [a if isinstance(a, str) and a in self.actions else ""
                                          for a in (items + [""] * 4)[:4]]})
        clean: dict[str, list[str]] = {}
        for k, acts in (self.bindings.items() if isinstance(self.bindings, dict) else ()):
            if self.assignable(k) and isinstance(acts, list):
                two = [a if isinstance(a, str) and self.known(a) else "" for a in (acts + ["", ""])[:2]]
                if any(two):
                    clean[k] = two
        self.bindings = clean
        self.absent = [a for a in self.absent if a in self.actions] if isinstance(self.absent, list) else []
        self.list_items = [a for a in dict.fromkeys(self.list_items) if a in self.actions or a in TURNS or a in ("advance", "menu_mode")]


def from_dict(data: dict) -> Profile:
    names = {f.name for f in fields(Profile)}
    kw = {k: v for k, v in data.items() if k in names and k != "actions"}
    actions = defaults()
    for aid, d in (data.get("actions") or {}).items():
        if isinstance(d, dict) and str(d.get("name", "")).strip():
            actions[str(aid)] = Action(str(d["name"])[:60], list(d.get("chord") or []), d.get("toggle") is True)
    kw["version"] = VERSION
    return Profile(actions=actions, **kw)


class ProfileStore:
    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def path(self, game: str) -> Path:
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", game).strip(" .") or "General"
        return self.folder / f"{safe[:100]}.json"

    def load(self, game: str) -> Profile | None:
        p = self.path(game)
        if not p.exists():
            return None
        try:
            prof = from_dict(json.loads(p.read_text(encoding="utf-8")))
            prof.game = game
            return prof
        except Exception:
            log.exception("Perfil dañado: %s; se aparta una copia", p)
            try:
                p.replace(p.with_suffix(".json.bak"))
            except OSError:
                pass
            return None

    def save(self, profile: Profile) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        p = self.path(profile.game)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(profile), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
