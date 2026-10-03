"""Utilidades de interfaz: tema, icono, conversión de coordenadas e imágenes."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap

ACCENT = "#F2B544"  # el hilo dorado de Ariadna


def bgr_to_qimage(img: np.ndarray) -> QImage:
    img = np.ascontiguousarray(img)
    h, w = img.shape[:2]
    return QImage(img.data, w, h, 3 * w, QImage.Format_BGR888).copy()


def physical_to_logical(x: int, y: int, w: int, h: int) -> QRect:
    """Píxeles físicos del escritorio -> coordenadas lógicas de Qt (pantallas con escalado distinto).

    En Qt 6 cada pantalla conserva su origen nativo y escala a partir de él.
    """
    for screen in QGuiApplication.screens():
        g = screen.geometry()
        dpr = screen.devicePixelRatio()
        nx, ny = g.x(), g.y()
        nw, nh = g.width() * dpr, g.height() * dpr
        if nx <= x < nx + nw and ny <= y < ny + nh:
            return QRect(int(nx + (x - nx) / dpr), int(ny + (y - ny) / dpr),
                         max(1, int(w / dpr)), max(1, int(h / dpr)))
    return QRect(x, y, w, h)


def app_icon() -> QIcon:
    pm = QPixmap(256, 256)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#161A22"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 56, 56)
    # laberinto simplificado + hilo que lo atraviesa
    p.setPen(QPen(QColor("#5B6578"), 14, Qt.SolidLine, Qt.RoundCap))
    p.drawArc(QRectF(48, 48, 160, 160), 30 * 16, 300 * 16)
    p.drawArc(QRectF(88, 88, 80, 80), 210 * 16, 300 * 16)
    path = QPainterPath(QPointF(40, 200))
    path.cubicTo(QPointF(90, 190), QPointF(80, 120), QPointF(128, 128))
    pen = QPen(QColor(ACCENT), 16, Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.setBrush(QColor(ACCENT))
    p.drawEllipse(QPointF(128, 128), 14, 14)
    p.end()
    return QIcon(pm)


def stylesheet(font_pt: int, high_contrast: bool) -> str:
    if high_contrast:
        bg, panel, text, muted, accent, border, btn = "#000000", "#000000", "#FFFFFF", "#FFFFFF", "#FFD400", "#FFFFFF", "#000000"
        bw = 2
    else:
        bg, panel, text, muted, accent, border, btn = "#12151B", "#1B2029", "#E8EAED", "#9AA3B2", ACCENT, "#2C3340", "#232A35"
        bw = 1
    return f"""
    * {{ font-size: {font_pt}pt; }}
    QWidget {{ background: {bg}; color: {text}; }}
    QLabel {{ background: transparent; }}
    QLabel[role="muted"] {{ color: {muted}; }}
    QLabel[role="title"] {{ font-size: {font_pt + 10}pt; font-weight: 700; }}
    QLabel[role="h2"] {{ font-size: {font_pt + 3}pt; font-weight: 600; }}
    QLabel[role="badge"] {{ background: {accent}; color: #111; border-radius: 6px; padding: 2px 10px;
                           font-weight: 700; }}
    QLabel[role="badge-off"] {{ background: {border}; color: {muted}; border-radius: 6px; padding: 2px 10px; }}
    QFrame[role="card"] {{ background: {panel}; border: {bw}px solid {border}; border-radius: 12px; }}
    QFrame[role="card"][active="true"] {{ border: 2px solid {accent}; }}
    QPushButton {{ background: {btn}; border: {bw}px solid {border}; border-radius: 8px; padding: 8px 14px; }}
    QPushButton:hover {{ border-color: {accent}; }}
    QPushButton:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus,
    QCheckBox:focus, QListWidget:focus, QKeySequenceEdit:focus, QSlider:focus {{ border: 2px solid {accent}; }}
    QPushButton[role="primary"] {{ background: {accent}; color: #111; font-weight: 700; padding: 12px 20px;
                                  border: none; }}
    QPushButton[role="primary"][running="true"] {{ background: #E5484D; color: white; }}
    QPushButton:disabled {{ color: {muted}; }}
    QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QKeySequenceEdit {{ background: {btn}; border: {bw}px solid {border};
        border-radius: 6px; padding: 6px 8px; min-height: 1.4em; }}
    QComboBox QAbstractItemView {{ background: {panel}; selection-background-color: {accent}; selection-color: #111; }}
    QListWidget {{ background: {panel}; border: {bw}px solid {border}; border-radius: 8px; }}
    QListWidget::item:selected {{ background: {accent}; color: #111; border-radius: 6px; }}
    QTabWidget::pane {{ border: {bw}px solid {border}; border-radius: 8px; }}
    QTabBar::tab {{ background: {btn}; padding: 8px 16px; border-top-left-radius: 6px; border-top-right-radius: 6px; }}
    QTabBar::tab:selected {{ background: {accent}; color: #111; }}
    QScrollArea {{ border: none; }}
    QStatusBar {{ color: {muted}; }}
    """
