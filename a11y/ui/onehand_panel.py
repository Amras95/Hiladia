"""Panel de la capa 3 sobre el juego: qué hace cada tecla, en qué estado está la capa y la lista de acciones."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ..onehand import Profile
from ..onehand.actions import GROUPS, MENU_KEYS
from ..onehand.engine import Snapshot
from ..platform import IS_WINDOWS, win32
from ..platform.input_remap import key_label
from .common import ACCENT

STATES = {"active": "ACTIVA", "paused": "EN PAUSA", "chat": "EN PAUSA (escribiendo)", "waiting": "ESPERANDO AL JUEGO",
          "stopped": "DETENIDA"}
_BASE = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus


def panel_html(p: Profile, s: Snapshot, compact: bool = False) -> str:
    """El estado va siempre con palabras, no solo con color."""
    title = f"<b style='color:{ACCENT}'>Hiladia · {STATES.get(s.state, s.state)}</b>"
    if s.walking:
        title += " · <b>▶ ANDANDO</b>"
    if s.menu:
        title += " · <b>☰ MODO MENÚ</b>"
    if s.list_open:
        rows = []
        for i, a in enumerate([*p.list_items, "close"]):
            name = escape(p.action_name(a))
            rows.append(f"<div style='font-size:20pt; font-weight:700; color:{ACCENT}'>▶ {name}</div>"
                        if i == s.list_index else f"<div style='font-size:16pt'>&nbsp;&nbsp;&nbsp;{name}</div>")
        return title + "".join(rows)
    if s.group:                                              # se ve también con el panel recogido: hace falta para elegir
        g = p.groups[s.group - 1]
        rows = [f"<tr><td><b>[{escape(key_label(p.key_for(gk)))}]</b>&nbsp;</td><td>{escape(p.action_name(a))}</td></tr>"
                for gk, a in zip(GROUPS, g["items"]) if a and p.key_for(gk)]
        out = f"<br>Cerrar: {escape(key_label(p.key_for('list')))}" if p.key_for("list") else ""
        return (f"{title}<div style='font-size:20pt; font-weight:700; color:{ACCENT}'>{escape(g['name'])}</div>"
                f"<table style='font-size:16pt'>{''.join(rows)}</table>{out}")
    if compact:
        return title
    if s.toggled:
        title += "<br>Puesto: " + escape(", ".join(p.action_name(a) for a in s.toggled))
    def shown(a: str) -> str:
        return MENU_KEYS.get(a, a) if s.menu else a

    rows = [f"<tr><td><b>[{escape(key_label(k))}]</b>&nbsp;</td><td>{escape(p.action_name(shown(acts[s.layer])))}</td></tr>"
            for k, acts in p.bindings.items() if acts[s.layer]]
    layer = "<br>Cada toque mueve un paso. Para andar, quita el modo menú." if s.menu else ""
    layer += "<br>Segunda capa" if s.layer else ""
    help_ = (f"<br>Pausa: {escape(key_label(p.pause_key))} · Parar todo: mantén {escape(key_label(p.emergency_key))} "
             f"{p.emergency_ms / 1000:g} s")
    return f"{title}{layer}<table>{''.join(rows)}</table><span style='font-size:9pt'>{help_}</span>"


class OneHandPanel(QWidget):
    moved = Signal(list)

    def __init__(self, profile: Profile, pos: list[int] | None = None, compact: bool = False, font_pt: int = 12):
        super().__init__(None, _BASE | Qt.WindowTransparentForInput)
        self.profile, self.compact = profile, compact
        self.snap = Snapshot(state="waiting")
        self._drag: QPoint | None = None
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Hiladia · Juego a una mano")
        self.text = QLabel(self)
        self.text.setTextFormat(Qt.RichText)
        self.text.setStyleSheet(f"background: rgba(14,17,22,215); color: #fff; border: 1px solid {ACCENT}; "
                                f"border-radius: 10px; padding: 8px 12px; font-size: {font_pt}pt;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.text)
        self._top = QTimer(self, interval=500, timeout=self._keep_on_top)
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.move(*(pos if pos and len(pos) == 2 else (area.x() + 24, area.y() + area.height() // 3)))
        if not any(sc.geometry().contains(self.pos()) for sc in QGuiApplication.screens()):
            self.move(area.x() + 24, area.y() + 24)      # la pantalla en la que estaba ya no existe
        self.update_state(self.snap)

    def update_state(self, snap: Snapshot) -> None:
        self.snap = snap
        self.text.setText(panel_html(self.profile, snap, self.compact))
        self.adjustSize()

    def set_compact(self, on: bool) -> None:
        self.compact = on
        self.update_state(self.snap)

    def set_movable(self, on: bool) -> None:
        visible = self.isVisible()
        self.setWindowFlags(_BASE if on else _BASE | Qt.WindowTransparentForInput)
        self.setCursor(Qt.SizeAllCursor if on else Qt.ArrowCursor)
        if visible:
            self.show()

    def showEvent(self, event):
        super().showEvent(event)
        self._top.start()
        if IS_WINDOWS:
            win32.make_noactivate(int(self.winId()))
            win32.exclude_from_capture(int(self.winId()))    # que la traducción no lea este panel

    def hideEvent(self, event):
        self._top.stop()
        super().hideEvent(event)

    def _keep_on_top(self) -> None:
        win32.force_topmost(int(self.winId()))

    def mousePressEvent(self, e):
        self._drag = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e):
        if self._drag is not None:
            self._drag = None
            self.moved.emit([self.x(), self.y()])
