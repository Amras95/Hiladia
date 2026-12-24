"""Tablero de la capa 4: ocho botones grandes en el borde de la pantalla y el centro libre para ver el juego.

Seis botones cambian con cada página. «Más» (abajo) y «Descansar» (abajo a la derecha) están siempre en su sitio.
Mirar al centro nunca elige nada.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..onehand.actions import SPECIAL, TURNS
from ..onehand.profile import Profile

log = logging.getLogger(__name__)

MORE, REST = "more", "rest"
SLOTS = ("top_left", "top", "top_right", "left", "right", "bottom_left")       # los que cambian con la página
SLOT_NAMES = {"top_left": "Arriba a la izquierda", "top": "Arriba", "top_right": "Arriba a la derecha",
              "left": "Izquierda", "right": "Derecha", "bottom_left": "Abajo a la izquierda"}
MAX_PAGES = 4
_FIRST = ("attack", "advance", "interact", "turn_left", "turn_right", "jump")
_SECOND = ("menu", "look_up", "inventory", "run", "map", "look_down")
_WHERE = {"top_left": (0, 0), "top": (1, 0), "top_right": (2, 0), "left": (0, 1), "right": (2, 1),
          "bottom_left": (0, 2), MORE: (1, 2), REST: (2, 2)}
Rect = tuple[float, float, float, float]


def usable(p: Profile, action: str) -> bool:
    """¿Se puede pedir con la mirada? Las capas, los grupos y la lista son atajos para pocas teclas: aquí hay páginas."""
    if action in SPECIAL:
        return action in TURNS or action == "advance"
    a = p.actions.get(action)
    return bool(a and a.chord)


def default_pages(p: Profile) -> list[list[str]]:
    pages = [[a if usable(p, a) else "" for a in page] for page in (_FIRST, _SECOND)]
    return [page for page in pages if any(page)]


@dataclass
class Board:
    game: str = "General"
    pages: list[list[str]] = field(default_factory=list)
    risk_accepted: bool = False

    def clean(self, p: Profile) -> "Board":
        """Quita lo que ya no existe en el perfil del juego. Sin nada útil, vuelve al de partida."""
        pages = []
        for page in self.pages[:MAX_PAGES] if isinstance(self.pages, list) else []:
            if isinstance(page, list):
                page = [a if isinstance(a, str) and usable(p, a) else "" for a in (page + [""] * 6)[:6]]
                if any(page):
                    pages.append(page)
        self.pages = pages or default_pages(p)
        self.risk_accepted = self.risk_accepted is True
        return self


class BoardStore:
    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def path(self, game: str) -> Path:
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", game).strip(" .") or "General"
        return self.folder / f"{safe[:100]}.json"

    def load(self, game: str, p: Profile) -> Board:
        path = self.path(game)
        if path.exists():
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                return Board(game, d.get("pages"), d.get("risk_accepted")).clean(p)
            except Exception:
                log.exception("Tablero dañado: %s; se usa el de partida", path)
        return Board(game).clean(p)

    def save(self, board: Board) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.path(board.game)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(board), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)


def layout(width: float, height: float, size: int) -> dict[str, Rect]:
    """Sitio de cada botón. `size` es el tanto por ciento de la pantalla que ocupa cada uno, a lo ancho y a lo alto."""
    w, h = width * size / 100, height * size / 100
    m = min(width, height) * 0.015
    xs, ys = (m, (width - w) / 2, width - w - m), (m, (height - h) / 2, height - h - m)
    return {name: (xs[c], ys[r], w, h) for name, (c, r) in _WHERE.items()}


def nearest(every: dict[str, Rect], x: float, y: float, width: float, height: float, current: str = "") -> str:
    """Para la cámara, que acierta por zonas: el botón más cercano a la mirada, o «» si lo más cercano es el centro."""
    def far(name: str) -> float:
        rx, ry, w, h = every[name] if name else (width / 2, height / 2, 0, 0)
        d = ((rx + w / 2 - x) / width) ** 2 + ((ry + h / 2 - y) / height) ** 2
        return d * (0.6 if name and name == current else 1.0)          # el que ya se miraba no se pierde por poco
    return min(("", *every), key=far)


def hit(rects: dict[str, Rect], x: float, y: float, current: str = "") -> str:
    """Botón que se mira. El que ya se estaba mirando se sale un poco: así el temblor no lo pierde."""
    def inside(name: str, extra: float) -> bool:
        rx, ry, w, h = rects[name]
        return rx - w * extra <= x <= rx + w * (1 + extra) and ry - h * extra <= y <= ry + h * (1 + extra)
    if current in rects and inside(current, 0.15):
        return current
    return next((n for n in rects if inside(n, 0.0)), "")
