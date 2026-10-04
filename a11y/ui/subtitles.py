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

SIDES = ("off", "left", "right", "bottom", "auto")
FADE = 1.5   # s de desvanecimiento al final

# Tiempo de lectura de una frase: 1 s para fijar la vista + 0,3 s por palabra (≈ 200 palabras por minuto, la
# velocidad de lectura de subtítulos de un adulto), entre 2,5 y 12 s.
READ_BASE, READ_PER_WORD, READ_MIN, READ_MAX = 1.0, 0.3, 2.5, 12.0


def reading_seconds(text: str) -> float:
    """Segundos que hacen falta para leer `text` con calma."""
    words = len(_plain(text).split())
    return max(READ_MIN, min(READ_MAX, READ_BASE + READ_PER_WORD * words))


def _plain(text: str) -> str:
    return text.replace("{", "").replace("}", "")


def _like(a: str, b: str) -> bool:
    """¿Es la misma frase? (igual, o casi: el OCR la leyó con alguna letra distinta)"""
    from difflib import SequenceMatcher

    a, b = a.casefold().strip(), b.casefold().strip()
    return a == b or SequenceMatcher(None, a, b).ratio() >= 0.8


def _sentence_like(text: str) -> bool:
    """Frase de diálogo y no una opción o botón ("Hablar con Iris", "Investigar"): las opciones siguen en
    pantalla o vuelven a salir, no hace falta dejarlas a un lado."""
    t = _plain(text).strip().rstrip("»\"”')")
    return len(t.split()) >= 4 or t[-1:] in (".", "!", "?", "…")


@dataclass
class _Line:
    key: str
    speaker: str
    text: str
    since: float
    last: float
    until: float = 0.0     # modo automático: hasta cuándo se queda (0 = según `seconds`)


@dataclass
class _Shown:
    """Frase de diálogo que está en pantalla (modo automático): desde cuándo se ve su traducción."""
    text: str
    speaker: str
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
        self._shown: dict[str, _Shown] = {}   # modo automático: lo que está ahora en pantalla
        self._avoid: list[tuple] = []          # modo automático: dónde hay texto del juego (no se pone ahí)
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
        if self.side == "auto":
            self._feed_auto(result, now)
            return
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

    def _feed_auto(self, result, now: float) -> None:
        """Solo las frases que pasan demasiado rápido: cuando una frase de diálogo desaparece del juego antes de
        que haya dado tiempo a leer su traducción, se queda aquí lo que falte (más palabras, más tiempo). Las que
        llegan traducidas tarde (la frase ya se fue) también."""
        present: set[str] = set()
        self._avoid = [tuple(it.rect) for it in result.items]
        for it in result.items:
            if getattr(it, "role", "") != "dialogue" or not it.translation or it.stuck or it.translation == it.key:
                continue
            if it.progress is not None and not getattr(it, "instant", False):
                continue
            key = getattr(it, "dialog_id", "") or it.key
            present.add(key)
            sh = self._shown.get(key)
            if sh is None:
                self._shown[key] = _Shown(_plain(it.translation), getattr(it, "speaker", "") or "", now, now)
            else:
                sh.text, sh.last = _plain(it.translation), now
        # lo que sigue en pantalla (con cualquier lectura: el OCR cambia alguna letra y la clave cambia) no se repite
        on_screen = [_plain(it.translation) for it in result.items if it.translation]
        for key, tr, speaker in getattr(result, "late", ()) or ():
            if not any(_like(_plain(tr), t) for t in on_screen):
                self._add_auto(key, _plain(tr), speaker, 0.0, now)   # no llegó a verse: entera
        if getattr(result, "changed", True):
            for key in [k for k in self._shown if k not in present]:
                sh = self._shown.pop(key)
                if not any(_like(sh.text, t) for t in on_screen):
                    self._add_auto(key, sh.text, sh.speaker, now - sh.since, now)   # lo que llegó a verse
        if result.source_rect:
            band = self._free_band(result.source_rect)
            if band != getattr(self, "_band", None):
                self._band = band
                self._game = None
                self.place(result.source_rect)
        self.update()

    def _add_auto(self, key: str, text: str, speaker: str, seen: float, now: float) -> None:
        owed = reading_seconds(text) - seen
        if owed < 0.8 or not _sentence_like(text) or any(ln.key == key or _like(ln.text, text) for ln in self.lines):
            return   # ya dio tiempo a leerla, es una opción del menú (no una frase) o ya está aquí
        self.lines.append(_Line(key, speaker, text, now, now, until=now + max(2.0, owed)))
        self.lines = self.lines[-self.max_lines:]

    def _expire(self) -> None:
        now = time.monotonic()
        before = len(self.lines)
        self.lines = [ln for ln in self.lines
                      if (now < ln.until + FADE if ln.until else now - ln.last < self.seconds + FADE)]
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
        if self.side == "auto":
            r = self._free_band(game_rect)
        elif self.side == "left":
            r = (x + 12, y + int(h * 0.08), int(w * 0.27), int(h * 0.62))
        elif self.side == "bottom":
            r = (x + int(w * 0.1), y + h - int(h * 0.2) - 8, int(w * 0.8), int(h * 0.2))
        else:
            r = (x + w - int(w * 0.27) - 12, y + int(h * 0.08), int(w * 0.27), int(h * 0.62))
        self.setGeometry(physical_to_logical(*r))
        if IS_WINDOWS and self.isVisible():
            win32.set_window_rect(int(self.winId()), *r)

    def _free_band(self, game_rect: tuple) -> tuple:
        """Una franja de la pantalla del juego sin texto: arriba si está libre (los diálogos suelen ir abajo), si no
        en el centro, y si no a la derecha."""
        x, y, w, h = game_rect
        bands = [(x + int(w * 0.15), y + int(h * 0.04), int(w * 0.7), int(h * 0.24)),
                 (x + int(w * 0.15), y + int(h * 0.36), int(w * 0.7), int(h * 0.22)),
                 (x + w - int(w * 0.27) - 12, y + int(h * 0.08), int(w * 0.27), int(h * 0.62))]

        def busy(b) -> bool:
            bx, by, bw, bh = b
            return any(min(bx + bw, ax + aw) > max(bx, ax) and min(by + bh, ay + ah) > max(by, ay)
                       for ax, ay, aw, ah in self._avoid)

        return next((b for b in bands if not busy(b)), bands[0])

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
        if self.side == "auto":
            top = 0   # en una franja libre de arriba o del centro: pegado arriba
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 12, 16, 190))
        p.drawRoundedRect(QRectF(0, top, self.width(), min(total, self.height())), 12, 12)
        y = top + pad
        for ln, h_name, h_text in blocks:
            if ln.until:
                alpha = 1.0 if now < ln.until else max(0.0, 1.0 - (now - ln.until) / FADE)
            else:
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
