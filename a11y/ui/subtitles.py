"""Panel de subtítulos: las últimas frases traducidas, quietas a un lado de la pantalla.

En cinemáticas muy rápidas la traducción encima del texto dura lo mismo que el texto del juego, a veces menos de lo
que hace falta para leerla. Este panel (opcional: Ajustes → Apariencia) va guardando las últimas frases de diálogo
traducidas y las deja un rato más, a la izquierda, a la derecha o abajo, para leerlas con calma.
No recibe clics ni foco y no sale en capturas ni streams (como el resto de overlays).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QWidget

from ..platform import IS_WINDOWS, win32
from .common import physical_to_logical

_FLAGS = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
          | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)

SIDES = ("off", "left", "right", "bottom")
FADE = 1.5   # s de desvanecimiento al final


def _plain(text: str) -> str:
    return text.replace("{", "").replace("}", "")


@dataclass
class _Line:
    key: str
    speaker: str
    text: str
    since: float
    last: float


class SubtitleLog(QWidget):
    def __init__(self, side: str = "right", seconds: float = 15.0, max_lines: int = 4, font_family: str = "Segoe UI",
                 font_size: int = 16):
        super().__init__(None, _FLAGS)
        self.side = side if side in SIDES else "right"
        self.seconds = max(3.0, float(seconds))
        self.max_lines = max(1, int(max_lines))
        self.font_family, self.font_size = font_family, font_size
        self.lines: list[_Line] = []
        self._game: tuple[int, int, int, int] | None = None
        self.excluded = False   # True si Windows lo oculta de las capturas (la app no lo ve al leer la pantalla)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("Subtítulos")
        self._timer = QTimer(self, interval=200, timeout=self._expire)
        self._timer.start()

    # ------------------------------------------------------------- datos
    def feed(self, result) -> None:
        """Cada resultado del pipeline: las frases de diálogo ya traducidas (no las provisionales)."""
        if getattr(result, "paused", False):
            return
        now = time.monotonic()
        if result.source_rect:
            self.place(result.source_rect)
        for it in result.items:
            if (getattr(it, "role", "") != "dialogue" or not it.translation or it.live or it.stuck
                    or it.translation == it.key or getattr(it, "provisional", False)):
                continue
            if it.progress is not None and not getattr(it, "instant", False):
                continue  # aún se está escribiendo
            key = getattr(it, "dialog_id", "") or it.key
            text = _plain(it.translation)
            line = next((ln for ln in self.lines if ln.key == key or ln.text == text), None)
            if line is not None:
                line.text, line.last = text, now   # la misma frase (o su traducción mejorada)
                continue
            self.lines.append(_Line(key, getattr(it, "speaker", "") or "", text, now, now))
            self.lines = self.lines[-self.max_lines:]
        self.update()

    def _expire(self) -> None:
        now = time.monotonic()
        before = len(self.lines)
        self.lines = [ln for ln in self.lines if now - ln.last < self.seconds + FADE]
        if self.lines or before:
            self.update()

    def clear(self) -> None:
        self.lines.clear()
        self.update()

    # ---------------------------------------------------------- posición
    def place(self, game_rect: tuple[int, int, int, int]) -> None:
        if game_rect == self._game:
            return
        self._game = game_rect
        x, y, w, h = game_rect
        if self.side == "left":
            r = (x + 12, y + int(h * 0.08), int(w * 0.27), int(h * 0.62))
        elif self.side == "bottom":
            r = (x + int(w * 0.1), y + h - int(h * 0.2) - 8, int(w * 0.8), int(h * 0.2))
        else:
            r = (x + w - int(w * 0.27) - 12, y + int(h * 0.08), int(w * 0.27), int(h * 0.62))
        self.setGeometry(physical_to_logical(*r))
        if IS_WINDOWS and self.isVisible():
            win32.set_window_rect(int(self.winId()), *r)

    def showEvent(self, event):
        super().showEvent(event)
        if IS_WINDOWS:
            hwnd = int(self.winId())
            self.excluded = bool(win32.exclude_from_capture(hwnd))
            win32.make_noactivate(hwnd)
            win32.force_topmost(hwnd)

    # ------------------------------------------------------------ dibujo
    def paintEvent(self, _event):
        if not self.lines:
            return
        now = time.monotonic()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        pad = 12
        width = self.width() - 2 * pad
        f = QFont(self.font_family)
        f.setPixelSize(max(12, self.font_size))
        fn = QFont(f)
        fn.setBold(True)
        fm, fmn = QFontMetrics(f), QFontMetrics(fn)
        blocks = []
        for ln in self.lines:
            h_name = fmn.height() if ln.speaker else 0
            h_text = fm.boundingRect(QRect(0, 0, width, 100000), Qt.TextWordWrap, ln.text).height()
            blocks.append((ln, h_name, h_text))
        gap = 10
        total = sum(hn + ht for _, hn, ht in blocks) + gap * (len(blocks) - 1) + 2 * pad
        while len(blocks) > 1 and total > self.height():
            _, hn, ht = blocks.pop(0)
            total -= hn + ht + gap
        top = self.height() - min(total, self.height())   # anclado abajo: lo más nuevo, abajo del todo
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 12, 16, 190))
        p.drawRoundedRect(QRectF(0, top, self.width(), min(total, self.height())), 12, 12)
        y = top + pad
        for ln, h_name, h_text in blocks:
            age = now - ln.last
            alpha = 1.0 if age < self.seconds else max(0.0, 1.0 - (age - self.seconds) / FADE)
            newest = ln is self.lines[-1]
            if h_name:
                c = QColor(255, 210, 120)
                c.setAlphaF(alpha)
                p.setFont(fn)
                p.setPen(c)
                p.drawText(QRect(pad, int(y), width, h_name), Qt.TextSingleLine, ln.speaker)
                y += h_name
            c = QColor(255, 255, 255) if newest else QColor(205, 210, 220)
            c.setAlphaF(alpha)
            p.setFont(f)
            p.setPen(c)
            p.drawText(QRect(pad, int(y), width, h_text), Qt.TextWordWrap, ln.text)
            y += h_text + gap
        p.end()
