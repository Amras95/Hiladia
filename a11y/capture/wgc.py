"""Captura del CONTENIDO de la ventana del juego con Windows Graphics Capture (la API que usan Discord y OBS).

A diferencia de "fotografiar la pantalla", solo ve lo que dibuja el juego: ni el overlay de la app ni
otras ventanas que estén encima. Gracias a eso el overlay puede ser visible en streams y grabaciones
sin que el OCR lea la traducción en vez del texto original.

Usa el paquete `windows-capture` (Windows 10 1903+). El fotograma de WGC abarca la ventana entera
(con la barra de título si la tiene); aquí se recorta al área cliente.
"""
from __future__ import annotations

import importlib.util
import logging
import threading
import time

import numpy as np

from ..platform import IS_WINDOWS, win32

log = logging.getLogger(__name__)


def available() -> bool:
    return IS_WINDOWS and importlib.util.find_spec("windows_capture") is not None


class WgcWindowSource:
    """Mantiene la última imagen de la ventana; WGC solo envía fotogramas cuando el juego cambia algo."""

    def __init__(self, hwnd: int, min_interval_ms: int = 80):
        self.hwnd = hwnd
        self.min_interval_ms = min_interval_ms
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._frame_time = 0.0
        self._control = None
        self.failed = False
        self.closed = False

    def start(self) -> None:
        from windows_capture import WindowsCapture

        capture = WindowsCapture(cursor_capture=False, draw_border=False, window_hwnd=int(self.hwnd),
                                 minimum_update_interval=self.min_interval_ms)

        @capture.event
        def on_frame_arrived(frame, capture_control):  # noqa: ARG001 - firma impuesta por la librería
            # El búfer pertenece a la librería y solo vale durante esta llamada: se copia
            img = np.ascontiguousarray(frame.frame_buffer[:, :, :3])
            with self._lock:
                self._frame, self._frame_time = img, time.monotonic()

        @capture.event
        def on_closed():
            self.closed = True

        try:
            self._control = capture.start_free_threaded()
        except Exception:
            self.failed = True
            raise

    def latest(self, wait_s: float = 1.0) -> np.ndarray | None:
        end = time.monotonic() + wait_s
        while True:
            with self._lock:
                if self._frame is not None:
                    return self._frame
            if self.closed or self.failed or time.monotonic() > end:
                return None
            time.sleep(0.02)

    def stop(self) -> None:
        """Para la captura sin quedarse colgado: con la ventana del juego ya cerrada, la librería puede
        tardar o no volver nunca, así que se le da un segundo y se sigue."""
        control, self._control = self._control, None
        if control is None:
            return

        def _stop():
            try:
                control.stop()
            except Exception:
                log.debug("Error al parar WGC", exc_info=True)

        t = threading.Thread(target=_stop, name="wgc-stop", daemon=True)
        t.start()
        t.join(1.0)
        if t.is_alive():
            log.info("WGC no terminó a tiempo al parar (¿se cerró el juego?); se continúa igualmente")


def client_offset(hwnd: int, frame_w: int, frame_h: int) -> tuple[int, int, int, int] | None:
    """Rectángulo del área cliente dentro del fotograma de WGC (x, y, w, h en píxeles del fotograma)."""
    client = win32.client_rect_on_screen(hwnd)
    bounds = win32.extended_frame_bounds(hwnd) or win32.window_rect(hwnd)
    if client is None or bounds is None:
        return None
    cx, cy, cw, ch = client
    bx, by, bw, bh = bounds
    sx = frame_w / bw if bw else 1.0
    sy = frame_h / bh if bh else 1.0
    x, y = int(round((cx - bx) * sx)), int(round((cy - by) * sy))
    w, h = int(round(cw * sx)), int(round(ch * sy))
    x, y = max(0, min(x, frame_w - 1)), max(0, min(y, frame_h - 1))
    return x, y, max(1, min(w, frame_w - x)), max(1, min(h, frame_h - y))
