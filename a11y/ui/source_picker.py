"""Selector de pantalla o ventana con miniaturas, al estilo de "Compartir pantalla" de Discord."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QThread, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from ..capture import CaptureSource, list_monitors, list_windows, thumbnail
from ..platform import IS_WINDOWS
from .common import bgr_to_qimage

THUMB = QSize(288, 162)


def _placeholder(text: str) -> QIcon:
    pm = QPixmap(THUMB)
    pm.fill(QColor("#232A35"))
    p = QPainter(pm)
    p.setPen(QColor("#9AA3B2"))
    p.drawText(pm.rect(), Qt.AlignCenter, text)
    p.end()
    return QIcon(pm)


class _ThumbLoader(QThread):
    loaded = Signal(str, int, QImage)  # pestaña, índice, imagen

    def __init__(self, jobs: list[tuple[str, int, CaptureSource]]):
        super().__init__()
        self.jobs = jobs
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        for tab, idx, src in self.jobs:
            if self._stop:
                return
            img = thumbnail(src, THUMB.width())
            self.loaded.emit(tab, idx, QImage() if img is None else bgr_to_qimage(img))


class SourcePicker(QDialog):
    def __init__(self, parent: QWidget | None = None, game_only: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Elegir el juego" if game_only else "Elegir qué capturar")
        self.resize(1000, 640)
        self.chosen: CaptureSource | None = None
        self._loader: _ThumbLoader | None = None
        self._sources: dict[str, list[CaptureSource]] = {}

        layout = QVBoxLayout(self)
        intro = QLabel("Elige la aplicación del juego, que tiene que estar abierta. Si no la ves, marca "
                       "«Mostrar todas las ventanas»." if game_only else
                       "Elige la pantalla completa o la ventana del juego. "
                       "Consejo: usa el juego en modo «ventana sin bordes»; "
                       "en pantalla completa exclusiva no se pueden dibujar capas encima.")
        intro.setWordWrap(True)
        intro.setProperty("role", "muted")
        layout.addWidget(intro)

        self.tabs = QTabWidget()
        self.lists: dict[str, QListWidget] = {}
        for key, label in (("windows", "Aplicaciones"), ("monitors", "Pantallas")):
            lw = QListWidget()
            lw.setViewMode(QListWidget.IconMode)
            lw.setIconSize(THUMB)
            lw.setGridSize(QSize(THUMB.width() + 24, THUMB.height() + 64))
            lw.setResizeMode(QListWidget.Adjust)
            lw.setMovement(QListWidget.Static)
            lw.setWordWrap(True)
            lw.setSpacing(6)
            lw.setAccessibleName(f"Lista de {label.lower()}")
            lw.itemDoubleClicked.connect(lambda _item: self._accept())
            lw.itemActivated.connect(lambda _item: self._accept())
            self.lists[key] = lw
            self.tabs.addTab(lw, label)
        if game_only:
            self.tabs.setTabVisible(1, False)
        layout.addWidget(self.tabs, 1)

        row = QHBoxLayout()
        refresh = QPushButton("Actualizar lista")
        refresh.clicked.connect(self.refresh)
        row.addWidget(refresh)
        self.all_check = QCheckBox("Mostrar todas las ventanas")
        self.all_check.setToolTip("También las flotantes, las ocultas por Windows y las que no tienen título")
        self.all_check.toggled.connect(lambda _on: self.refresh())
        row.addWidget(self.all_check)
        row.addStretch(1)
        buttons = QDialogButtonBox()
        ok = buttons.addButton("Usar este juego" if game_only else "Usar esta fuente", QDialogButtonBox.AcceptRole)
        ok.setProperty("role", "primary")
        buttons.addButton("Cancelar", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        layout.addLayout(row)

        if not IS_WINDOWS and not game_only:
            self.tabs.setCurrentIndex(1)
        self.refresh()

    def refresh(self) -> None:
        if self._loader:
            self._loader.stop()
            self._loader.wait(2000)
        self._sources = {"windows": list_windows(self.all_check.isChecked()), "monitors": list_monitors()}
        jobs = []
        for key, sources in self._sources.items():
            lw = self.lists[key]
            lw.clear()
            if not sources:
                msg = ("La lista de ventanas solo está disponible en Windows"
                       if key == "windows" and not IS_WINDOWS else "No se ha encontrado nada")
                item = QListWidgetItem(_placeholder(msg), "")
                item.setFlags(Qt.NoItemFlags)
                lw.addItem(item)
                continue
            for i, src in enumerate(sources):
                ph = "Minimizada" if src.minimized else "Cargando…"
                item = QListWidgetItem(_placeholder(ph), src.label)
                item.setToolTip(src.label)
                item.setData(Qt.AccessibleTextRole, src.label)
                lw.addItem(item)
                if not src.minimized:
                    jobs.append((key, i, src))
            lw.setCurrentRow(0)
        self._loader = _ThumbLoader(jobs)
        self._loader.loaded.connect(self._on_thumb)
        self._loader.start()

    def _on_thumb(self, key: str, idx: int, img: QImage) -> None:
        lw = self.lists[key]
        item = lw.item(idx)
        if item is None:
            return
        if img.isNull():
            item.setIcon(_placeholder("Sin vista previa"))
            return
        canvas = QPixmap(THUMB)
        canvas.fill(QColor("#0B0D11"))
        scaled = QPixmap.fromImage(img).scaled(THUMB, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p = QPainter(canvas)
        p.drawPixmap((THUMB.width() - scaled.width()) // 2, (THUMB.height() - scaled.height()) // 2, scaled)
        p.end()
        item.setIcon(QIcon(canvas))

    def _accept(self) -> None:
        key = "windows" if self.tabs.currentIndex() == 0 else "monitors"
        row = self.lists[key].currentRow()
        sources = self._sources.get(key, [])
        if 0 <= row < len(sources):
            self.chosen = sources[row]
            self.accept()

    def done(self, r: int) -> None:
        if self._loader:
            self._loader.stop()
            self._loader.wait(2000)
        super().done(r)
