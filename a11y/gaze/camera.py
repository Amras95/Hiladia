"""Lee la cámara en un hilo aparte. Cada imagen se usa y se olvida: no se guarda, no se enseña y no sale de este PC."""
from __future__ import annotations

import logging
import threading
import time

from .face import Face, FaceReader

log = logging.getLogger(__name__)
OPENING, ON, FAILED, OFF = "opening", "on", "failed", "off"
FPS = 30


def open_camera(index: int):  # pragma: no cover - requiere cámara
    import sys

    import cv2
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)      # los ojos ocupan pocos píxeles: cuantos más, mejor
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    return cap


class Camera:
    def __init__(self, index: int = 0, opener=open_camera, reader=FaceReader):
        self.state = OPENING
        self._index, self._opener, self._reader = index, opener, reader
        self._latest: tuple[int, float, Face | None] = (0, 0.0, None)
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._run, name="hiladia-camara", daemon=True)
        self._thread.start()

    @property
    def latest(self) -> tuple[int, float, Face | None]:
        """(número de lectura, cuándo, cara o None si no se ve)"""
        return self._latest

    def _run(self) -> None:
        cap, bad = None, 0
        try:
            reader = self._reader()
            cap = self._opener(self._index)
            while not self._end.is_set():
                start = time.perf_counter()
                ok, img = cap.read() if cap.isOpened() else (False, None)
                if not ok:
                    bad += 1
                    if bad > 30 or not cap.isOpened():
                        self.state = FAILED
                        return
                    self._end.wait(0.05)
                    continue
                bad = 0
                self._latest = (self._latest[0] + 1, start, reader.read(img))
                self.state = ON
                self._end.wait(max(0.0, 1 / FPS - (time.perf_counter() - start)))
        except Exception:
            log.exception("Error al leer la cámara")
            self.state = FAILED
        finally:
            if cap is not None:
                cap.release()
            if self.state != FAILED:
                self.state = OFF

    def stop(self) -> None:
        self._end.set()
        self._thread.join(3.0)
