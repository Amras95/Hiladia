"""Glosario del juego: términos que no se traducen (o que se traducen siempre igual)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..glossary import Glossary

STATUS_LABEL = {"manual": "Tuyo", "web": "De internet", "learned": "Aprendido", "candidate": "Candidato", "ignored": "No es un término"}
KEEP_HINT = "(igual que el original)"


class GlossaryDialog(QDialog):
    def __init__(self, glossary: Glossary, game: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.glossary = glossary
        self.game = game
        self.setWindowTitle("Glosario del juego")
        self.resize(820, 600)
        self._filling = False

        v = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Juego:"))
        self.game_combo = QComboBox()
        self.game_combo.setEditable(True)
        self.game_combo.setAccessibleName("Juego cuyo glosario se edita")
        for g in dict.fromkeys([game, *glossary.games()]):
            self.game_combo.addItem(g)
        self.game_combo.setCurrentText(game)
        self.game_combo.currentTextChanged.connect(self._on_game)
        top.addWidget(self.game_combo, 1)
        v.addLayout(top)

        info = QLabel("Los nombres y conceptos propios del juego (personajes, lugares, «Somnium»…) no se "
                      "traducen. La app los aprende sola cuando se repiten en varias frases; aquí puedes "
                      "corregirla, añadir los tuyos o fijar cómo debe traducirse un término.")
        info.setWordWrap(True)
        info.setProperty("role", "muted")
        v.addWidget(info)

        self.web_label = QLabel("")
        self.web_label.setProperty("role", "muted")
        self.web_label.setWordWrap(True)
        winfo = glossary.web_info(game)
        if winfo:
            self.web_label.setText(f"Datos de internet: «{winfo.get('label') or winfo.get('query', '')}», "
                                   f"{winfo.get('count', 0)} nombres.")
        v.addWidget(self.web_label)

        self.show_candidates = QCheckBox("Mostrar candidatos (vistos, pero aún sin pruebas suficientes)")
        self.show_candidates.toggled.connect(self.refresh)
        v.addWidget(self.show_candidates)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Término", "Se muestra como", "Estado", "Apariciones"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.setAccessibleName("Términos del glosario")
        self.table.itemChanged.connect(self._on_item_changed)
        v.addWidget(self.table, 1)

        row = QHBoxLayout()
        for text, slot, tip in (
            ("Añadir término…", self._add, "Añade un nombre o concepto que no debe traducirse"),
            ("Proteger", lambda: self._set_status("manual"), "No traducir los términos seleccionados"),
            ("No es un término", lambda: self._set_status("ignored"),
             "Traducir normalmente y no volver a aprenderlo"),
            ("Eliminar", self._delete, "Borrar del glosario (podría volver a aprenderse)"),
            ("Buscar en internet…", self._web, "Descarga nombres de personajes, lugares y conceptos del juego "
                                               "(Wikidata y el wiki del juego en Fandom)"),
            ("Olvidar lo aprendido", self._forget, "Borra lo que la app aprendió sola en este juego "
                                                   "(lo que añadiste o corregiste tú se conserva)"),
        ):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)

        row2 = QHBoxLayout()
        for text, slot in (("Importar…", self._import), ("Exportar…", self._export)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row2.addWidget(b)
        row2.addStretch(1)
        close = QPushButton("Cerrar")
        close.setProperty("role", "primary")
        close.clicked.connect(self.accept)
        row2.addWidget(close)
        v.addLayout(row2)
        self.refresh()

    # ------------------------------------------------------------------ data
    def _on_game(self, text: str) -> None:
        self.game = text.strip() or self.game
        self.refresh()

    def refresh(self) -> None:
        self._filling = True
        entries = self.glossary.entries(self.game, include_candidates=self.show_candidates.isChecked())
        self.table.setRowCount(len(entries))
        for r, t in enumerate(entries):
            term = QTableWidgetItem(t.term)
            term.setFlags(term.flags() & ~Qt.ItemIsEditable)
            shown = QTableWidgetItem(t.translation or KEEP_HINT)
            shown.setToolTip("Doble clic para fijar una traducción. Vacío = se deja igual que el original.")
            if not t.translation:
                shown.setForeground(QColor("#9AA3B2"))
            status = QTableWidgetItem(STATUS_LABEL.get(t.status, t.status))
            status.setFlags(status.flags() & ~Qt.ItemIsEditable)
            hits = QTableWidgetItem(str(t.hits))
            hits.setFlags(hits.flags() & ~Qt.ItemIsEditable)
            hits.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            for c, item in enumerate((term, shown, status, hits)):
                self.table.setItem(r, c, item)
        self.table.setSortingEnabled(False)
        self._filling = False

    def _selected_terms(self) -> list[str]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.table.item(r, 0).text() for r in rows if self.table.item(r, 0)]

    # --------------------------------------------------------------- actions
    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != 1:
            return
        term = self.table.item(item.row(), 0).text()
        text = item.text().strip()
        self.glossary.set_term(self.game, term, "" if text == KEEP_HINT else text, status="manual")
        self.refresh()

    def _add(self) -> None:
        term, ok = QInputDialog.getText(self, "Añadir término", "Nombre o concepto tal como aparece en el juego:")
        if not ok or not term.strip():
            return
        shown, ok = QInputDialog.getText(self, "Añadir término",
                                         "¿Cómo quieres verlo? (déjalo vacío para no traducirlo):")
        if not ok:
            return
        self.glossary.set_term(self.game, term, shown, status="manual")
        self.refresh()

    def _set_status(self, status: str) -> None:
        for term in self._selected_terms():
            self.glossary.set_status(self.game, term, status)
        self.refresh()

    def _delete(self) -> None:
        for term in self._selected_terms():
            self.glossary.delete(self.game, term)
        self.refresh()

    def _web(self) -> None:
        main = self.parent()
        default = main.game_title() if hasattr(main, "game_title") else self.game
        title, ok = QInputDialog.getText(self, "Buscar en internet", "Nombre del juego:", text=default)
        if not ok or not title.strip() or not hasattr(main, "lookup_game"):
            return
        self.web_label.setText(f"Buscando «{title.strip()}»… (se actualizará al terminar)")
        main.lookup_finished.connect(self._web_done)
        main.lookup_game(force=True, title=title.strip())

    def _web_done(self, game: str) -> None:
        info = self.glossary.web_info(game) or {}
        self.web_label.setText(f"Última búsqueda: «{info.get('label') or info.get('query', '')}», "
                               f"{info.get('count', 0)} nombres.")
        self.refresh()

    def _forget(self) -> None:
        if QMessageBox.question(self, "Olvidar lo aprendido",
                                f"¿Borrar los términos aprendidos automáticamente en «{self.game}»?\n"
                                "Lo que añadiste o corregiste tú se conserva.") == QMessageBox.Yes:
            self.glossary.forget_learned(self.game)
            self.refresh()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Exportar glosario", f"{self.game}.glossary.json",
                                              "Glosario (*.json)")
        if path:
            Path(path).write_text(self.glossary.export_json(self.game), encoding="utf-8")

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar glosario", "", "Glosario (*.json)")
        if not path:
            return
        try:
            n = self.glossary.import_json(self.game, Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.warning(self, "Importar glosario", f"No se pudo leer el archivo:\n{exc}")
            return
        QMessageBox.information(self, "Importar glosario", f"Se han importado {n} términos.")
        self.refresh()
