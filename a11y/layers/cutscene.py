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
import time
from collections import deque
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
MIN_PREFIX_ARMED = 20  # con la cinemática en marcha, basta con las primeras 2-3 letras de la frase que toca
MATCH_ARMED = 0.88
STICKY = 0.8        # s que se mantiene una frase reconocida aunque un fotograma no se reconozca
ARMED_FOR = 8.0      # s que se sigue esperando la siguiente frase de la cinemática
THUMB = (32, 18)     # miniatura de la pantalla para reconocer los segundos de antes de una cinemática
LEAD_KEEP = 6.0      # s de miniaturas que se guardan
LEAD_DIFF = 7.0      # diferencia media máxima (0-255) para dar por buena una miniatura
BACKLOG_SECONDS = 90.0  # se guardan (comprimidas, en memoria) las imágenes del último minuto y medio...
BACKLOG_EVERY = 0.4     # ... como mucho una cada 0,4 s, y solo cuando la pantalla cambia
BACKLOG_BEFORE = 10.0   # al recordar una cinemática se repasa también lo que hubo hasta 10 s antes
MARGIN = 12          # px (del recorte) alrededor de donde salía, por si se mueve un poco
MAX_SHOTS = 1500     # por juego
MAX_DUR = 15.0       # s: más que esto no es lo que tarda en escribirse una frase
ENTRIES = 40         # cinemáticas cuyo principio se vigila siempre
RUN_IDLE = 8.0       # s sin frases nuevas: la cinemática ha terminado
MIN_CHARS = 12       # frases más cortas no se recuerdan (se confundirían con el principio de otras)
MAX_SHOWN = 20.0     # s: lo más que se mantiene una frase solo por lo que duró en pantalla la otra vez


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
        # reproducción
        self._active: tuple[int, int] | None = None   # (cinemática, frase) reconocida por última vez
        self._started: dict[str, float] = {}           # id -> cuándo se reconoció su principio
        self._reject: dict[str, float] = {}            # id -> hasta cuándo no se reconoce (el OCR dijo otra cosa)
        self._active_until = 0.0
        self._masks: dict[str, np.ndarray] = {}
        self._hold: dict[str, tuple] = {}              # frases reconocidas hace un momento (no se sueltan por un fotograma)
        self._since: dict[str, tuple] = {}             # id -> (desde cuándo está puesta, última vez) en esta pasada
        self._thumbs: deque = deque()                  # (cuándo, miniatura) de los últimos segundos
        self.leads: dict[str, list] = {}               # cinemática -> miniaturas de los segundos de antes
        self._run_lead: list = []
        self._run_t0 = 0.0
        self._last_line_t = 0.0
        self._backlog: deque = deque()                 # (cuándo, JPEG, rect, zonas tapadas) del último minuto y medio
        self._latest: tuple | None = None              # la última imagen del tramo de BACKLOG_EVERY en curso
        self._slot_t = 0.0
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
                                       float(d.get("shown", 0.0)))
            self.runs = [list(r) for r in data.get("runs", []) if r]
            self.leads = {k: v for k, v in data.get("leads", {}).items() if isinstance(v, list)}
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
                                    "style": s.style, "seen": s.seen, "last": round(s.last),
                                    "shown": round(s.shown, 2)}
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
        # No hace falta que esté traducida: en las cinemáticas la frase a veces desaparece antes de que dé tiempo.
        # Se graba igual (su recorte y su texto) y se traduce después, con calma (repaso de la cinemática).
        done = [it for it in items if getattr(it, "role", "") == "dialogue" and not it.stuck
                and it.progress is None and not getattr(it, "instant", False)
                and not (it.translation and it.translation == it.key and not it.live)
                and not _covered(it.rect, covered)]
        if not done:
            return
        self._last_line_t = now
        it = max(done, key=lambda i: i.rect[2] * i.rect[3])   # la frase principal (la más grande)
        line = getattr(it, "dialog_id", "") or it.key
        started = float(getattr(it, "started", 0.0) or now)
        p = self._pending
        if p is not None and (p["line"] == line or it.key.startswith(p["item"].key)
                              or p["item"].key.startswith(it.key)):
            if len(it.key) > len(p["item"].key):   # la misma frase, más escrita: vale la última versión
                p.update(item=it, small=small, frame=frame_rect,
                         dur=now - p["started"] if 0 < now - p["started"] < MAX_DUR else 0.0)
            elif it.key == p["item"].key and not p.get("clean_full"):
                p.update(small=small, frame=frame_rect, clean_full=True)   # ya entera y quieta: el mejor recorte
            return
        auto = p is not None and not input_watch.pressed_since(p["started"])   # ¿ha salido sola esta?
        if p is not None:
            p["shown"] = max(0.0, started - p["started"])   # lo que estuvo en pantalla, hasta que salió esta
            if p["auto"] or auto:
                if not self._run:
                    self._run_lead = self._lead_for(p["started"])   # cómo era la pantalla justo antes
                    self._run_t0 = p["started"]
                self._commit(p)
            if not auto and self._run:
                self._close_run()
        self._pending = {"line": line, "item": it, "small": small, "frame": frame_rect, "started": started,
                         "dur": 0.0, "auto": auto}

    def auto_running(self) -> bool:
        """¿Las frases están pasando solas ahora mismo (una cinemática en marcha)?"""
        return self._pending is not None and bool(self._pending.get("auto"))

    def tick(self, now: float) -> None:
        """Cada paso: si la cinemática ya terminó (nada nuevo en un rato), se da por cerrada y se programa su
        repaso, aunque el jugador no haya pulsado nada después."""
        if self._run and now - self._last_line_t > RUN_IDLE:
            p = self._pending
            if p is not None and p["auto"]:
                self._commit(p)
                p["auto"] = False
            self._close_run()

    def _commit(self, p: dict) -> None:
        sid = shot_id(p["item"].key)
        if len(p["item"].key) < MIN_CHARS:
            return   # demasiado corta: se confundiría con el principio de otras
        if not self._run or self._run[-1] != sid:
            self._run.append(sid)
        self._store(p["item"], p["small"], p["frame"], p["dur"], p.get("shown", 0.0))

    def _close_run(self) -> None:
        if len(self._run) >= 2 and self._run not in self.runs:
            self.runs.append(list(self._run))
            if self._run_lead:
                self.leads["|".join(self._run)] = self._run_lead
            self._dirty = True
            log.info("Cinemática recordada: %d frases", len(self._run))
            # Lo que pasó demasiado deprisa para traducirlo en directo se repasa después, con calma, con las
            # imágenes guardadas (desde unos segundos antes de que empezara)
            self.jobs.append({"run": list(self._run), "t0": self._run_t0 - BACKLOG_BEFORE,
                              "t1": time.monotonic() + 0.5})
        self._run = []
        self.save()

    # ------------------------------------------- repaso de lo que pasó deprisa
    def keep_frame(self, image: np.ndarray, frame_rect: tuple, now: float, covered: list | tuple = ()) -> None:
        """Imagen de la pantalla (cuando cambia), para repasarla después si era una cinemática. Se guarda como mucho
        una cada BACKLOG_EVERY s: la ÚLTIMA de cada tramo (la frase más escrita, justo antes de que se ponga su
        traducción). `covered`: dónde se estaba viendo nuestra propia traducción (el repaso no lee ahí)."""
        if self._latest is not None and now - self._slot_t >= BACKLOG_EVERY:
            self._flush_latest()
        if self._latest is None:
            self._slot_t = now
        self._latest = (now, np.ascontiguousarray(image[..., :3]).copy(), tuple(frame_rect),
                        tuple(tuple(int(v) for v in c[:4]) for c in covered))
        while self._backlog and now - self._backlog[0][0] > BACKLOG_SECONDS:
            self._backlog.popleft()

    def _flush_latest(self) -> None:
        import cv2

        latest, self._latest = self._latest, None
        if latest is None:
            return
        t, img, fr, cov = latest
        ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if ok:
            self._backlog.append((t, jpg, fr, cov))

    def take_job(self) -> dict | None:
        """Siguiente cinemática que repasar, con sus imágenes (o None)."""
        self._flush_latest()
        while self.jobs:
            job = self.jobs.pop(0)
            if job.get("frames"):
                return job   # ya tenía sus imágenes (se está reintentando)
            frames = [f for f in self._backlog if job["t0"] <= f[0] <= job["t1"]]
            before = [f for f in self._backlog if job["t0"] - 4.0 <= f[0] < job["t0"] + BACKLOG_BEFORE]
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
            sid = shot_id(ln["item"].key)
            if sid in self.shots and (not sids or sids[-1] != sid):
                sids.append(sid)
        if len(sids) < 2:
            return 0
        old = job["run"]
        if old in self.runs:
            i = self.runs.index(old)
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
        self._dirty = True
        self.save(force=True)
        log.info("Cinemática repasada: %d frases (en directo se habían recordado %d)", len(sids), len(old))
        return len(sids)

    def _store(self, it, small: np.ndarray, frame_rect: tuple, dur: float = 0.0, shown: float = 0.0,
               exact: bool = False) -> None:
        import cv2

        sid = shot_id(it.key)
        old = self.shots.get(sid)
        shown = shown if 0 < shown < MAX_SHOWN else 0.0
        if old is not None:
            old.seen += 1
            old.last = time.time()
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
                               style, 1, time.time(), shown)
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
        try:
            if self._active is not None and self.runs[self._active[0]][self._active[1]] == sid:
                self._active = None
        except IndexError:
            self._active = None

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
        expected = set(self._expected(now))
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
            if full < MATCH:
                # todavía no está entera: ¿están saliendo sus primeras letras?
                soon = (r, i) in expected
                pw = max(MIN_PREFIX_ARMED if soon else MIN_PREFIX_PX, int(tw * (0.0 if soon else PREFIX)))
                if pw >= tw:
                    continue
                pre = tpl[:, :pw]
                if float(pre.std()) < 8:
                    continue
                pwin = small[y0:y1, x0:min(W, rx + pw + MARGIN)]
                if pwin.shape[1] < pw:
                    continue
                pres = cv2.matchTemplate(pwin, pre, cv2.TM_CCOEFF_NORMED)
                _, score, _, loc = cv2.minMaxLoc(pres)
                if score < (MATCH_ARMED if soon else MATCH_PREFIX):
                    self._started.pop(sid, None)
                    continue
                typing = True
            self._started.setdefault(sid, now)
            self._active, self._active_until = (r, i), now + ARMED_FOR
            shot.last = time.time()
            # donde está de verdad ahora (puede haberse movido unos píxeles)
            mx = int(round((x0 + loc[0]) / SCALE)) + frame_rect[0]
            my = int(round((y0 + loc[1]) / SCALE)) + frame_rect[1]
            hits.append(Hit(shot.key, (mx, my, w, h), None, shot.style, typing, sid))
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


def _overlap(a, b) -> float:
    ax, ay, aw, ah = a[:4]
    bx, by, bw, bh = b[:4]
    iw = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    ih = max(0, min(ay + ah, by + bh) - max(ay, by))
    small = min(aw * ah, bw * bh)
    return iw * ih / small if small > 0 else 0.0
