"""Captura de fotogramas de la fuente elegida (solo la zona de interés)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np

from ..platform import IS_WINDOWS, win32
from .sources import CaptureSource, Rect, new_mss, source_rect

log = logging.getLogger(__name__)

# Zonas predefinidas (relativas a la fuente). Pensadas para no obligar a
# arrastrar el ratón: los cuadros de diálogo suelen estar abajo.
REGION_PRESETS: dict[str, tuple[str, list[float] | None]] = {
    "full": ("Toda la imagen", None),
    "bottom_third": ("Tercio inferior (diálogos)", [0.0, 2 / 3, 1.0, 1 / 3]),
    "bottom_half": ("Mitad inferior", [0.0, 0.5, 1.0, 0.5]),
    "top_half": ("Mitad superior", [0.0, 0.0, 1.0, 0.5]),
    "center": ("Centro (menús)", [0.15, 0.15, 0.7, 0.7]),
    "custom": ("Zona personalizada…", None),
}


@dataclass
class Frame:
    image: np.ndarray        # BGR (H, W, 3), contiguo
    left: int                # posición física en el escritorio de la esquina sup. izq. de `image`
    top: int
    source_rect: Rect        # rectángulo físico de la fuente completa


def apply_region(rect: Rect, region: list[float] | None) -> Rect:
    x, y, w, h = rect
    if not region:
        return rect
    rx, ry, rw, rh = (min(max(float(v), 0.0), 1.0) for v in region)
    nx, ny = x + int(round(rx * w)), y + int(round(ry * h))
    nw, nh = max(1, int(round(rw * w))), max(1, int(round(rh * h)))
    nw, nh = min(nw, x + w - nx), min(nh, y + h - ny)
    return nx, ny, max(1, nw), max(1, nh)


class Grabber:
    """Debe usarse siempre desde el mismo hilo (mss no es thread-safe)."""

    def __init__(self, source: CaptureSource, method: str = "screen", region: list[float] | None = None):
        self.source = source
        self.method = method
        self.region = region
        self._sct = None  # instancia de mss, creada en el hilo que captura
        self._printwindow_failed = False

    def close(self) -> None:
        if self._sct is not None:
            self._sct.close()
            self._sct = None

    def _current_rect(self) -> Rect | None:
        if self.source.kind == "monitor":
            if self._sct is None:
                self._sct = new_mss()
            mons = self._sct.monitors
            if not 1 <= self.source.monitor_index < len(mons):
                return None
            m = mons[self.source.monitor_index]
            return m["left"], m["top"], m["width"], m["height"]
        return source_rect(self.source)

    def grab(self, use_region: bool = True) -> Frame | None:
        rect = self._current_rect()
        if rect is None:
            return None
        region = self.region if use_region else None

        if (self.method == "printwindow" and self.source.kind == "window" and IS_WINDOWS
                and not self._printwindow_failed):
            full = win32.print_window(self.source.hwnd)
            if full is not None:
                sx, sy, sw, sh = rect
                fh, fw = full.shape[:2]
                x, y, w, h = apply_region((0, 0, fw, fh), region)
                crop = np.ascontiguousarray(full[y:y + h, x:x + w])
                # PrintWindow trabaja en píxeles de la ventana; se asume escala 1:1 con la pantalla
                return Frame(crop, sx + x, sy + y, rect)
            self._printwindow_failed = True
            log.info("PrintWindow no funciona con esta ventana; se usa captura de pantalla")

        x, y, w, h = apply_region(rect, region)
        if self._sct is None:
            self._sct = new_mss()
        shot = self._sct.grab({"left": x, "top": y, "width": w, "height": h})
        img = np.ascontiguousarray(np.asarray(shot)[:, :, :3])
        return Frame(img, x, y, rect)
