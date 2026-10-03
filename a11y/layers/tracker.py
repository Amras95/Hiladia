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


GONE_FRAMES = 3  # fotogramas seguidos sin encontrar el texto para darlo por desaparecido (~0,1 s)


class TextTracker:
    def __init__(self, scale: float = 0.5, threshold: float = 0.7, max_targets: int = 12):
        self.scale = scale
        self.threshold = threshold
        self.max_targets = max_targets
        self.targets: dict[str, _Target] = {}
        self.gone: list[str] = []      # textos que acaban de desaparecer (en la última actualización)
        self.present: list[str] = []   # textos encontrados en su sitio en la última actualización

    def set_targets(self, items: list[tuple[str, Rect]]) -> None:
        """Textos que hay que seguir (los que tienen traducción en pantalla), con la posición del OCR."""
        wanted = dict(items[: self.max_targets])
        for key in [k for k in self.targets if k not in wanted]:
            del self.targets[key]
        for key, rect in wanted.items():
            t = self.targets.get(key)
            if t is None:
                self.targets[key] = _Target(key, rect)
            elif t.lost > 3 or t.template is None:
                # el rastreador lo perdió: manda la posición del OCR y se toma una foto nueva
                t.rect, t.template, t.lost, t.gone_reported = rect, None, 0, False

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
            mx, my = max(int(40 * s), tw // 2), max(int(30 * s), th)
            x0, y0 = max(0, rx - mx), max(0, ry - my)
            x1, y1 = min(W, rx + tw + mx), min(H, ry + th + my)
            if x1 - x0 < tw or y1 - y0 < th:
                self._miss(t)
                continue
            res = cv2.matchTemplate(small[y0:y1, x0:x1], t.template, cv2.TM_CCOEFF_NORMED)
            _, score, _, loc = cv2.minMaxLoc(res)
            if score < self.threshold:
                self._miss(t)
                continue
            t.lost = 0
            self.present.append(t.key)
            nx, ny = int(round((x0 + loc[0]) / s)) + ox, int(round((y0 + loc[1]) / s)) + oy
            if abs(nx - x) >= 2 or abs(ny - y) >= 2:
                t.rect = (nx, ny, w, h)
                moved[t.key] = t.rect
        return moved

    def _miss(self, t: _Target) -> None:
        """No está donde estaba ni cerca: si sigue así unos fotogramas, el texto ha desaparecido
        (se cerró el diálogo, pasó a la frase siguiente…) y la traducción tiene que irse ya."""
        t.lost += 1
        if t.lost >= GONE_FRAMES and not t.gone_reported:
            t.gone_reported = True
            self.gone.append(t.key)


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

        def _animate_plates(self, frame) -> None:
            """Fondos que se animan (botón que parpadea): se recalcula el fondo limpio en cada fotograma."""
            from .plate import animate_plate

            with self._lock:
                plates = list(self._plates)
            out: dict = {}
            H, W = frame.image.shape[:2]
            for key, plate, alpha, (px, py, pw, ph) in plates:
                x, y = px - frame.left, py - frame.top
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
                            if has_plates:
                                self._animate_plates(frame)
                            can_vanish = getattr(grabber, "using", "") == "wgc" or bool(
                                self.gone_allowed and self.gone_allowed())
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
