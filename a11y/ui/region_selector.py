"""Selector de zona: congela la imagen de la fuente y deja marcar un rectángulo."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..platform import IS_WINDOWS, win32
from .common import ACCENT, physical_to_logical


class RegionSelector(QWidget):
    selected = Signal(list)   # [x, y, w, h] relativos 0..1
    cancelled = Signal()

    def __init__(self, image: QImage, source_rect: tuple[int, int, int, int], current: list[float] | None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle("Elegir zona con texto")
        self.setAccessibleName("Selector de zona. Arrastra para marcar, Intro para confirmar, Escape para cancelar")
        self.image = image
        self.source_rect = source_rect
        self._start: QPoint | None = None
        self._rect: QRect | None = None
        self._initial = current
        self.setGeometry(physical_to_logical(*source_rect))
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def showEvent(self, e):
        super().showEvent(e)
        if IS_WINDOWS:
            QTimer.singleShot(0, lambda: win32.set_window_rect(int(self.winId()), *self.source_rect))
        if self._initial and self._rect is None:
            x, y, w, h = self._initial
            QTimer.singleShot(50, lambda: self._set_rel(x, y, w, h))
        self.activateWindow()
        self.raise_()
        self.setFocus()

    def _set_rel(self, x, y, w, h):
        self._rect = QRect(int(x * self.width()), int(y * self.height()), int(w * self.width()), int(h * self.height()))
        self.update()

    # ---------------------------------------------------------------- input
    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:  # clic derecho = toda la imagen
            self.selected.emit([0.0, 0.0, 1.0, 1.0])
            self.close()
            return
        self._start = e.position().toPoint()
        self._rect = QRect(self._start, self._start)
        self.update()

    def mouseMoveEvent(self, e):
        if self._start is not None:
            self._rect = QRect(self._start, e.position().toPoint()).normalized()
            self.update()

    def mouseReleaseEvent(self, e):
        if self._start is None:
            return
        self._start = None
        if self._rect and self._rect.width() > 12 and self._rect.height() > 12:
            self._confirm()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.cancelled.emit()
            self.close()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and self._rect:
            self._confirm()

    def _confirm(self):
        r = self._rect.intersected(self.rect())
        W, H = float(self.width()), float(self.height())
        self.selected.emit([r.x() / W, r.y() / H, r.width() / W, r.height() / H])
        self.close()

    # ---------------------------------------------------------------- paint
    def paintEvent(self, _e):
        p = QPainter(self)
        p.drawImage(self.rect(), self.image)
        p.fillRect(self.rect(), QColor(0, 0, 0, 140))
        if self._rect:
            src = QRect(int(self._rect.x() * self.image.width() / self.width()),
                        int(self._rect.y() * self.image.height() / self.height()),
                        int(self._rect.width() * self.image.width() / self.width()),
                        int(self._rect.height() * self.image.height() / self.height()))
            p.drawImage(self._rect, self.image, src)
            p.setPen(QPen(QColor(ACCENT), 3))
            p.drawRect(self._rect)
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        p.setFont(font)
        banner = QRect(0, 24, self.width(), 90)
        p.fillRect(banner.adjusted(self.width() // 6, 0, -self.width() // 6, 0), QColor(0, 0, 0, 200))
        p.setPen(QColor("white"))
        p.drawText(banner, Qt.AlignCenter,
                   "Arrastra para marcar la zona donde aparece el texto\n"
                   "Intro: confirmar · Esc: cancelar · Clic derecho: usar toda la imagen")
        p.end()
