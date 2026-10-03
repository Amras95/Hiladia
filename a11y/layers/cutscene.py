"""Memoria de cinemáticas: el texto que pasa solo, traducido al instante la próxima vez.

En las cinemáticas (y en los diálogos automáticos) las frases cambian sin que el jugador pulse nada y a veces
tan deprisa que el OCR y el traductor no llegan a tiempo. La primera vez que se ve una de esas frases, se
guarda un recorte del texto tal como sale en pantalla (en grises, a media resolución), dónde sale, cuánto tarda
en escribirse y en qué orden van las frases. La próxima vez que pase esa cinemática, cada frase se reconoce en
cuanto empieza a aparecer (comparando el recorte, en milésimas de segundo, sin esperar al OCR) y se pone su
traducción guardada, escribiéndose al mismo ritmo que el juego.

- "Pasa solo" = cambia sin que se haya pulsado ninguna tecla ni botón (mover el ratón o los joysticks no
  cuenta). Ver ``platform/input_watch.py``.
- Los recortes se quedan en este ordenador (carpeta de datos de la app → cinematicas); nunca se suben.
- Solo se guardan frases ya traducidas: el texto y su traducción siguen en la caché de traducciones.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

SCALE = 0.5          # los recortes se guardan y se buscan a media resolución
PREFIX = 0.35        # parte izquierda del recorte que basta para saber que la frase está empezando a salir
MIN_PREFIX_PX = 80   # (como mínimo, en píxeles del recorte: unas 8-10 letras; con menos, dos frases que empiezan
                     # igual —"The…", "(I…"— se confundirían)
MATCH = 0.86         # parecido mínimo con la frase entera (TM_CCOEFF_NORMED)
MATCH_PREFIX = 0.92  # ... y con su principio (más estricto: es un trozo más pequeño)
MARGIN = 12          # px (del recorte) alrededor de donde salía, por si se mueve un poco
MAX_SHOTS = 1500     # por juego
MAX_DUR = 15.0       # s: más que esto no es lo que tarda en escribirse una frase
ENTRIES = 40         # cinemáticas cuyo principio se vigila siempre


def game_slug(game: str) -> str:
    s = re.sub(r"[^\w.-]+", "_", game.strip().lower()).strip("_") or "juego"
    return s[:60]


def shot_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


@dataclass
class Shot:
    key: str
    rect: tuple            # dónde salía la frase completa (px del escritorio)
    frame: tuple           # (x, y, ancho, alto) de la imagen en la que salía (si cambia de tamaño, no vale)
    dur: float = 0.0       # lo que tardó en escribirse (0 = salió de golpe)
    style: dict = field(default_factory=dict)
    seen: int = 1
    last: float = 0.0      # cuándo se usó por última vez (time.time)


@dataclass
class Hit:
    key: str
    rect: tuple
    progress: float | None   # None = ya está entera
    style: dict


class CutsceneMemory:
    def __init__(self, root: Path | None, game: str):
        self.root = Path(root) / game_slug(game) if root else None
        self.shots: dict[str, Shot] = {}
        self.runs: list[list[str]] = []          # frases que pasaron solas, en orden (ids)
        self._tpl: dict[str, np.ndarray] = {}     # recortes cargados (id -> grises)
        self._dirty = False
        self._saved_at = 0.0
        # grabación
        self._prev: tuple | None = None           # (id, cuándo empezó) de la última frase de diálogo completa
        self._prev_item = None
        self._prev_small = None
        self._prev_dur = 0.0
        self._run: list[str] = []
        # reproducción
        self._active: tuple[int, int] | None = None   # (cinemática, frase) reconocida por última vez
        self._started: dict[str, float] = {}           # id -> cuándo se reconoció su principio
        self._reject: dict[str, float] = {}            # id -> hasta cuándo no se reconoce (el OCR dijo otra cosa)
        self._load()

    # ------------------------------------------------------------ disco
    def _load(self) -> None:
        if self.root is None:
            return
        idx = self.root / "index.json"
        if not idx.exists():
            return
        try:
            data = json.loads(idx.read_text(encoding="utf-8"))
            for sid, d in data.get("shots", {}).items():
                self.shots[sid] = Shot(d["key"], tuple(d["rect"]), tuple(d["frame"]), float(d.get("dur", 0.0)),
                                       dict(d.get("style", {})), int(d.get("seen", 1)), float(d.get("last", 0.0)))
            self.runs = [list(r) for r in data.get("runs", []) if r]
        except Exception:
            log.warning("No se pudo leer la memoria de cinemáticas de %s", self.root, exc_info=True)

    def save(self, force: bool = False) -> None:
        if self.root is None or not self._dirty:
            return
        if not force and time.monotonic() - self._saved_at < 5.0:
            return
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            data = {"version": 1,
                    "shots": {sid: {"key": s.key, "rect": list(s.rect), "frame": list(s.frame), "dur": round(s.dur, 3),
                                    "style": s.style, "seen": s.seen, "last": round(s.last)}
                              for sid, s in self.shots.items()},
                    "runs": self.runs[-400:]}
            tmp = self.root / "index.json.tmp"
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.root / "index.json")
            self._dirty, self._saved_at = False, time.monotonic()
        except Exception:
            log.warning("No se pudo guardar la memoria de cinemáticas", exc_info=True)

    def close(self) -> None:
        if self._run:
            self._close_run()
        self.save(force=True)

    def template(self, sid: str) -> np.ndarray | None:
        tpl = self._tpl.get(sid)
        if tpl is None and self.root is not None:
            import cv2

            path = self.root / f"{sid}.png"
            if path.exists():
                tpl = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
                if tpl is not None:
                    self._tpl[sid] = tpl
        return tpl

    # -------------------------------------------------------- grabación
    def observe(self, items, small: np.ndarray, frame_rect: tuple, now: float, input_watch) -> None:
        """Cada lectura del OCR. `small`: la imagen en grises a SCALE; `frame_rect`: (x, y, ancho, alto)."""
        if input_watch is None or not getattr(input_watch, "available", False):
            return  # sin saber si se pulsa algo no se distingue una cinemática de un diálogo normal
        done = [it for it in items if getattr(it, "role", "") == "dialogue" and it.translation and not it.live
                and not it.stuck and it.progress is None and it.translation != it.key]
        if not done:
            return
        it = max(done, key=lambda i: i.rect[2] * i.rect[3])   # la frase principal (la más grande)
        sid = shot_id(it.key)
        if self._prev is not None and self._prev[0] == sid:
            return  # sigue la misma
        started = float(getattr(it, "started", 0.0) or now)
        dur = now - started if 0 < now - started < MAX_DUR else 0.0   # lo que ha tardado en escribirse
        if self._prev is not None and not input_watch.pressed_since(self._prev[1]):
            # ha cambiado sola: la de antes y esta forman parte de una cinemática
            if not self._run:
                self._run.append(self._prev[0])
                self._store(self._prev_item, self._prev_small, frame_rect, self._prev_dur)
            self._run.append(sid)
            self._store(it, small, frame_rect, dur)
        elif self._run:
            self._close_run()
        self._prev, self._prev_item, self._prev_small, self._prev_dur = (sid, started), it, small, dur

    def _close_run(self) -> None:
        if len(self._run) >= 2 and self._run not in self.runs:
            self.runs.append(list(self._run))
            self._dirty = True
            log.info("Cinemática recordada: %d frases", len(self._run))
        self._run = []
        self.save()

    def _store(self, it, small: np.ndarray, frame_rect: tuple, dur: float = 0.0) -> None:
        import cv2

        sid = shot_id(it.key)
        old = self.shots.get(sid)
        if old is not None:
            old.seen += 1
            old.last = time.time()
            self._dirty = True
            return
        x, y, w, h = it.rect
        fx, fy = frame_rect[0], frame_rect[1]
        rx, ry = int((x - fx) * SCALE), int((y - fy) * SCALE)
        rw, rh = max(1, int(w * SCALE)), max(1, int(h * SCALE))
        H, W = small.shape[:2]
        if rw < 16 or rh < 6 or rx < 0 or ry < 0 or rx + rw > W or ry + rh > H:
            return
        tpl = small[ry:ry + rh, rx:rx + rw].copy()
        if float(tpl.std()) < 8:
            return
        st = it.style
        style = {}
        if st is not None:
            style = {"bg": list(st.bg), "fg": list(st.fg), "line_h": st.line_h, "lines": st.lines, "sig": st.sig,
                     "highlights": [list(c) for c in getattr(st, "highlights", [])]}
        self.shots[sid] = Shot(it.key, tuple(it.rect), tuple(frame_rect), dur if 0 < dur < MAX_DUR else 0.0,
                               style, 1, time.time())
        self._tpl[sid] = tpl
        if self.root is not None:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(self.root / f"{sid}.png"), tpl)
            except Exception:
                log.debug("No se pudo guardar el recorte de la cinemática", exc_info=True)
        self._dirty = True
        self._trim()

    def _trim(self) -> None:
        if len(self.shots) <= MAX_SHOTS:
            return
        for sid in sorted(self.shots, key=lambda s: self.shots[s].last)[: len(self.shots) - MAX_SHOTS]:
            self.shots.pop(sid, None)
            self._tpl.pop(sid, None)
            if self.root is not None:
                try:
                    (self.root / f"{sid}.png").unlink()
                except OSError:
                    pass
        live = set(self.shots)
        self.runs = [[s for s in r if s in live] for r in self.runs]
        self.runs = [r for r in self.runs if len(r) >= 2]

    # ------------------------------------------------------ reproducción
    def candidates(self) -> list[tuple[int, int]]:
        """(cinemática, frase) que pueden aparecer ahora: las siguientes a la última reconocida y el principio
        de las cinemáticas recordadas."""
        out: list[tuple[int, int]] = []
        if self._active is not None:
            r, i = self._active
            if r < len(self.runs):
                out += [(r, j) for j in range(i, min(len(self.runs[r]), i + 4))]
        first = max(0, len(self.runs) - ENTRIES)
        for r in range(first, len(self.runs)):
            out += [(r, j) for j in range(min(2, len(self.runs[r])))]
        return list(dict.fromkeys(out))

    def reject(self, key: str, now: float, seconds: float = 6.0) -> None:
        """El OCR ha leído otra frase donde se creía reconocer esta: se deja de reconocer un rato (sin esto, la
        traducción saltaría entre las dos en cada lectura)."""
        sid = shot_id(key)
        self._reject[sid] = now + seconds
        self._started.pop(sid, None)
        if self._active is not None and self.runs[self._active[0]][self._active[1]] == sid:
            self._active = None

    def watch(self, small: np.ndarray, frame_rect: tuple, now: float) -> list[Hit]:
        """¿Está empezando a salir (o ya está) alguna frase de una cinemática recordada?"""
        import cv2

        if not self.runs:
            return []
        hits: list[Hit] = []
        H, W = small.shape[:2]
        seen_ids = set()
        for r, i in self.candidates():
            sid = self.runs[r][i]
            if sid in seen_ids or self._reject.get(sid, 0.0) > now:
                continue
            seen_ids.add(sid)
            shot = self.shots.get(sid)
            if shot is None or tuple(shot.frame[2:]) != tuple(frame_rect[2:]):
                continue  # otra resolución: el recorte no valdría
            tpl = self.template(sid)
            if tpl is None:
                continue
            x, y, w, h = shot.rect
            rx = int((x - frame_rect[0]) * SCALE)
            ry = int((y - frame_rect[1]) * SCALE)
            th, tw = tpl.shape[:2]
            x0, y0 = max(0, rx - MARGIN), max(0, ry - MARGIN)
            x1, y1 = min(W, rx + tw + MARGIN), min(H, ry + th + MARGIN)
            if x1 - x0 < tw or y1 - y0 < th:
                continue
            win = small[y0:y1, x0:x1]
            full = float(cv2.matchTemplate(win, tpl, cv2.TM_CCOEFF_NORMED).max())
            progress: float | None = None
            if full < MATCH:
                pw = max(MIN_PREFIX_PX, int(tw * PREFIX))
                if pw >= tw:
                    continue
                pre = tpl[:, :pw]
                if float(pre.std()) < 8:
                    continue
                pwin = small[y0:y1, x0:min(W, rx + pw + MARGIN)]
                if pwin.shape[1] < pw or float(cv2.matchTemplate(pwin, pre, cv2.TM_CCOEFF_NORMED).max()) < MATCH_PREFIX:
                    self._started.pop(sid, None)
                    continue
                t0 = self._started.setdefault(sid, now)
                progress = min(0.97, max(PREFIX, (now - t0) / shot.dur)) if shot.dur > 0 else None
            else:
                self._started.setdefault(sid, now)
            self._active = (r, i)
            shot.last = time.time()
            hits.append(Hit(shot.key, shot.rect, progress, shot.style))
        return hits
