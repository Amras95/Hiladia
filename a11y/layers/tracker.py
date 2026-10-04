"""Seguimiento del texto que se mueve por la pantalla, mucho más rápido que el OCR.

El OCR tarda ~0,5 s; un texto que se desplaza (bocadillos que siguen a un personaje, créditos,
indicadores flotantes) dejaría la traducción atrás. El rastreador guarda una "foto" de cada texto
cuando se lee y, ~25 veces por segundo, la busca en una zona alrededor de su última posición
(cv2.matchTemplate). Si la encuentra desplazada, avisa para mover el parche sin esperar al OCR.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)

Rect = tuple[int, int, int, int]


@dataclass
class _Target:
    key: str
    rect: Rect                       # posición actual en píxeles físicos del escritorio
    template: np.ndarray | None = None
    lost: int = 0
    gone_reported: bool = False
    vel: tuple = (0.0, 0.0)          # px por fotograma (para buscarlo donde va a estar, no donde estaba)
    alt: Rect | None = None          # posición que dio el OCR con la foto nueva: también se busca ahí


TRACK_SCALE = 0.5  # el rastreador trabaja a media resolución (y las fotos de los textos, igual)
GONE_FRAMES = 3  # fotogramas seguidos sin encontrar el texto para darlo por desaparecido (~0,1 s)
ABSENT = 0.45    # parecido por debajo del cual el texto seguro que no está (entre esto y el umbral: no se sabe)
MOVE_SURE = 0.8  # parecido mínimo para mover el parche (con fondos animados, el ruido "se parece" a medias)
FLAKY_WINDOW = 3.0   # s: si el OCR vuelve a ver un texto así de poco después de darlo por desaparecido...
FLAKY_FOR = 30.0     # ... durante este rato el rastreador no lo da por desaparecido (su aspecto cambia: botón
                     # que se ilumina, fondo animado), solo el OCR


class TextTracker:
    def __init__(self, scale: float = TRACK_SCALE, threshold: float = 0.7, max_targets: int = 40):
        self.scale = scale
        self.threshold = threshold
        self.max_targets = max_targets
        self.targets: dict[str, _Target] = {}
        self.gone: list[str] = []      # textos que acaban de desaparecer (en la última actualización)
        self.present: list[str] = []   # textos encontrados en su sitio en la última actualización
        self._gone_at: dict[str, float] = {}     # clave -> cuándo se dio por desaparecida
        self._flaky_until: dict[str, float] = {}  # clave -> hasta cuándo no se da por desaparecida

    def set_targets(self, items: list[tuple]) -> None:
        """Textos que hay que seguir (los que tienen traducción en pantalla), con la posición del OCR y, si la
        hay, su "foto" sacada de la MISMA imagen que leyó el OCR (clave, rect[, foto]).

        La foto tiene que ser de esa imagen: si se sacara después, en un menú que entra deslizándose el texto
        ya estaría en otro sitio y se fotografiaría el fondo (y el parche se quedaría clavado ahí).
        """
        wanted = {}
        for entry in items[: self.max_targets]:
            key, rect = entry[0], tuple(entry[1])
            wanted[key] = (rect, entry[2] if len(entry) > 2 else None)
        for key in [k for k in self.targets if k not in wanted]:
            del self.targets[key]
        now = time.monotonic()
        for key, (rect, tpl) in wanted.items():
            t = self.targets.get(key)
            gone_at = self._gone_at.pop(key, None) if (t is None or t.gone_reported) else None
            if gone_at is not None and now - gone_at <= FLAKY_WINDOW:
                self._flaky_until[key] = now + FLAKY_FOR   # el OCR lo sigue viendo: no había desaparecido
            if tpl is not None and (tpl.ndim != 2 or float(tpl.std()) <= 8):
                tpl = None
            if t is None:
                self.targets[key] = _Target(key, rect, tpl)
            elif tpl is not None:
                # foto nueva del texto: se busca cerca de donde lo ve el rastreador y de donde lo leyó el OCR
                t.template, t.alt = tpl, rect
                if t.lost > 3:
                    t.rect, t.lost, t.gone_reported, t.vel = rect, 0, False, (0.0, 0.0)
            elif t.lost > 3 or t.template is None:
                # el rastreador lo perdió: manda la posición del OCR y se toma una foto nueva
                t.rect, t.template, t.lost, t.gone_reported, t.vel = rect, None, 0, False, (0.0, 0.0)

    def update(self, gray: np.ndarray, origin: tuple[int, int]) -> dict[str, Rect]:
        """`gray`: imagen en grises de la fuente; `origin`: su esquina en el escritorio. Devuelve lo que se movió."""
        import cv2

        self.gone, self.present = [], []
        if not self.targets:
            return {}
        s = self.scale
        small = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s != 1 else gray
        H, W = small.shape[:2]
        ox, oy = origin
        moved: dict[str, Rect] = {}
        for t in self.targets.values():
            x, y, w, h = t.rect
            rx, ry = int((x - ox) * s), int((y - oy) * s)
            rw, rh = max(1, int(w * s)), max(1, int(h * s))
            if t.template is None:
                if rw >= 8 and rh >= 6 and 0 <= rx and 0 <= ry and rx + rw <= W and ry + rh <= H:
                    patch = small[ry:ry + rh, rx:rx + rw]
                    if float(patch.std()) > 8:  # hace falta algo de detalle para encontrarlo
                        t.template = patch.copy()
                continue
            th, tw = t.template.shape[:2]
            vx, vy = t.vel
            centers = [(rx + int(round(vx * s)), ry + int(round(vy * s)))]   # donde debería estar ya
            if t.alt is not None:
                centers.append((int((t.alt[0] - ox) * s), int((t.alt[1] - oy) * s)))
                t.alt = None
            mx = max(int(40 * s), tw // 2) + int(abs(vx) * s)
            my = max(int(30 * s), th) + int(abs(vy) * s)
            best = None
            for cx, cy in centers:
                x0, y0 = max(0, cx - mx), max(0, cy - my)
                x1, y1 = min(W, cx + tw + mx), min(H, cy + th + my)
                if x1 - x0 < tw or y1 - y0 < th:
                    continue
                res = cv2.matchTemplate(small[y0:y1, x0:x1], t.template, cv2.TM_CCOEFF_NORMED)
                _, score, _, loc = cv2.minMaxLoc(res)
                if best is None or score > best[0]:
                    best = (score, x0 + loc[0], y0 + loc[1])
            if best is None or best[0] < ABSENT:
                t.vel = (0.0, 0.0)
                self._miss(t)
                continue
            if best[0] < self.threshold:
                t.vel = (0.0, 0.0)   # no se sabe (fondo animado, brillo): ni se mueve ni se da por desaparecido
                continue
            t.lost = 0
            self.present.append(t.key)
            nx, ny = int(round(best[1] / s)) + ox, int(round(best[2] / s)) + oy
            dx, dy = nx - x, ny - y
            if best[0] < MOVE_SURE:
                t.vel = (0.0, 0.0)   # está, pero no tan claro como para moverlo (el ruido se parece a medias)
                continue
            if abs(dx) >= 2 or abs(dy) >= 2:
                t.vel = (0.5 * vx + 0.5 * dx, 0.5 * vy + 0.5 * dy)
                t.rect = (nx, ny, w, h)
                moved[t.key] = t.rect
            else:
                t.vel = (0.5 * vx, 0.5 * vy)
        return moved

    def offset(self, key: str, anchor) -> tuple[int, int]:
        """Cuánto se ha movido el texto desde `anchor` (donde estaba al sacar su fondo limpio)."""
        t = self.targets.get(key)
        if t is None or not anchor:
            return 0, 0
        return t.rect[0] - anchor[0], t.rect[1] - anchor[1]

    def _miss(self, t: _Target) -> None:
        """No está donde estaba ni cerca: si sigue así unos fotogramas, el texto ha desaparecido
        (se cerró el diálogo, pasó a la frase siguiente…) y la traducción tiene que irse ya."""
        t.lost += 1
        if t.lost >= GONE_FRAMES and not t.gone_reported:
            if self._flaky_until.get(t.key, 0.0) > time.monotonic():
                return   # su aspecto cambia sin que desaparezca: lo decide el OCR
            t.gone_reported = True
            self._gone_at[t.key] = time.monotonic()
            self.gone.append(t.key)
            if len(self._gone_at) > 200:
                for k in list(self._gone_at)[:100]:
                    del self._gone_at[k]


try:
    from PySide6.QtCore import QThread, Signal
except ImportError:  # pragma: no cover
    QThread = object  # type: ignore[assignment,misc]
    Signal = None  # type: ignore[assignment]

if Signal is not None:
    class TrackerWorker(QThread):
        moved = Signal(dict)  # clave -> rect
        gone = Signal(list)   # claves de textos que ya no están en pantalla
        seen = Signal(list)   # claves de textos que siguen en su sitio (cada ~0,2 s)
        plates = Signal(dict)  # clave -> fondo "limpio" al momento (o None: vuelve al guardado)

        def __init__(self, make_grabber, fps: int = 25):
            super().__init__()
            self._make_grabber = make_grabber
            self.fps = fps
            self._stop = False
            self._lock = threading.Lock()
            self._pending: list[tuple[str, Rect]] | None = None
            self._plates: list[tuple] = []            # (clave, fondo, máscara, rect) de los parches con fondo natural
            self._animating: set[str] = set()
            self.track_moves = True                   # mover los parches con el texto (Ajustes)
            self.active_provider = None
            # True si la captura no ve el overlay (si lo viera, el parche "taparía" el texto y parecería
            # que desapareció): solo entonces se avisa de los textos desaparecidos
            self.gone_allowed = None

        def set_targets(self, items: list[tuple[str, Rect]]) -> None:
            with self._lock:
                self._pending = list(items)

        def set_plates(self, plates: list[tuple]) -> None:
            with self._lock:
                self._plates = list(plates)

        def stop(self) -> None:
            self._stop = True

        def _animate_plates(self, frame, tracker=None) -> None:
            """Fondos que se animan (botón que parpadea) o que se mueven con su texto (menú que entra
            deslizándose): se recalcula el fondo limpio en cada fotograma, en la posición actual del texto."""
            from .plate import animate_plate

            with self._lock:
                plates = list(self._plates)
            out: dict = {}
            H, W = frame.image.shape[:2]
            for entry in plates:
                key, plate, alpha, (px, py, pw, ph) = entry[:4]
                dx, dy = tracker.offset(key, entry[4]) if (tracker is not None and len(entry) > 4) else (0, 0)
                x, y = px + dx - frame.left, py + dy - frame.top
                if x < 0 or y < 0 or x + pw > W or y + ph > H or alpha is None:
                    continue
                live = animate_plate(plate, alpha, frame.image[y:y + ph, x:x + pw])
                if live is not None:
                    out[key] = live
                    self._animating.add(key)
                elif key in self._animating:
                    out[key] = None  # ya no se anima: vale el guardado
                    self._animating.discard(key)
            if out:
                self.plates.emit(out)

        def run(self) -> None:
            import cv2

            try:
                grabber = self._make_grabber()
            except Exception:
                log.exception("No se pudo iniciar el rastreador")
                return
            tracker = TextTracker()
            period = 1.0 / max(1, self.fps)
            frames = 0
            try:
                while not self._stop:
                    t0 = time.perf_counter()
                    with self._lock:
                        pending, self._pending = self._pending, None
                    if pending is not None:
                        tracker.set_targets(pending)
                    active = self.active_provider is None or self.active_provider()
                    with self._lock:
                        has_plates = bool(self._plates)
                    if (tracker.targets or has_plates) and active:
                        try:
                            frame = grabber.grab(use_region=False)
                        except Exception:
                            log.debug("Rastreador: fallo al capturar", exc_info=True)
                            frame = None
                        if frame is not None:
                            gray = cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY)
                            moved = tracker.update(gray, (frame.left, frame.top))
                            if moved and self.track_moves:
                                self.moved.emit(moved)
                            # ¿la captura ve solo el juego? (WGC, o el overlay está oculto de las capturas)
                            can_vanish = getattr(grabber, "using", "") == "wgc" or bool(
                                self.gone_allowed and self.gone_allowed())
                            if has_plates and can_vanish:
                                self._animate_plates(frame, tracker)
                            elif self._animating:
                                # si la captura ve nuestro parche, "rehacer el fondo" lo sacaría de nuestro propio
                                # dibujo y, fotograma a fotograma, se emborronaría: vale el fondo limpio guardado
                                self.plates.emit({k: None for k in self._animating})
                                self._animating.clear()
                            if tracker.gone and can_vanish:
                                self.gone.emit(list(tracker.gone))
                            frames += 1
                            if tracker.present and frames % max(1, self.fps // 5) == 0:
                                self.seen.emit(list(tracker.present))
                    rest = period - (time.perf_counter() - t0)
                    if rest > 0:
                        self.msleep(int(rest * 1000))
            finally:
                grabber.close()
