"""Calibrar la cámara: mirar nueve puntos, uno a uno. No hay que pulsar nada; Esc lo cancela."""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..gaze import layout
from ..gaze.calibration import Calibration, fit
from ..gaze.camera import FAILED, ON
from .common import ACCENT

INTRO, SETTLE, COLLECT, GIVE_UP = 4.0, 0.9, 1.2, 12.0      # segundos
ENOUGH = 12                                                # lecturas buenas por punto


class CalibrationWindow(QWidget):
    done = Signal(object)         # Calibration, o None si no ha salido
    message = Signal(str)

    def __init__(self, camera, screen, size: int, clock=time.perf_counter):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.camera, self._clock = camera, clock
        g = screen.geometry()
        self.setGeometry(g)
        self._screen = (g.x(), g.y(), g.width(), g.height())
        self.setWindowTitle("Hiladia · Calibrar la mirada")
        self.setAccessibleName("Calibración. Mira cada punto hasta que cambie de sitio. Esc para cancelar")
        self.spots = [(0.5, 0.5)] + [(x + w / 2, y + h / 2) for x, y, w, h in layout(1, 1, size).values()]
        self.samples: list = []
        self._reads: list = []
        self._seen = 0
        self._since = clock()     # desde cuándo se está en este paso
        self._intro = True
        self._over = False
        self._timer = QTimer(self, interval=30, timeout=self.step)
        self._timer.start()

    def step(self) -> None:
        if self._over:
            return
        now = self._clock()
        n, _when, face = self.camera.latest
        if self.camera.state == FAILED:
            self._finish(None, "No se ha podido usar la cámara. Mira si la tiene abierta otro programa.")
            return
        if self._intro:
            if self.camera.state != ON or face is None:
                if now - self._since > GIVE_UP:
                    self._finish(None, "La cámara no te ve la cara. Ponte de frente, con luz delante, y repítelo.")
                    return
            elif now - self._since >= INTRO:
                self._intro, self._since = False, now
        else:
            if n != self._seen and now - self._since >= SETTLE and face is not None:
                self._reads.append((face.features, face.openness))
            if now - self._since >= SETTLE + COLLECT and len(self._reads) >= ENOUGH:
                self._next(now)
            elif now - self._since > GIVE_UP:
                self._finish(None, "He dejado de verte la cara. Ponte de frente, con luz delante, y repítelo.")
                return
        self._seen = n
        self.update()

    def _next(self, now: float) -> None:
        opened = sorted(o for _, o in self._reads)[len(self._reads) // 2]
        keep = [r for r in self._reads if r[1] > opened * 0.6]                # sin los parpadeos
        self.samples.append((self.spots[len(self.samples)], keep))
        self._reads, self._since = [], now
        if len(self.samples) == len(self.spots):
            self._finish(fit(self.samples, self._screen), "")

    def _finish(self, result: Calibration | None, text: str) -> None:
        self._over = True
        self._timer.stop()
        self.hide()
        if text:
            self.message.emit(text)
        self.done.emit(result)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and not self._over:
            self._finish(None, "Calibración cancelada.")

    def closeEvent(self, e):
        if not self._over:
            self._finish(None, "Calibración cancelada.")
        super().closeEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#12151B"))
        f = QFont(self.font())
        f.setPixelSize(max(20, self.height() // 30))
        p.setFont(f)
        p.setPen(QColor("#FFFFFF"))
        if self._intro:
            face = self.camera.latest[2] is not None
            p.drawText(self.rect(), Qt.AlignCenter | Qt.TextWordWrap,
                       "Siéntate como cuando juegas.\n\nVan a salir nueve puntos, uno a uno. Mira cada uno hasta que cambie "
                       "de sitio, moviendo los ojos y dejando la cabeza quieta.\n\nEmpieza solo. Esc para cancelar.\n\n"
                       + ("Te veo bien." if face else "Buscando tu cara…"))
            return
        x, y = self.spots[min(len(self.samples), len(self.spots) - 1)]
        c = QPointF(x * self.width(), y * self.height())
        k = min(1.0, (self._clock() - self._since) / (SETTLE + COLLECT))      # el aro se cierra: ayuda a mirar el centro
        r = self.height() * (0.05 - 0.035 * k)
        p.setPen(QPen(QColor(ACCENT), 5))
        p.drawEllipse(c, r, r)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(c, 7, 7)
        if self.camera.latest[2] is None:
            p.setPen(QColor("#FFFFFF"))
            p.drawText(QRectF(0, self.height() * 0.6, self.width(), self.height() * 0.1), Qt.AlignCenter,
                       "No te veo la cara")
