"""Capa 4 sobre el juego: botones grandes en los bordes que se eligen manteniendo la mirada (o el puntero) encima.

La ventana no recibe clics ni quita el foco al juego.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..gaze import MORE, REST, SLOTS, Dwell, layout
from ..gaze.board import hit, nearest
from ..onehand import Profile
from ..onehand.actions import TURNS
from ..platform import IS_WINDOWS, win32
from .common import ACCENT

REST_FACTOR = 1.5     # descansar y volver cuestan un poco más: no deben pasar sin querer
_ARROWS = {"turn_left": "◀", "turn_right": "▶", "look_up": "▲", "look_down": "▼"}


class GazeBoard(QWidget):
    chosen = Signal(str)              # acción elegida
    turn_started = Signal(str)        # se mantiene mientras se mira
    turn_ended = Signal()
    rested = Signal(bool)

    def __init__(self, profile: Profile, pages: list[list[str]], seconds: float, size: int, opacity: int):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.profile, self.pages, self.size_pct, self.opacity = profile, pages, size, opacity
        self.dwell = Dwell(seconds)
        self.page = 0
        self.resting = True           # se empieza descansando: nada se elige hasta mirar «Empezar»
        self.waiting = False          # el juego no está delante
        self.by_zones = False         # con la cámara: vale el botón más cercano a la mirada
        self.notice = ""              # aviso que se enseña arriba («No te veo la cara»)
        self.on: set[str] = set()     # acciones que siguen puestas (andar, correr…)
        self._turning = False
        self._drawn = None
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Hiladia · Control con la mirada")
        self._top = QTimer(self, interval=500, timeout=lambda: win32.force_topmost(int(self.winId())))

    # ------------------------------------------------------------- consulta
    def action(self, button: str) -> str:
        return self.pages[self.page][SLOTS.index(button)] if button in SLOTS else ""

    def rects(self) -> dict:
        """Solo los botones que se pueden elegir ahora."""
        if self.waiting:
            return {}
        every = layout(self.width(), self.height(), self.size_pct)
        return {b: r for b, r in every.items()
                if b == REST or not self.resting and (self.action(b) or b == MORE and len(self.pages) > 1)}

    def text(self, button: str) -> str:
        if button == REST:
            return "Empezar" if self.resting else "Descansar"
        if button == MORE:
            return f"Más ({self.page + 1} de {len(self.pages)})"
        a = self.action(button)
        name = self.profile.action_name(a)
        if a in self.on:
            return "Parar" if a == "advance" else f"{name} (puesto)"
        return f"{_ARROWS[a]} {name}" if a in _ARROWS else name

    # -------------------------------------------------------------- mirada
    def look(self, point: QPointF | None, now: float) -> None:
        """Dónde se mira, en coordenadas de esta ventana (None = no se sabe)."""
        rects = self.rects()
        if self.dwell.target and self.dwell.target not in rects:
            self._end_turn()
            self.dwell.reset()
        looked = ""
        if point is not None and self.by_zones:
            every = layout(self.width(), self.height(), self.size_pct)
            looked = nearest(every, point.x(), point.y(), self.width(), self.height(), self.dwell.target)
            looked = looked if looked in rects else ""
        elif point is not None:
            looked = hit(rects, point.x(), point.y(), self.dwell.target)
        picked, _left = self.dwell.update(looked, now, REST_FACTOR if looked == REST else 1.0)
        if self._turning and not self.dwell.fired:
            self._end_turn()
        if picked:
            self._pick(picked)
        drawn = (self.dwell.target, round(self.dwell.progress, 2), self.page, self.resting, self.waiting,
                 frozenset(self.on), self.notice)
        if drawn != self._drawn:
            self._drawn = drawn
            self.update()

    def _pick(self, button: str) -> None:
        if button == REST:
            self.resting = not self.resting
            self.rested.emit(self.resting)
        elif button == MORE:
            self.page = (self.page + 1) % len(self.pages)
        elif self.action(button) in TURNS:
            self._turning = True
            self.turn_started.emit(self.action(button))
        else:
            self.chosen.emit(self.action(button))

    def rest(self) -> None:
        """Descansar sin que lo elija nadie (se ha dejado de ver la cara)."""
        if not self.resting:
            self._end_turn()
            self.dwell.reset()
            self.resting = True
            self.rested.emit(True)

    def _end_turn(self) -> None:
        if self._turning:
            self._turning = False
            self.turn_ended.emit()

    def set_state(self, waiting: bool, on: set[str]) -> None:
        self.waiting, self.on = waiting, on

    # ------------------------------------------------------------- ventana
    def cover(self, r: QRect) -> None:
        if r != self.geometry():
            self.setGeometry(r)

    def showEvent(self, event):
        super().showEvent(event)
        if IS_WINDOWS:
            self._top.start()
            win32.make_noactivate(int(self.winId()))
            win32.exclude_from_capture(int(self.winId()))    # que la traducción no lea los botones

    def hideEvent(self, event):
        self._top.stop()
        self._end_turn()
        super().hideEvent(event)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.waiting:
            self._message(p, "Vuelve al juego para usar los botones")
            return
        for b, r in self.rects().items():
            self._button(p, b, QRectF(*r))
        if self.notice:
            self._message(p, self.notice)

    def _message(self, p: QPainter, text: str) -> None:
        r = QRectF(self.width() * 0.3, self.height() * 0.32, self.width() * 0.4, self.height() * 0.08)
        self._box(p, r, 215, QPen(QColor(ACCENT), 2))
        self._text(p, r, text)

    def _box(self, p: QPainter, r: QRectF, alpha: int, pen: QPen) -> None:
        p.setPen(pen)
        p.setBrush(QColor(14, 17, 22, alpha))
        p.drawRoundedRect(r, 16, 16)

    def _text(self, p: QPainter, r: QRectF, text: str) -> None:
        """La letra más grande que quepa, hasta en dos o tres líneas."""
        area = r.adjusted(12, 8, -12, -8)
        f = QFont(self.font())
        f.setBold(True)
        size = max(12, int(r.height() * 0.24))
        while True:
            f.setPixelSize(size)
            p.setFont(f)
            need = p.boundingRect(area, Qt.AlignCenter | Qt.TextWordWrap, text)
            if size <= 12 or (need.width() <= area.width() and need.height() <= area.height()):
                break
            size -= 2
        p.setPen(QColor("#FFFFFF"))
        p.drawText(area, Qt.AlignCenter | Qt.TextWordWrap, text)

    def _button(self, p: QPainter, b: str, r: QRectF) -> None:
        looked, active = b == self.dwell.target, self.action(b) in self.on
        self._box(p, r, 230 if looked else round(self.opacity * 2.55),
                  QPen(QColor(ACCENT if looked or active else "#C8CDD6"), 5 if looked or active else 2))
        if looked:                                            # se llena de abajo arriba: al llegar arriba, se elige
            k = self.dwell.progress
            fill = QRectF(r.x(), r.bottom() - r.height() * k, r.width(), r.height() * k)
            p.save()
            p.setClipRect(fill)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(242, 181, 68, 130))
            p.drawRoundedRect(r, 16, 16)
            p.restore()
        self._text(p, r, self.text(b))
