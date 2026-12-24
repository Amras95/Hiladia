"""Reconoce en la imagen del juego si hay un menú, un combate o un diálogo abiertos, para cambiar de modo sin pedirlo.

Solo mira la pantalla: no lee la memoria del juego ni pulsa nada. Cambia qué hace el siguiente toque de la persona.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable

import cv2
import numpy as np

log = logging.getLogger(__name__)
READ_S = 0.15
ON_READS, OFF_READS = 2, 4            # lecturas iguales seguidas para poner el modo y para quitarlo
_W, _H = 320, 180


def visible(image: np.ndarray) -> bool | None:
    """¿Hay algún cuadro azul de los del juego? None si la pantalla está en negro y no se puede saber."""
    small = cv2.resize(image, (_W, _H), interpolation=cv2.INTER_AREA)
    if small.max() < 40:
        return None
    b, g, r = (small[..., i].astype(np.int16) for i in range(3))
    blue = ((b > 35) & (r * 10 < b * 3) & (g * 10 < b * 3)).astype(np.uint8)       # el agua y el cielo llevan verde
    _, _, stats, _ = cv2.connectedComponentsWithStats(blue)
    return any(w >= 40 and h >= 10 and area >= 600 and area >= 0.6 * w * h for _x, _y, w, h, area in stats[1:].tolist())


class Steady:
    """No se cambia por un fotograma suelto. Un fundido a negro deja el modo como estaba."""

    def __init__(self) -> None:
        self.menu = False
        self._same = 0

    def feed(self, seen: bool | None) -> bool:
        if seen is None:
            return self.menu
        self._same = self._same + 1 if seen != self.menu else 0
        if self._same >= (OFF_READS if self.menu else ON_READS):
            self.menu, self._same = seen, 0
        return self.menu


class MenuWatcher:
    """Mira la ventana del juego en un hilo aparte. `menu` es None hasta la primera lectura."""

    def __init__(self, source, grabber_cls=None, in_front: Callable[[], bool] = lambda: True):
        self.menu: bool | None = None
        self.fades = 0                    # cuántas veces se ha ido a negro: cambio de pantalla o combate
        self._source, self._cls, self._in_front = source, grabber_cls, in_front
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._run, name="onehand-menus", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        grabber = None
        try:
            if self._cls is None:
                from ..capture.grabber import Grabber
                self._cls = Grabber
            grabber, steady = self._cls(self._source, "wgc", wgc_interval_ms=int(READ_S * 1000)), Steady()
            dark = False
            while not self._end.wait(READ_S):
                frame = grabber.grab(False)
                # sin captura de ventana se fotografía la pantalla, y ahí puede haber otro programa encima
                if frame is not None and (grabber.using == "wgc" or self._in_front()):
                    seen = visible(frame.image)
                    self.menu = steady.feed(seen)
                    self.fades += seen is None and not dark
                    dark = seen is None
        except Exception:
            log.exception("No se pueden reconocer los menús: el modo menú queda a mano")
        finally:
            if grabber is not None:
                grabber.close()

    def stop(self) -> None:
        self._end.set()
        self._thread.join(2.0)
