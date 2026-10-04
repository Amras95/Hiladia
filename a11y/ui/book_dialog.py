"""Ventana del libro de traducciones: cada frase del juego con su imagen, el original y la traducción (editable)."""
from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..platform import IS_WINDOWS
from ..translate.book import TranslationBook

COL_IMG, COL_SRC, COL_TGT, COL_STATUS = range(4)
MINE_COLOR = QColor(120, 200, 140)


class BookDialog(QDialog):
    def __init__(self, book: TranslationBook, game: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.book = book
        self.setWindowTitle(f"Libro de traducciones — {game}")
        self.resize(1100, 700)
        self._filling = False

        v = QVBoxLayout(self)
        info = QLabel("Cada frase del juego que ya se ha traducido, con su imagen. Si vuelve a salir, se pone esta "
                      "traducción sin volver a traducirla. Corrige la que quieras haciendo doble clic en la traducción: "
                      "tus correcciones (en verde) mandan siempre.")
        info.setWordWrap(True)
        v.addWidget(info)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar en el original o en la traducción…")
        self.search.setAccessibleName("Buscar frases")
        self.search.textChanged.connect(self._fill)
        top.addWidget(self.search, 1)
        self.count = QLabel("")
        top.addWidget(self.count)
        v.addLayout(top)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Imagen", "Original", "Traducción", "Estado"])
        self.table.setIconSize(QSize(360, 60))
        self.table.verticalHeader().setDefaultSectionSize(64)
        self.table.verticalHeader().setVisible(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(COL_IMG, QHeaderView.Fixed)
        self.table.setColumnWidth(COL_IMG, 370)
        h.setSectionResizeMode(COL_SRC, QHeaderView.Stretch)
        h.setSectionResizeMode(COL_TGT, QHeaderView.Stretch)
        h.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeToContents)
        self.table.setWordWrap(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.itemChanged.connect(self._on_edit)
        v.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        delete = QPushButton("Borrar la frase seleccionada")
        delete.setToolTip("Se volverá a traducir la próxima vez que salga")
        delete.clicked.connect(self._delete)
        bottom.addWidget(delete)
        open_btn = QPushButton("Abrir la carpeta del libro")
        open_btn.setToolTip("El libro es un archivo de texto (original, traducción, estado, imagen separados por "
                            "tabuladores) que puedes editar o compartir")
        open_btn.clicked.connect(self._open_folder)
        bottom.addWidget(open_btn)
        bottom.addStretch(1)
        close = QPushButton("Cerrar")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        v.addLayout(bottom)
        self._fill()

    def _rows(self):
        q = self.search.text().strip().lower()
        rows = sorted(self.book.entries.values(), key=lambda e: (not e.mine, e.src.lower()))
        return [e for e in rows if not q or q in e.src.lower() or q in e.tgt.lower()]

    def _fill(self) -> None:
        self._filling = True
        rows = self._rows()
        self.table.setRowCount(len(rows))
        for r, e in enumerate(rows):
            img = QTableWidgetItem()
            path = self.book.image_path(e)
            if path is not None:
                pm = QPixmap(str(path))
                if not pm.isNull():
                    img.setIcon(pm.scaled(360, 60, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            img.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            src = QTableWidgetItem(e.src)
            src.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            src.setData(Qt.UserRole, e.src)
            tgt = QTableWidgetItem(e.tgt)
            status = QTableWidgetItem("Tuya" if e.mine else "Traductor")
            status.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if e.mine:
                tgt.setForeground(MINE_COLOR)
                status.setForeground(MINE_COLOR)
            for c, it in ((COL_IMG, img), (COL_SRC, src), (COL_TGT, tgt), (COL_STATUS, status)):
                self.table.setItem(r, c, it)
        self.count.setText(f"{len(rows)} de {len(self.book)} frases")
        self._filling = False

    def _on_edit(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != COL_TGT:
            return
        src = self.table.item(item.row(), COL_SRC).data(Qt.UserRole)
        text = item.text().strip()
        if not text:
            return
        self.book.set_mine(src, text)
        self.book.save(force=True)
        self._fill()

    def _delete(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedItems()})
        if not rows:
            return
        srcs = [self.table.item(r, COL_SRC).data(Qt.UserRole) for r in rows]
        if QMessageBox.question(self, "Libro de traducciones", f"¿Borrar {len(srcs)} frase(s) del libro?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        for s in srcs:
            self.book.remove(s)
        self.book.save(force=True)
        self._fill()

    def _open_folder(self) -> None:
        if self.book.root is None:
            return
        self.book.root.mkdir(parents=True, exist_ok=True)
        if IS_WINDOWS:
            os.startfile(str(self.book.root))
