"""Fuentes de captura: pantallas completas o ventanas concretas (como en Discord)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import mss
import numpy as np

from ..config import SourceConfig
from ..platform import IS_WINDOWS, win32

log = logging.getLogger(__name__)

Rect = tuple[int, int, int, int]  # x, y, w, h en píxeles físicos de escritorio


def new_mss():
    """mss >= 10 renombró la clase a MSS; se soportan ambas versiones."""
    return mss.MSS() if hasattr(mss, "MSS") else mss.mss()


@dataclass
class CaptureSource:
    kind: str                 # "monitor" | "window"
    title: str
    monitor_index: int = 0    # índice mss (1..n)
    hwnd: int = 0
    process: str = ""
    minimized: bool = False

    @property
    def label(self) -> str:
        if self.kind == "monitor":
            return self.title
        return f"{self.title}  ·  {self.process}" if self.process else self.title

    def to_config(self, cfg: SourceConfig) -> None:
        cfg.kind = self.kind
        cfg.monitor_index = self.monitor_index
        cfg.window_title = self.title if self.kind == "window" else ""
        cfg.window_process = self.process if self.kind == "window" else ""


def list_monitors() -> list[CaptureSource]:
    with new_mss() as sct:
        mons = sct.monitors[1:]
    out = []
    for i, m in enumerate(mons, start=1):
        primary = " (principal)" if m["left"] == 0 and m["top"] == 0 else ""
        out.append(CaptureSource("monitor", f"Pantalla {i}{primary} — {m['width']}×{m['height']}",
                                 monitor_index=i))
    return out


def list_windows(everything: bool = False) -> list[CaptureSource]:
    return [CaptureSource("window", w.title, hwnd=w.hwnd, process=w.process, minimized=w.minimized)
            for w in win32.list_windows(everything)]


def resolve_source(cfg: SourceConfig) -> CaptureSource | None:
    """Reencuentra la fuente guardada en la config (las ventanas cambian de hwnd entre sesiones)."""
    if cfg.kind == "monitor":
        mons = list_monitors()
        if not mons:
            return None
        idx = cfg.monitor_index if 1 <= cfg.monitor_index <= len(mons) else 1
        return mons[idx - 1]
    windows = list_windows()
    proc = cfg.window_process.lower()
    same_proc = [w for w in windows if proc and w.process.lower() == proc]
    for w in same_proc:
        if w.title == cfg.window_title:
            return w
    if same_proc:  # el título cambia a menudo (p. ej. "Juego - Capítulo 2")
        return same_proc[0]
    for w in windows:
        if w.title == cfg.window_title:
            return w
    return None


def source_rect(source: CaptureSource) -> Rect | None:
    """Rectángulo actual de la fuente en píxeles físicos del escritorio."""
    if source.kind == "monitor":
        with new_mss() as sct:
            mons = sct.monitors
            if not 1 <= source.monitor_index < len(mons):
                return None
            m = mons[source.monitor_index]
            return m["left"], m["top"], m["width"], m["height"]
    return win32.client_rect_on_screen(source.hwnd)


def thumbnail(source: CaptureSource, max_w: int = 320) -> np.ndarray | None:
    """Miniatura BGR para el selector. Para ventanas intenta PrintWindow (aunque estén tapadas)."""
    img = None
    try:
        if source.kind == "window" and IS_WINDOWS:
            img = win32.print_window(source.hwnd)
        if img is None:
            rect = source_rect(source)
            if rect:
                x, y, w, h = rect
                with new_mss() as sct:
                    shot = sct.grab({"left": x, "top": y, "width": w, "height": h})
                img = np.asarray(shot)[:, :, :3]
    except Exception:
        log.debug("No se pudo generar miniatura de %s", source.title, exc_info=True)
        return None
    if img is None or img.size == 0:
        return None
    import cv2

    h, w = img.shape[:2]
    scale = min(1.0, max_w / float(w))
    if scale < 1.0:
        img = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(img)
