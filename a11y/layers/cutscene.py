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
- Lo que se graba es siempre el texto ORIGINAL del juego. Si la captura llega a ver nuestra propia traducción
  (captura de pantalla sin poder ocultar el overlay, «Mostrar en streams»…), las zonas donde estaba dibujada
  (`covered`) no cuentan: ni se graban sus recortes ni el repaso lee lo que hay en ellas.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

SCALE = 0.5          # los recortes se guardan y se buscan a media resolución
PREFIX = 0.35        # parte izquierda del recorte que basta para saber que la frase está empezando a salir
MIN_PREFIX_PX = 80   # (como mínimo, en píxeles del recorte: unas 8-10 letras; con menos, dos frases que empiezan
                     # igual —"The…", "(I…"— se confundirían)
MATCH = 0.86         # parecido mínimo con la frase entera (TM_CCOEFF_NORMED)
MATCH_PREFIX = 0.92  # ... y con su principio (más estricto: es un trozo más pequeño)
MIN_PREFIX_ARMED = 20  # con la cinemática en marcha, basta con las primeras 2-3 letras de la frase que toca
MATCH_ARMED = 0.88
STICKY = 0.8        # s que se mantiene una frase reconocida aunque un fotograma no se reconozca
ARMED_FOR = 8.0      # s que se sigue esperando la siguiente frase de la cinemática
THUMB = (32, 18)     # miniatura de la pantalla para reconocer los segundos de antes de una cinemática
LEAD_KEEP = 6.0      # s de miniaturas que se guardan
LEAD_DIFF = 7.0      # diferencia media máxima (0-255) para dar por buena una miniatura
ARMED_PAUSE = 20.0   # ... si faltan frases (puede haber una escena sin texto en medio)
BACKLOG_SECONDS = 240.0  # se guardan (comprimidas, en memoria) las imágenes de los últimos 4 minutos...
BACKLOG_BYTES = 150_000_000  # ... mientras no ocupen más de esto...
BACKLOG_EVERY = 0.4     # ... como mucho una cada 0,4 s, y solo cuando la pantalla cambia
BACKLOG_BEFORE = 10.0   # al recordar una cinemática se repasa también lo que hubo hasta 10 s antes
JUMP_EVERY = 0.1        # s: como mucho una imagen "de justo antes de un cambio grande" así de a menudo
MARGIN = 12          # px (del recorte) alrededor de donde salía, por si se mueve un poco
MAX_SHOTS = 1500     # por juego
MAX_DUR = 15.0       # s: más que esto no es lo que tarda en escribirse una frase
ENTRIES = 40         # cinemáticas cuyo principio se vigila siempre
RUN_IDLE = 8.0       # s sin frases nuevas: la cinemática ha terminado
REVIEW_AFTER = 15.0  # s desde la última frase para empezar el repaso
PAUSE_MAX = 45.0     # s: si vuelve a haber frases solas antes de esto, era una pausa y es la misma cinemática
MIN_CHARS = 12       # frases más cortas no se recuerdan (se confundirían con el principio de otras)
MAX_SHOWN = 20.0     # s: lo más que se mantiene una frase solo por lo que duró en pantalla la otra vez


_MARKUP = re.compile(r"\[[^\]]*\]|[{}]")
_TRAILING = re.compile(r"[\s.…,;:!?¡¿'\"\-–—]+$")


def _norm(key: str) -> str:
    return " ".join(_MARKUP.sub(" ", key).lower().split())


def grows_into(short: str, long: str) -> bool:
    """¿`short` es la misma frase que `long`, a medio escribir? ("Ayer fui" → "Ayer fui a mi casa"; "Why go this fa"
    → "Why go this far?"), aunque el OCR haya leído alguna letra distinta."""
    a, b = _norm(short), _norm(long)
    if not a or len(a) >= len(b):
        return False
    if b.startswith(a):
        return True
    a2 = _TRAILING.sub("", a)          # "Ayer fui..." (los puntos de la animación de escribir)
    if len(a2) >= 4 and b.startswith(a2):
        return True
    return len(a) >= 8 and SequenceMatcher(None, a, b[:len(a)]).ratio() >= 0.85


def _pieces_of(part: str, whole: str) -> bool:
    """¿`part` son trozos sueltos de `whole`, en orden? ("Sorry, mayb verdict is": el principio de cada línea de una
    frase de dos líneas, leído a medias)."""
    at = 0
    words = part.split()
    for w in words:
        i = whole.find(w, at)
        if i < 0:
            return False
        at = i + len(w)
    return len(words) >= 3


def _scrolls(a: str, b: str) -> bool:
    """¿`b` es `a` desplazado (texto que pasa de derecha a izquierda)? Un trozo del medio o del final de `a`
    está al principio de `b`."""
    if len(a) < 16 or len(b) < 16:
        return False
    p = 0
    while p < min(len(a), len(b)) and a[p] == b[p]:
        p += 1   # lo que no se mueve (un título delante de la cinta: "AIBA's Trivia")
    for start in range(p, min(len(b) - 12, p + 12)):
        w = b[start:start + 12]
        idx = a.find(w, start + 3)
        if idx != -1:
            return True   # lo que en `a` estaba más a la derecha, en `b` está más a la izquierda
    return False


def _band(a: tuple, b: tuple) -> bool:
    """¿Misma franja horizontal de la pantalla? (misma altura, solapándose en horizontal)"""
    tol = max(10, 0.7 * min(a[3], b[3]))
    return abs(a[1] - b[1]) <= tol and min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0])


def _ui_junk(key: str) -> bool:
    """Barra de controles leída con los iconos como letras ("alSChoose Optionsove Cars or", "/ 11 Move Camera"):
    no es una frase de la cinemática."""
    from .translation import _junk_token

    toks = _MARKUP.sub(" ", key).split()[:-1]   # la última palabra puede estar a medio escribir ("…the m")
    return any(_junk_token(t) and any(c.isalpha() for c in t) for t in toks) and not re.search(r"[.!?…]\S*$", key) \
        or bool(re.search(r"(Move|Choose) ?(Cursor|Camera|Options)|Space ?Check", key))


def same_place(a: tuple, b: tuple) -> bool:
    """¿Salen en el mismo sitio? (la versión a medio escribir cabe dentro de la completa y empieza a la misma altura)"""
    tol = max(10, 0.7 * min(a[3], b[3]))
    return abs(a[1] - b[1]) <= tol and _overlap(a, b) > 0.5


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
    shown: float = 0.0     # cuánto tiempo estuvo en pantalla (hasta la siguiente frase)
    checked: bool = False  # leída con calma en el repaso (no solo en directo)


@dataclass
class Hit:
    key: str
    rect: tuple
    progress: float | None   # None = se pone entera
    style: dict
    typing: bool = False     # el juego aún la está escribiendo
    sid: str = ""


class CutsceneMemory:
    def __init__(self, root: Path | None, game: str):
        self.root = Path(root) / game_slug(game) if root else None
        self.shots: dict[str, Shot] = {}
        self.runs: list[list[str]] = []          # frases que pasaron solas, en orden (ids)
        self._tpl: dict[str, np.ndarray] = {}     # recortes cargados (id -> grises)
        self._dirty = False
        self._saved_at = 0.0
        # grabación
        self._pending: dict | None = None         # la frase de diálogo actual (su versión más completa)
        self._run: list[str] = []
        self._run_gap = 0.0                       # s entre las dos primeras frases de esta cinemática
        self._closed: list[str] = []              # la última cinemática cerrada (por si solo era una pausa sin texto)
        # reproducción
        self._active: tuple[int, int] | None = None   # (cinemática, frase) reconocida por última vez
        self._started: dict[str, float] = {}           # id -> cuándo se reconoció su principio
        self._reject: dict[str, float] = {}            # id -> hasta cuándo no se reconoce (el OCR dijo otra cosa)
        self._active_until = 0.0
        self._masks: dict[str, np.ndarray] = {}
        self._alias: dict[str, str] = {}               # frase a medio escribir (borrada) -> la completa
        self._complete: dict[str, float] = {}          # id -> cuándo se vio entera por última vez (en esta pasada)
        self._hold: dict[str, tuple] = {}              # frases reconocidas hace un momento (no se sueltan por un fotograma)
        self._since: dict[str, tuple] = {}             # id -> (desde cuándo está puesta, última vez) en esta pasada
        self._thumbs: deque = deque()                  # (cuándo, miniatura) de los últimos segundos
        self.leads: dict[str, list] = {}               # cinemática -> miniaturas de los segundos de antes
        self._run_lead: list = []
        self._run_t0 = 0.0
        self._last_line_t = 0.0
        self._backlog: deque = deque()                 # (cuándo, JPEG, rect, zonas tapadas) del último minuto y medio
        self._backlog_size = 0
        self._backlog_lock = threading.Lock()          # (la grabadora guarda imágenes desde su propio hilo)
        self._latest: tuple | None = None              # la última imagen del tramo de BACKLOG_EVERY en curso
        self._latest_tiny: np.ndarray | None = None
        self._slot_t = 0.0
        self._jump_t = 0.0
        self.jobs: list[dict] = []                     # cinemáticas pendientes de repasar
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
                                       dict(d.get("style", {})), int(d.get("seen", 1)), float(d.get("last", 0.0)),
                                       float(d.get("shown", 0.0)), bool(d.get("checked", False)))
            self.runs = [list(r) for r in data.get("runs", []) if r]
            self.leads = {k: v for k, v in data.get("leads", {}).items() if isinstance(v, list)}
        except Exception:
            log.warning("No se pudo leer la memoria de cinemáticas de %s", self.root, exc_info=True)
            return
        if self.consolidate():
            self.save(force=True)

    def save(self, force: bool = False) -> None:
        if self.root is None or not self._dirty:
            return
        if not force and time.monotonic() - self._saved_at < 5.0:
            return
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            data = {"version": 1,
                    "shots": {sid: {"key": s.key, "rect": list(s.rect), "frame": list(s.frame), "dur": round(s.dur, 3),
                                    "style": s.style, "seen": s.seen, "last": round(s.last),
                                    "shown": round(s.shown, 2), "checked": s.checked}
                              for sid, s in self.shots.items()},
                    "runs": self.runs[-400:],
                    "leads": {k: v for k, v in self.leads.items() if k.split("|") in self.runs[-400:]}}
            tmp = self.root / "index.json.tmp"
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.root / "index.json")
            self._dirty, self._saved_at = False, time.monotonic()
        except Exception:
            log.warning("No se pudo guardar la memoria de cinemáticas", exc_info=True)

    def close(self) -> None:
        p = self._pending
        if p is not None and p["auto"]:
            self._commit(p)
        self._pending = None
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
    def observe(self, items, small: np.ndarray, frame_rect: tuple, now: float, input_watch,
                covered: list | tuple = ()) -> None:
        """Cada lectura del OCR. `small`: la imagen en grises a SCALE; `frame_rect`: (x, y, ancho, alto).
        `covered`: zonas donde la captura está viendo nuestra propia traducción (vacío si no la ve).

        Una frase que se está escribiendo pasa por varias versiones ("The", "The night", …): se guarda solo la
        última (la completa), cuando ya ha salido la siguiente. Si la siguiente salió sin pulsar nada, las dos son
        parte de una cinemática. Lo que está debajo de nuestra traducción no se graba: en esa imagen no se ve el
        inglés (manda la última versión limpia que se vio)."""
        if input_watch is None or not getattr(input_watch, "available", False):
            return  # sin saber si se pulsa algo no se distingue una cinemática de un diálogo normal
        from .notifications import is_notification

        # No hace falta que esté traducida: en las cinemáticas la frase a veces desaparece antes de que dé tiempo.
        # Se graba igual (su recorte y su texto) y se traduce después, con calma (repaso de la cinemática).
        done = [it for it in items if getattr(it, "role", "") == "dialogue" and not it.stuck
                and it.progress is None   # (las reconocidas por su recorte también: son parte de la cinemática)
                and not (it.translation and it.translation == it.key and not it.live)
                and not _covered(it.rect, covered)]
        done = [it for it in done if not self._ticker(it, now) and not _ui_junk(it.key)
                and not is_notification(it.key, it.rect, frame_rect)]
        if not done:
            return
        it = max(done, key=lambda i: i.rect[2] * i.rect[3])   # la frase principal (la más grande)
        line = getattr(it, "dialog_id", "") or it.key
        started = float(getattr(it, "started", 0.0) or now)
        p = self._pending
        if p is not None and (p["line"] == line or it.key == p["item"].key
                              or ((grows_into(p["item"].key, it.key) or grows_into(it.key, p["item"].key))
                                  and same_place(p["item"].rect, it.rect))):
            if len(it.key) > len(p["item"].key):   # la misma frase, más escrita: vale la última versión
                self._last_line_t = now
                p.update(item=it, small=small, frame=frame_rect,
                         dur=now - p["started"] if 0 < now - p["started"] < MAX_DUR else 0.0)
            elif it.key == p["item"].key and not p.get("clean_full"):
                p.update(small=small, frame=frame_rect, clean_full=True)   # ya entera y quieta: el mejor recorte
            return
        self._last_line_t = now   # (una frase que sigue ahí, esperando un botón, no es texto nuevo)
        auto = p is not None and not input_watch.pressed_since(p["started"])   # ¿ha salido sola esta?
        if p is not None:
            p["shown"] = max(0.0, started - p["started"])   # lo que estuvo en pantalla, hasta que salió esta
            if p["auto"] or auto:
                if not self._run:
                    self._run_lead = self._lead_for(p["started"])   # cómo era la pantalla justo antes
                    self._run_t0 = p["started"]
                    self._run_gap = started - p["started"]
                self._commit(p)
            if not auto and self._run:
                self._close_run()
        self._pending = {"line": line, "item": it, "small": small, "frame": frame_rect, "started": started,
                         "dur": 0.0, "auto": auto}

    def _ticker(self, it, now: float) -> bool:
        """¿Texto que se desplaza (una cinta que pasa, "AIBA's Trivia …")? Cada lectura es otro trozo de lo mismo:
        no son frases de una cinemática. Si dos lecturas seguidas en el mismo sitio se solapan desplazadas (el
        final de una es el principio de la otra), ese sitio se ignora un rato."""
        recent = getattr(self, "_tick_recent", [])
        blocked = getattr(self, "_tick_blocked", [])
        recent = [(r, k, t) for r, k, t in recent if now - t < 3.0]
        blocked = [(r, t) for r, t in blocked if t > now]
        self._tick_blocked = blocked
        rect, key = tuple(it.rect), _norm(it.key)
        if any(_band(r, rect) for r, _ in blocked):
            self._tick_recent = recent
            return True
        hit = any(_band(r, rect) and k != key and _scrolls(k, key) for r, k, _ in recent)
        recent.append((rect, key, now))
        self._tick_recent = recent[-20:]
        if hit:
            self._tick_blocked = blocked + [(rect, now + 30.0)]
        return hit

    def auto_running(self) -> bool:
        """¿Las frases están pasando solas ahora mismo (una cinemática en marcha)?"""
        return self._pending is not None and bool(self._pending.get("auto"))

    def busy(self, now: float) -> bool:
        """¿Hay una cinemática pasando ahora (se está grabando o reconociendo)?"""
        return (bool(self._run) or self.auto_running()
                or (self.armed(now) and now - self._last_line_t < REVIEW_AFTER))   # (no una frase que se queda puesta)

    def tick(self, now: float) -> None:
        """Cada paso: si la cinemática ya terminó (nada nuevo en un rato), se da por cerrada y se programa su
        repaso, aunque el jugador no haya pulsado nada después."""
        if (self._run or self.auto_running()) and now - self._last_line_t > RUN_IDLE:
            p = self._pending
            if p is not None and p["auto"]:
                self._commit(p)
                p["auto"] = False
            self._close_run()

    def _commit(self, p: dict) -> None:
        sid = shot_id(p["item"].key)
        if len(p["item"].key) < MIN_CHARS:
            return   # demasiado corta: se confundiría con el principio de otras
        self._store(p["item"], p["small"], p["frame"], p["dur"], p.get("shown", 0.0))
        sid = self._absorb(sid)   # si era la misma frase a medio escribir que otra ya guardada, vale la completa
        if not self._run or self._run[-1] != sid:
            self._run.append(sid)

    def _continue_run(self) -> bool:
        """Una escena sin texto en medio de la cinemática la daba por terminada y el resto se guardaba como otra: la
        segunda vez no se sabía qué frase tocaba. Si esta empieza por la última frase de la que se acaba de cerrar, es
        la misma y se guarda seguida."""
        before = self._closed
        if (len(self._run) < 2 or not before or before[-1] != self._run[0] or before not in self.runs
                or self._run_gap > PAUSE_MAX
                or set(self._run[1:]) & set(before)):   # (sus frases otra vez: se está repitiendo, no sigue)
            return False
        joined = before + self._run[1:]
        i = self.runs.index(before)
        if joined in self.runs:
            self.runs.pop(i)
        else:
            self.runs[i] = joined
        self._active = None
        lead = self.leads.pop("|".join(before), None)
        if lead:
            self.leads.setdefault("|".join(joined), lead)
        self._dirty = True
        log.info("Cinemática recordada: %d frases (seguía la anterior)", len(joined))
        for job in self.jobs:
            if job["run"] == before and not job.get("frames"):   # aún sin repasar: se repasa todo de una vez
                job["run"], job["t1"] = list(joined), time.monotonic() + 0.5
                break
        else:
            self.jobs.append({"run": list(self._run), "t0": self._run_t0 - BACKLOG_BEFORE,
                              "t1": time.monotonic() + 0.5})
        self._closed = joined
        self._drop_pieces(joined)
        return True

    def _drop_pieces(self, run: list[str]) -> None:
        """Quita las cinemáticas guardadas que solo son un trozo de esta (de cuando se cortaba): si quedaran, no se
        sabría cuál va y qué frase toca después."""
        for r in [r for r in self.runs if r != run and len(r) < len(run)]:
            i = 0
            for sid in r:
                if sid not in run[i:]:
                    break
                i = run.index(sid, i) + 1
            else:
                self.runs.remove(r)
                lead = self.leads.pop("|".join(r), None)
                if lead and r[0] == run[0]:   # cómo era la pantalla justo antes: vale para la entera
                    self.leads.setdefault("|".join(run), lead)
                self._active = None

    def _known_part(self, run: list[str]) -> list[str]:
        """El tramo de una cinemática guardada en el que salen estas frases, en este orden (aunque falte alguna)."""
        for r in sorted(self.runs, key=len, reverse=True) if len(run) >= 2 else ():
            at, i = [], 0
            for sid in run:
                if sid not in r[i:]:
                    break
                i = r.index(sid, i) + 1
                at.append(i - 1)
            else:
                return r[at[0]:at[-1] + 1]
        return []

    def _close_run(self) -> None:
        known = self._known_part(self._run) or self._known_part(self._run[1:])   # (o la anterior y, otra vez, esta)
        if self._continue_run():
            pass
        elif known:
            # ya guardada (hoy quizá se han leído menos frases en directo). Si nunca se repasó, ahora es el momento
            if not all(self.shots[s].checked for s in known if s in self.shots):
                self.jobs.append({"run": known, "t0": self._run_t0 - BACKLOG_BEFORE, "t1": time.monotonic() + 0.5})
        elif len(self._run) >= 2 and self._run not in self.runs:
            self.runs.append(list(self._run))
            self._closed = list(self._run)
            if self._run_lead:
                self.leads["|".join(self._run)] = self._run_lead
            self._drop_pieces(self._run)
            self._dirty = True
            log.info("Cinemática recordada: %d frases", len(self._run))
            # Lo que pasó demasiado deprisa para traducirlo en directo se repasa después, con calma, con las
            # imágenes guardadas (desde unos segundos antes de que empezara)
            self.jobs.append({"run": list(self._run), "t0": self._run_t0 - BACKLOG_BEFORE,
                              "t1": time.monotonic() + 0.5})
        self._run = []
        self.save(force=True)   # (si se han borrado recortes de frases a medias, el índice tiene que saberlo ya)

    # ------------------------------------------- repaso de lo que pasó deprisa
    def keep_frame(self, image: np.ndarray, frame_rect: tuple, now: float, covered: list | tuple = ()) -> None:
        with self._backlog_lock:
            self._keep_frame(image, frame_rect, now, covered)

    def _keep_frame(self, image: np.ndarray, frame_rect: tuple, now: float, covered: list | tuple = ()) -> None:
        """Imagen de la pantalla (cuando cambia), para repasarla después si era una cinemática. Se guarda como mucho
        una cada BACKLOG_EVERY s: la ÚLTIMA de cada tramo (la frase más escrita, justo antes de que se ponga su
        traducción). `covered`: dónde se estaba viendo nuestra propia traducción (el repaso no lee ahí)."""
        import cv2

        img = np.ascontiguousarray(image[..., :3])
        tiny = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (max(1, img.shape[1] // 8), max(1, img.shape[0] // 8)),
                          interpolation=cv2.INTER_AREA)
        if self._latest is not None and now - self._slot_t >= BACKLOG_EVERY:
            self._flush_latest()
        elif (self._latest is not None and self._latest_tiny is not None and self._latest_tiny.shape == tiny.shape
              and now - self._jump_t >= JUMP_EVERY):
            # Cambio grande (una frase que se va o se sustituye por otra; no unas letras más): la imagen de justo
            # antes es la frase COMPLETA, la que hay que recordar. Se guarda aunque el tramo no haya terminado.
            jump = int(np.count_nonzero(cv2.absdiff(tiny, self._latest_tiny) > 30))
            if jump > max(40, int(tiny.size * 0.002)):
                self._flush_latest()
                self._jump_t = now
        if self._latest is None:
            self._slot_t = now
        self._latest_tiny = tiny
        self._latest = (now, img.copy(), tuple(frame_rect), tuple(tuple(int(v) for v in c[:4]) for c in covered))
        while self._backlog and (now - self._backlog[0][0] > BACKLOG_SECONDS or self._backlog_size > BACKLOG_BYTES):
            self._backlog_size -= len(self._backlog.popleft()[1])

    def _flush_latest(self) -> None:
        import cv2

        latest, self._latest = self._latest, None
        if latest is None:
            return
        t, img, fr, cov = latest
        ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if ok:
            self._backlog.append((t, jpg, fr, cov))
            self._backlog_size += len(jpg)

    def take_job(self, now: float | None = None) -> dict | None:
        """Siguiente cinemática que repasar, con sus imágenes (o None). Con `now`, espera un poco desde la última frase:
        quizá solo es una pausa y la cinemática sigue."""
        if not self.jobs or (now is not None and now - self._last_line_t < REVIEW_AFTER):
            return None
        with self._backlog_lock:
            self._flush_latest()
            backlog = list(self._backlog)
        while self.jobs:
            job = self.jobs.pop(0)
            if job.get("frames"):
                return job   # ya tenía sus imágenes (se está reintentando)
            frames = [f for f in backlog if job["t0"] <= f[0] <= job["t1"]]
            before = [f for f in backlog if job["t0"] - 4.0 <= f[0] < job["t0"] + BACKLOG_BEFORE]
            if frames:
                job["frames"], job["before"] = frames, before
                return job
        return None

    def apply_offline(self, job: dict, lines: list[dict]) -> int:
        """Resultado del repaso: todas las frases de la cinemática, en orden, con su recorte y su duración.
        Sustituye a la versión grabada en directo (a la que le pueden faltar frases). Devuelve cuántas hay."""
        import cv2

        sids = []
        for ln in lines:
            self._store(ln["item"], ln["small"], ln["frame"], ln["dur"], ln.get("shown", 0.0), exact=True)
            sid = self._absorb(shot_id(ln["item"].key))
            if sid in self.shots and (not sids or sids[-1] != sid):
                sids.append(sid)
        old = _dedupe([self._alias.get(x, x) for x in job["run"]])
        sids = _dedupe([self._alias.get(x, x) for x in sids])
        if len(sids) < 2:
            return 0
        first = (job.get("frames") or [(0.0,)])[0][0]
        if first > job.get("t0", 0.0) + BACKLOG_BEFORE + 1.0:
            # cinemática muy larga: del principio ya no quedaban imágenes. Lo que se leyó en directo se queda
            start = next((old.index(x) for x in sids if x in old), len(old))
            sids = _dedupe(old[:start] + sids)
        part = next(((i, j) for i, r in enumerate(self.runs) for j in range(len(r) - len(old) + 1)
                     if old and r[j:j + len(old)] == old), None)
        if part is not None:   # (puede ser solo una parte de una cinemática más larga: el resto se queda)
            i, j = part
            whole = self.runs[i]
            old, sids = whole, _dedupe(whole[:j] + sids + whole[j + len(old):])
            if sids != whole and sids in self.runs:
                self.runs.pop(i)
            else:
                self.runs[i] = sids
        elif sids not in self.runs:
            self.runs.append(sids)
        lead = self.leads.pop("|".join(old), None)
        first_t = lines[0]["t"]
        thumbs = []
        for want in (3.0, 2.0, 1.0):   # cómo era la pantalla 1-3 s antes de la primera frase
            cands = [f for f in job.get("before", []) if 0.4 < first_t - f[0] < want + 0.6]
            if cands:
                f = min(cands, key=lambda f: abs((first_t - f[0]) - want))
                img = cv2.imdecode(f[1], cv2.IMREAD_GRAYSCALE)
                small = cv2.resize(img, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)
                thumbs.append(cv2.resize(small, THUMB, interpolation=cv2.INTER_AREA).astype(int).ravel().tolist())
        if thumbs or lead:
            self.leads["|".join(sids)] = thumbs or lead
        self._drop_pieces(sids)
        self.consolidate()
        self._dirty = True
        self.save(force=True)
        log.info("Cinemática repasada: %d frases (en directo se habían recordado %d)", len(sids), len(old))
        return len(sids)

    def _store(self, it, small: np.ndarray, frame_rect: tuple, dur: float = 0.0, shown: float = 0.0,
               exact: bool = False) -> None:
        import cv2

        sid = shot_id(it.key)
        if sid not in self.shots and self._alias.get(sid) in self.shots:
            sid = self._alias[sid]   # ya se sabe que es una frase a medio escribir de otra: cuenta para la completa
        old = self.shots.get(sid)
        shown = shown if 0 < shown < MAX_SHOWN else 0.0
        if old is not None:
            old.seen += 1
            old.last = time.time()
            old.checked |= exact
            if shown and (exact or not old.shown):   # el repaso lo mide mejor que lo visto en directo
                old.shown = shown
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
                               style, 1, time.time(), shown, exact)
        self._tpl[sid] = tpl
        if self.root is not None:
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(self.root / f"{sid}.png"), tpl)
            except Exception:
                log.debug("No se pudo guardar el recorte de la cinemática", exc_info=True)
        self._dirty = True
        self._trim()

    # ------------------------------------------- frases a medio escribir
    def consolidate(self) -> int:
        """Repasa todo lo guardado: cada frase a medio escribir ("Ayer fui", "Why go this fa") se borra (su recorte
        también) y en las cinemáticas se sustituye por la frase completa ("Ayer fui a mi casa"). Así, al repetirse,
        en cuanto empieza a salir se reconoce la completa y su traducción sale entera de golpe, sin pasar por la
        traducción de un trozo. Devuelve cuántas se han borrado."""
        from .notifications import is_notification

        before = len(self.shots)
        # lo que no es una frase de cinemática: la barra de controles y las cintas de texto que pasan
        junk = {sid for sid, sh in self.shots.items()
                if _ui_junk(sh.key) or is_notification(sh.key, sh.rect, sh.frame)}   # (ni los avisos de Steam)
        items = list(self.shots.items())
        for i, (sa, a) in enumerate(items):
            for sb, b in items[i + 1:]:
                if tuple(a.frame[2:]) == tuple(b.frame[2:]) and _band(a.rect, b.rect):
                    na, nb = _norm(a.key), _norm(b.key)
                    if _scrolls(na, nb) or _scrolls(nb, na):
                        junk |= {sa, sb}
        for sid in junk:
            self._drop(sid)
        for sid in sorted(self.shots, key=lambda k: len(self.shots[k].key), reverse=True):
            if sid in self.shots:
                self._absorb(sid)
        removed = before - len(self.shots)
        if removed:
            log.info("Cinemáticas: %d frases a medio escribir sustituidas por la frase completa", removed)
        return removed

    def _absorb(self, sid: str) -> str:
        """Junta esta frase con sus versiones a medio escribir (o con la completa, si la a medio escribir es esta).
        Devuelve el id de la que queda."""
        s = self.shots.get(sid)
        if s is None:
            return self._alias.get(sid, sid)
        for oid, o in list(self.shots.items()):
            if oid == sid or oid not in self.shots or tuple(o.frame[2:]) != tuple(s.frame[2:]):
                continue
            ns, no = _norm(s.key), _norm(o.key)
            if len(ns) >= MIN_CHARS and len(ns) < len(no) and (ns in no or _pieces_of(ns, no)) and _overlap(s.rect, o.rect) > 0.8:
                # un trozo de la frase entera, dentro de su recuadro (la 2.ª línea sola: "Kaname Date of ABIS.."):
                # manda la entera
                self._merge(sid, oid)
                return self._absorb(oid)
            if not same_place(o.rect, s.rect):
                continue
            if ns != no and abs(len(ns) - len(no)) <= 3 and len(ns) >= MIN_CHARS \
                    and SequenceMatcher(None, ns, no).ratio() >= 0.9:
                # la misma frase con una letra mal leída ("Kagami!!!" / "Kagamil!!"): se queda la leída con calma en
                # el repaso y, si no, la más vista
                if (s.checked, s.seen, s.shown) < (o.checked, o.seen, o.shown):
                    self._merge(sid, oid)
                    return self._absorb(oid)
                self._merge(oid, sid)
                continue
            if ns == no:
                # la misma frase leída dos veces con distintas marcas de color ("…familiar {with} it?"): el ruido
                # del fondo a veces parece una palabra resaltada. Se queda la que tiene menos marcas.
                if s.key.count("{") > o.key.count("{"):
                    self._merge(sid, oid)
                    return self._absorb(oid)
                self._merge(oid, sid)
                continue
            if grows_into(s.key, o.key):      # esta es la versión a medio escribir: manda la otra
                self._merge(sid, oid)
                return self._absorb(oid)
            if grows_into(o.key, s.key):      # la otra estaba a medio escribir
                self._merge(oid, sid)
        return sid

    def _drop(self, sid: str) -> None:
        """Borra una frase guardada (y su recorte) y la quita de las cinemáticas."""
        if self.shots.pop(sid, None) is None:
            return
        self._tpl.pop(sid, None)
        self._masks.pop(sid, None)
        self._hold.pop(sid, None)
        if self.root is not None:
            try:
                (self.root / f"{sid}.png").unlink()
            except OSError:
                pass
        runs = []
        for r in self.runs:
            nr = [x for x in r if x != sid]
            if len(nr) >= 2 and nr not in runs:
                runs.append(nr)
        if runs != self.runs:
            self._active = None
            self.leads = {k: v for k, v in self.leads.items() if k.split("|") in runs}
        self.runs = runs
        self._run = [x for x in self._run if x != sid]
        self._dirty = True

    def _merge(self, gone: str, keep: str) -> None:
        g, k = self.shots.pop(gone), self.shots[keep]
        k.seen += g.seen
        k.last = max(k.last, g.last)
        k.shown = max(k.shown, g.shown)
        k.dur = max(k.dur, g.dur)
        k.checked |= g.checked
        self._tpl.pop(gone, None)
        self._masks.pop(gone, None)
        self._hold.pop(gone, None)
        self._alias = {a: (keep if b == gone else b) for a, b in self._alias.items()}
        self._alias[gone] = keep
        if self.root is not None:
            try:
                (self.root / f"{gone}.png").unlink()
            except OSError:
                pass

        def fix(run: list[str]) -> list[str]:
            out: list[str] = []
            for x in run:
                x = keep if x == gone else x
                if not out or out[-1] != x:
                    out.append(x)
            return out

        old_leads = {tuple(r): self.leads.get("|".join(r)) for r in self.runs}
        runs: list[list[str]] = []
        leads: dict[str, list] = {}
        for r in self.runs:
            nr = fix(r)
            if len(nr) >= 2 and nr not in runs:
                runs.append(nr)
                lead = old_leads.get(tuple(r))
                if lead:
                    leads["|".join(nr)] = lead
        if runs != self.runs:
            self._active = None
        self.runs, self.leads = runs, leads
        self._run, self._closed = fix(self._run), fix(self._closed)
        for job in self.jobs:
            job["run"] = fix(job["run"])
        self._dirty = True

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
        try:
            if self._active is not None and self.runs[self._active[0]][self._active[1]] == sid:
                self._active_until = now   # (por dónde iba no se olvida: la siguiente puede ser la que toca)
        except IndexError:
            self._active = None

    def follow(self, keys: list[str], now: float) -> None:
        """El OCR ha leído una frase de una cinemática recordada: se sigue desde ahí."""
        if self.armed(now):
            return
        for k in keys:
            sid = shot_id(k)
            if sid not in self.shots or self._reject.get(sid, 0.0) > now:
                continue
            for r in range(len(self.runs) - 1, -1, -1):
                if sid in self.runs[r][:-1]:
                    self._active, self._active_until = (r, self.runs[r].index(sid)), now + ARMED_PAUSE
                    return

    def watch(self, small: np.ndarray, frame_rect: tuple, now: float, covered: list | tuple = ()) -> list[Hit]:
        """¿Está empezando a salir (o ya está) alguna frase de una cinemática recordada?

        En cuanto se reconoce, su traducción se pone ENTERA (no se va escribiendo): así da tiempo a leerla
        mientras la del juego aún se escribe. Si la cinemática ya está en marcha (se reconoció la frase anterior
        o los segundos de antes de que empezara), la siguiente frase se reconoce con sus primeras letras.

        `covered`: zonas donde la captura ve nuestra propia traducción. Ahí no se puede ver el inglés de debajo:
        una frase ya reconocida se mantiene lo que duró en pantalla la otra vez (sin volver al inglés)."""
        import cv2

        if not self.runs:
            return []
        hits: list[Hit] = []
        H, W = small.shape[:2]
        seen_ids = set()
        exp_list = self._expected(now)
        expected = set(exp_list)
        gone: set[str] = set()   # frases de esta cinemática que ya pasaron: no vuelven a "empezar a salir"
        if self._active is not None and now - self._active_until < 30.0 and self._active[0] < len(self.runs):
            r0, i0 = self._active
            gone = set(self.runs[r0][:i0]) - {self.runs[r][j] for r, j in exp_list} - {self.runs[r0][i0]}
        found: list[tuple] = []   # (letras reconocidas en px, preferencia, r, i, Hit)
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
            res = cv2.matchTemplate(small[y0:y1, x0:x1], tpl, cv2.TM_CCOEFF_NORMED)
            _, full, _, loc = cv2.minMaxLoc(res)
            typing = False
            evidence = tw
            if full < MATCH:
                # todavía no está entera: ¿están saliendo sus primeras letras? Se mira el trozo más largo que ya
                # coincide: con 2-3 letras "The night…" y "Then the…" son iguales; con más, no
                if sid in gone or now - self._complete.get(sid, -1e9) < 30.0:
                    self._started.pop(sid, None)
                    continue   # ya salió entera: esto es otra frase que empieza igual
                soon = (r, i) in expected
                min_pw = max(MIN_PREFIX_ARMED if soon else MIN_PREFIX_PX, int(tw * (0.0 if soon else PREFIX)))
                if min_pw >= tw:
                    continue
                # varias líneas: mientras se escribe la primera, la segunda aún no está. Se compara solo la primera
                rows = max(1, int(shot.style.get("lines", 1) or 1))
                first_h = th if rows == 1 else max(8, int(th / rows))
                fy1 = min(H, ry + first_h + MARGIN)
                widths = sorted({min_pw, *((tw,) if rows > 1 else ()), *(int(tw * f) for f in (0.85, 0.7, 0.55, 0.4, 0.3, 0.2, 0.12)
                                           if int(tw * f) > min_pw)}, reverse=True)
                need = MATCH_ARMED if soon else MATCH_PREFIX
                evidence = 0
                for pw in widths:
                    pre = tpl[:first_h, :pw]
                    if float(pre.std()) < 8:
                        continue
                    pwin = small[y0:fy1, x0:min(W, rx + pw + MARGIN)]
                    if pwin.shape[1] < pw or pwin.shape[0] < first_h:
                        continue
                    _, score, _, ploc = cv2.minMaxLoc(cv2.matchTemplate(pwin, pre, cv2.TM_CCOEFF_NORMED))
                    if score >= need:
                        if not self._other_letters(small, tpl[:first_h], x0 + ploc[0], y0 + ploc[1], pw):
                            evidence, loc = pw, ploc
                        break
                if not evidence:
                    self._started.pop(sid, None)
                    continue
                typing = True
            # preferencia (menor = mejor): la que toca en la cinemática
            rank = exp_list.index((r, i)) if (r, i) in expected else 50 + i
            mx = int(round((x0 + loc[0]) / SCALE)) + frame_rect[0]
            my = int(round((y0 + loc[1]) / SCALE)) + frame_rect[1]
            found.append((evidence, rank, r, i, Hit(shot.key, (mx, my, w, h), None, shot.style, typing, sid)))
        # en un mismo sitio, una sola frase: la que coincide en más letras (y, si empatan, la que toca)
        found.sort(key=lambda f: (-f[0], f[1]))
        for evidence, rank, r, i, hit in found:
            if any(_overlap(hit.rect, o.rect) > 0.3 for o in hits):
                continue
            shot = self.shots[hit.sid]
            self._started.setdefault(hit.sid, now)
            if not hit.typing:
                self._complete[hit.sid] = now
            if self._active is None or (r, i) >= self._active or self._active[0] != r:
                self._active = (r, i)
            last = self._active[1] >= len(self.runs[self._active[0]]) - 1
            self._active_until = now + (ARMED_FOR if last else ARMED_PAUSE)
            shot.last = time.time()
            hits.append(hit)
        # Una frase reconocida no se suelta por un fotograma en el que no se reconozca (un destello, una letra
        # que se anima…): sigue puesta mientras siga habiendo texto en su sitio y no salga otra frase encima.
        # Si se soltara y se volviera a coger, la traducción parpadearía.
        got = {h.sid for h in hits}
        for sid, (h, t, first) in list(self._hold.items()):
            if sid in got:
                continue
            shot = self.shots.get(sid)
            if _covered(h.rect, covered):
                # tapada por nuestra traducción: lo que se ve es el español, no se puede comprobar. Sigue lo que
                # duró en pantalla la otra vez (y al menos STICKY s desde que se dejó de ver el inglés)
                shown = shot.shown if shot is not None and shot.shown else 0.0
                keep = now - t <= STICKY or (shown and now - first < shown)
                if not keep or self._reject.get(sid, 0.0) > now or any(_overlap(h.rect, o.rect) > 0.3 for o in hits):
                    del self._hold[sid]
                    continue
                hits.append(h)
                continue
            if (now - t > STICKY or self._reject.get(sid, 0.0) > now
                    or any(_overlap(h.rect, o.rect) > 0.3 for o in hits)
                    or not self._has_ink(small, frame_rect, h.rect, sid)):
                del self._hold[sid]
                continue
            hits.append(h)
        for h in hits:
            since = self._since.get(h.sid)
            if since is None or now - since[1] > 2.0:
                since = (now, now)   # (si se reconoce otra vez enseguida, sigue contando desde la primera)
            self._since[h.sid] = (since[0], now)
            if h.sid in got:
                self._hold[h.sid] = (h, now, since[0])
        if len(self._since) > 200:
            self._since = {k: v for k, v in self._since.items() if now - v[1] < 10}
        return hits

    def _other_letters(self, small: np.ndarray, pre: np.ndarray, x: int, y: int, pw: int) -> bool:
        """Coincide el principio de la frase, pero lo que sigue ya está escrito y es otra cosa ("March 14, 2:05" no es
        "March 14, 1:16", ni "(I hope" es "(It's hard"). `pre`: primera línea del recorte; (x, y): dónde encaja."""
        import cv2

        step = max(12, int(pre.shape[0] * 0.8))   # un par de letras
        nxt = pre[:, pw:pw + step]
        win = small[y:y + pre.shape[0], x + pw:x + pw + nxt.shape[1]]
        if nxt.shape[1] < 8 or win.shape != nxt.shape or float(nxt.std()) < 8:
            return False
        # solo hasta la última letra que ya ha salido: lo que falta por escribir no cuenta como diferencia
        g = win.astype(np.int16)
        cols = np.flatnonzero((np.abs(g - int(np.median(g))) > 60).any(axis=0))
        if not len(cols) or cols[-1] < 7 or float(win.std()) < 0.4 * float(nxt.std()):
            return False   # ahí aún no hay letras
        a, b = win[:, :cols[-1] + 1], nxt[:, :cols[-1] + 1]
        return float(b.std()) < 8 or float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0]) < 0.4

    def _has_ink(self, small: np.ndarray, frame_rect: tuple, rect: tuple, sid: str) -> bool:
        """¿Sigue habiendo letras donde estaba la frase? (si se ha ido, la zona queda lisa)"""
        tpl = self.template(sid)
        x, y, w, h = rect
        rx, ry = int((x - frame_rect[0]) * SCALE), int((y - frame_rect[1]) * SCALE)
        win = small[max(0, ry):ry + max(1, int(h * SCALE)), max(0, rx):rx + max(1, int(w * SCALE))]
        if win.size == 0 or tpl is None:
            return False
        return float(win.std()) >= 0.35 * float(tpl.std())

    def letters_mask(self, sid: str, size: tuple[int, int]) -> np.ndarray | None:
        """Dónde van las letras de la frase entera (a tamaño real, `size` = (ancho, alto)), para borrarlas ya
        aunque aún no hayan salido todas."""
        import cv2

        tpl = self.template(sid)
        if tpl is None:
            return None
        cached = self._masks.get(sid)
        if cached is not None and cached.shape[1::-1] == tuple(size):
            return cached
        k = max(3, (tpl.shape[0] // 2) | 1)
        local = cv2.medianBlur(tpl, k).astype(np.int16)
        dev = np.abs(tpl.astype(np.int16) - local)
        m = ((dev > max(18, float(np.percentile(dev, 97)) * 0.35)).astype(np.uint8)) * 255
        m = cv2.resize(m, size, interpolation=cv2.INTER_NEAREST)
        grow = max(2, size[1] // 14)
        m = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1)))
        self._masks[sid] = m
        return m

    # ----------------------------------------------- los segundos de antes
    def note_frame(self, small: np.ndarray, now: float) -> None:
        """Cada paso: una miniatura de la pantalla. Sirve para (1) guardar cómo es la pantalla unos segundos antes
        de que empiece una cinemática y (2) reconocer, la próxima vez, que va a empezar."""
        import cv2

        thumb = cv2.resize(small, THUMB, interpolation=cv2.INTER_AREA).astype(np.int16)
        self._thumbs.append((now, thumb))
        while self._thumbs and now - self._thumbs[0][0] > LEAD_KEEP:
            self._thumbs.popleft()
        if self._active is not None and now < self._active_until:
            return
        for r, run in enumerate(self.runs):
            lead = self.leads.get("|".join(run))
            if not lead:
                continue
            for t in lead:
                if float(np.abs(thumb - np.asarray(t, np.int16).reshape(THUMB[1], THUMB[0])).mean()) < LEAD_DIFF:
                    self._active, self._active_until = (r, 0), now + ARMED_FOR
                    log.info("Va a empezar una cinemática ya vista (%d frases)", len(run))
                    for sid in run:          # se cargan ya sus recortes
                        self.template(sid)
                    return

    def armed(self, now: float) -> bool:
        """¿Hay una cinemática recordada en marcha (o a punto de empezar)?"""
        return self._active is not None and now < self._active_until

    def _expected(self, now: float) -> list[tuple[int, int]]:
        """Frases que pueden salir ya en la cinemática en marcha (la actual y las dos siguientes)."""
        if not self.armed(now):
            return []
        r, i = self._active
        if r >= len(self.runs):
            return []
        return [(r, j) for j in range(i, min(len(self.runs[r]), i + 3))]

    def _lead_for(self, started: float) -> list:
        """Miniaturas de 1 a 4 s antes de que empezara la primera frase."""
        out = []
        for want in (3.0, 2.0, 1.0):
            best = min(self._thumbs, key=lambda th: abs((started - th[0]) - want), default=None)
            if best is not None and abs((started - best[0]) - want) < 0.6:
                out.append(best[1].ravel().astype(int).tolist())
        return out


def _covered(rect, covered) -> bool:
    """¿Está esta zona (en parte) debajo de algo que dibujamos nosotros?"""
    return any(_overlap(rect, c) > 0.2 for c in covered or ())


def _dedupe(run: list[str]) -> list[str]:
    out: list[str] = []
    for x in run:
        if not out or out[-1] != x:
            out.append(x)
    return out


def _overlap(a, b) -> float:
    ax, ay, aw, ah = a[:4]
    bx, by, bw, bh = b[:4]
    iw = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    ih = max(0, min(ay + ah, by + bh) - max(ay, by))
    small = min(aw * ah, bw * bh)
    return iw * ih / small if small > 0 else 0.0
