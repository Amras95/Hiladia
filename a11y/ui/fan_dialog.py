"""Fan-traducciones: instaladas, búsqueda en repositorios y editor para traductores."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from ..fan import FanLine, FanPack, FanStore, GameRef, PackError
from ..fan import registry
from ..glossary import Glossary
from ..translate import TranslationCache

DRAFT_ENGINES = ("claude", "llm", "deepl-ctx", "deepl", "microsoft", "google", "local")


def _ro(text: str) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


class _Search(QThread):
    done = Signal(list, list)

    def __init__(self, registries, game_id, title, qid, lang):
        super().__init__()
        self.args = (registries, game_id, title, qid, lang)

    def run(self):
        regs, game_id, title, qid, lang = self.args
        found, errors = registry.search(regs, game_id=game_id, title=title, qid=qid, target_lang=lang)
        self.done.emit(found, errors)


class _Download(QThread):
    done = Signal(list, list)

    def __init__(self, entries):
        super().__init__()
        self.entries = entries

    def run(self):
        packs, errors = [], []
        for e in self.entries:
            try:
                packs.append(registry.download(e))
            except Exception as exc:
                errors.append(f"{e.name}: {exc}")
        self.done.emit(packs, errors)


class FanDialog(QDialog):
    def __init__(self, store: FanStore, glossary: Glossary, cache: TranslationCache | None, cfg, game_id: str,
                 title: str, qid: str, process: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.store, self.glossary, self.cache, self.cfg = store, glossary, cache, cfg
        self.game_id, self.title, self.qid, self.process = game_id, title, qid, process
        self.changed = False
        self._threads: list[QThread] = []
        self.setWindowTitle("Fan-traducciones")
        self.resize(980, 680)
        v = QVBoxLayout(self)
        head = QLabel(f"Juego: <b>{title or game_id}</b>" + (f" · {process}" if process else ""))
        v.addWidget(head)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._installed_tab(), "Instaladas")
        self.tabs.addTab(self._search_tab(), "Buscar")
        self.tabs.addTab(self._editor_tab(), "Crear / editar")
        v.addWidget(self.tabs, 1)
        close = QPushButton("Cerrar")
        close.setProperty("role", "primary")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        v.addLayout(row)
        self.refresh_installed()

    # ================================================================ instaladas
    def _installed_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        info = QLabel("Las fan-traducciones activas sustituyen los textos que reconocen, por encima de cualquier "
                      "traductor. Si hay varias para el mismo juego, manda la primera de la lista.")
        info.setWordWrap(True)
        info.setProperty("role", "muted")
        v.addWidget(info)
        self.installed = QTableWidget(0, 7)
        self.installed.setHorizontalHeaderLabels(["Activa", "Nombre", "Juego", "Idiomas", "Versión", "Líneas",
                                                  "Autores"])
        self.installed.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.installed.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.installed.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.installed.verticalHeader().setVisible(False)
        self.installed.itemChanged.connect(self._on_installed_changed)
        v.addWidget(self.installed, 1)
        row = QHBoxLayout()
        for text, slot in (("Importar archivo…", self._import), ("Exportar copia…", self._export_selected),
                           ("Eliminar", self._remove)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        return w

    def refresh_installed(self) -> None:
        self._filling = True
        packs = self.store.packs()
        self.installed.setRowCount(len(packs))
        for r, p in enumerate(packs):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            chk.setCheckState(Qt.Checked if self.store.is_enabled(p.id) else Qt.Unchecked)
            chk.setData(Qt.UserRole, p.id)
            self.installed.setItem(r, 0, chk)
            here = p.game.matches(game_id=self.game_id, title=self.title, qid=self.qid, process=self.process)
            for c, text in enumerate((p.name, p.game.title + ("  ← este juego" if here else ""),
                                      f"{p.source_lang}→{p.target_lang}", p.version, str(len(p.lines)),
                                      ", ".join(p.authors)), start=1):
                self.installed.setItem(r, c, _ro(text))
        self._filling = False
        self._refresh_editor_packs()

    def _selected_pack_ids(self) -> list[str]:
        rows = sorted({i.row() for i in self.installed.selectedIndexes()})
        return [self.installed.item(r, 0).data(Qt.UserRole) for r in rows]

    def _on_installed_changed(self, item: QTableWidgetItem) -> None:
        if getattr(self, "_filling", False) or item.column() != 0:
            return
        self.store.set_enabled(item.data(Qt.UserRole), item.checkState() == Qt.Checked)
        self.changed = True

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importar fan-traducción", "", "Fan-traducción (*.json)")
        if not path:
            return
        try:
            pack = self.store.install(Path(path).read_text(encoding="utf-8"))
        except (PackError, OSError) as exc:
            QMessageBox.warning(self, "Importar", f"No se pudo importar:\n{exc}")
            return
        self.changed = True
        self.refresh_installed()
        QMessageBox.information(self, "Importar", f"Instalada «{pack.name}» ({len(pack.lines)} líneas).")

    def _export_selected(self) -> None:
        for pid in self._selected_pack_ids():
            pack = self.store.get(pid)
            if pack:
                self._save_pack_file(pack, include_source=True)

    def _remove(self) -> None:
        ids = self._selected_pack_ids()
        if ids and QMessageBox.question(self, "Eliminar", f"¿Eliminar {len(ids)} fan-traducción(es)?") \
                == QMessageBox.Yes:
            for pid in ids:
                self.store.remove(pid)
            self.changed = True
            self.refresh_installed()

    # ================================================================ buscar
    def _search_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        row = QHBoxLayout()
        self.only_mine = QCheckBox(f"Solo en mi idioma ({self.cfg.translation.target_lang})")
        self.only_mine.setChecked(True)
        row.addWidget(self.only_mine)
        row.addStretch(1)
        self.search_btn = QPushButton("Buscar fan-traducciones de este juego")
        self.search_btn.setProperty("role", "primary")
        self.search_btn.clicked.connect(self._search)
        row.addWidget(self.search_btn)
        v.addLayout(row)
        self.search_status = QLabel("")
        self.search_status.setWordWrap(True)
        v.addWidget(self.search_status)
        self.results = QListWidget()
        self.results.setAccessibleName("Fan-traducciones encontradas")
        v.addWidget(self.results, 1)
        self.install_btn = QPushButton("Instalar las marcadas")
        self.install_btn.clicked.connect(self._install_selected)
        self.install_btn.setEnabled(False)
        v.addWidget(self.install_btn)
        v.addWidget(QLabel("Repositorios (una dirección de índice por línea):"))
        self.registries = QPlainTextEdit("\n".join(self.cfg.fan.registries))
        self.registries.setMaximumHeight(80)
        self.registries.setPlaceholderText("https://raw.githubusercontent.com/<usuario>/<repo>/main/index.json")
        v.addWidget(self.registries)
        return w

    def _registry_list(self) -> list[str]:
        regs = [l.strip() for l in self.registries.toPlainText().splitlines() if l.strip()]
        if regs != self.cfg.fan.registries:
            self.cfg.fan.registries = regs
            self.changed = True
        return regs

    def _search(self) -> None:
        regs = self._registry_list()
        if not regs:
            self.search_status.setText("Añade al menos un repositorio de fan-traducciones (abajo).")
            return
        self.search_btn.setEnabled(False)
        self.search_status.setText("Buscando…")
        lang = self.cfg.translation.target_lang if self.only_mine.isChecked() else ""
        t = _Search(regs, self.game_id, self.title, self.qid, lang)
        t.done.connect(self._on_found)
        self._threads.append(t)
        t.start()

    def _on_found(self, found: list, errors: list) -> None:
        self.search_btn.setEnabled(True)
        self.results.clear()
        installed = {p.id: p.version for p in self.store.packs()}
        for e in found:
            mark = ""
            if e.id in installed:
                mark = "  [instalada]" if installed[e.id] == e.version else f"  [actualización: v{installed[e.id]} → v{e.version}]"
            item = QListWidgetItem(e.label + mark)
            item.setData(Qt.UserRole, e)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked if e.id in installed and installed[e.id] == e.version else Qt.Checked)
            self.results.addItem(item)
        msg = f"{len(found)} fan-traducción(es) encontradas." if found else "No hay fan-traducciones para este juego."
        if errors:
            msg += "\nNo se pudo consultar: " + "; ".join(errors)
        self.search_status.setText(msg)
        self.install_btn.setEnabled(bool(found))

    def _install_selected(self) -> None:
        entries = [self.results.item(i).data(Qt.UserRole) for i in range(self.results.count())
                   if self.results.item(i).checkState() == Qt.Checked]
        if not entries:
            return
        self.install_btn.setEnabled(False)
        self.search_status.setText(f"Descargando {len(entries)}…")
        t = _Download(entries)
        t.done.connect(self._on_downloaded)
        self._threads.append(t)
        t.start()

    def _on_downloaded(self, packs: list, errors: list) -> None:
        for p in packs:
            self.store.install(p.to_dict(include_source=True))
        self.changed = self.changed or bool(packs)
        self.refresh_installed()
        msg = f"Instaladas: {', '.join(p.name for p in packs)}." if packs else ""
        if errors:
            msg += "\nErrores: " + "; ".join(errors)
        self.search_status.setText(msg)
        self.install_btn.setEnabled(True)

    # ================================================================ editor
    def _editor_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        info = QLabel("Juega con la traducción activada: cada texto que aparece se guarda aquí con una traducción "
                      "automática como borrador. Corrígelos y guarda el paquete para usarlo y compartirlo.")
        info.setWordWrap(True)
        info.setProperty("role", "muted")
        v.addWidget(info)
        grid = QGridLayout()
        self.edit_pack = QComboBox()
        self.edit_pack.currentIndexChanged.connect(self._load_pack_into_editor)
        self.f_name = QLineEdit()
        self.f_name.setPlaceholderText("Traducción al español de …")
        self.f_id = QLineEdit()
        self.f_authors = QLineEdit()
        self.f_authors.setPlaceholderText("separados por comas")
        self.f_version = QLineEdit("1.0")
        self.f_license = QLineEdit("CC-BY-4.0")
        self.f_name.textChanged.connect(self._suggest_id)
        grid.addWidget(QLabel("Editar:"), 0, 0)
        grid.addWidget(self.edit_pack, 0, 1, 1, 3)
        grid.addWidget(QLabel("Nombre:"), 1, 0)
        grid.addWidget(self.f_name, 1, 1)
        grid.addWidget(QLabel("Autores:"), 1, 2)
        grid.addWidget(self.f_authors, 1, 3)
        grid.addWidget(QLabel("Identificador:"), 2, 0)
        grid.addWidget(self.f_id, 2, 1)
        vl = QHBoxLayout()
        vl.addWidget(QLabel("Versión:"))
        vl.addWidget(self.f_version)
        vl.addWidget(QLabel("Licencia:"))
        vl.addWidget(self.f_license)
        grid.addLayout(vl, 2, 2, 1, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        v.addLayout(grid)
        row = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtrar líneas…")
        self.filter.textChanged.connect(self._apply_filter)
        row.addWidget(self.filter, 1)
        load = QPushButton("Añadir las líneas vistas en el juego")
        load.clicked.connect(self._load_seen_lines)
        row.addWidget(load)
        v.addLayout(row)
        self.lines = QTableWidget(0, 3)
        self.lines.setHorizontalHeaderLabels(["Original", "Traducción", "Estado"])
        self.lines.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.lines.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.lines.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.lines.verticalHeader().setVisible(False)
        self.lines.setWordWrap(True)
        self.lines.itemChanged.connect(self._on_line_edited)
        v.addWidget(self.lines, 10)
        self.progress = QLabel("")
        v.addWidget(self.progress)
        row = QHBoxLayout()
        self.include_src = QCheckBox("Incluir el texto original (lo reconoce mejor aunque el OCR falle; "
                                     "sin él solo se guarda una huella)")
        self.include_src.setChecked(True)
        opts = QVBoxLayout()
        opts.addWidget(self.include_src)
        self.include_drafts = QCheckBox("Incluir también los borradores automáticos sin revisar")
        opts.addWidget(self.include_drafts)
        row.addLayout(opts, 1)
        exp = QPushButton("Exportar .json…")
        exp.clicked.connect(lambda: self._save_pack_file(self._build_pack(), self.include_src.isChecked()))
        row.addWidget(exp)
        save = QPushButton("Guardar y activar")
        save.setProperty("role", "primary")
        save.clicked.connect(self._save_and_install)
        row.addWidget(save)
        v.addLayout(row)
        return w

    def _refresh_editor_packs(self) -> None:
        if not hasattr(self, "edit_pack"):
            return
        current = self.edit_pack.currentData()
        self.edit_pack.blockSignals(True)
        self.edit_pack.clear()
        self.edit_pack.addItem("➕ Nueva fan-traducción para este juego", None)
        for p in self.store.packs():
            if p.game.matches(game_id=self.game_id, title=self.title, qid=self.qid, process=self.process):
                self.edit_pack.addItem(f"{p.name} (v{p.version})", p.id)
        self.edit_pack.setCurrentIndex(max(0, self.edit_pack.findData(current)))
        self.edit_pack.blockSignals(False)

    def _suggest_id(self, name: str) -> None:
        if self.f_id.isModified():
            return
        raw = unicodedata.normalize("NFKD", f"{self.title or self.game_id} {self.cfg.translation.target_lang} {name}")
        raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
        slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")
        self.f_id.setText(slug[:80] or "mi-fan-traduccion")

    def _load_pack_into_editor(self, index: int) -> None:
        self.lines.setRowCount(0)
        pid = self.edit_pack.itemData(index)
        pack = self.store.get(pid) if pid else None
        if pack is None:
            for f in (self.f_name, self.f_authors):
                f.clear()
            self.f_version.setText("1.0")
            return
        self.f_name.setText(pack.name)
        self.f_id.setText(pack.id)
        self.f_id.setModified(True)
        self.f_authors.setText(", ".join(pack.authors))
        self.f_version.setText(pack.version)
        self.f_license.setText(pack.license)
        self._add_rows([(ln.src or f"(huella {ln.key})", ln.tgt, "fan") for ln in pack.lines])

    def _existing_sources(self) -> set[str]:
        return {self.lines.item(r, 0).text() for r in range(self.lines.rowCount())}

    def _draft(self, texts: list[str]) -> dict[str, tuple[str, str]]:
        """Mejor traducción guardada en caché para cada texto, como borrador."""
        if self.cache is None:
            return {}
        out: dict[str, tuple[str, str]] = {}
        src, tgt = self.cfg.translation.source_lang, self.cfg.translation.target_lang
        for engine in DRAFT_ENGINES:
            pending = [t for t in texts if t not in out]
            if not pending:
                break
            for k, v in self.cache.get_many(engine, src, tgt, pending).items():
                out[k] = (v, f"borrador ({engine.split('-')[0]})")
        return out

    def _load_seen_lines(self) -> None:
        seen = [t for t in self.glossary.lines(self.game_id) if t not in self._existing_sources()]
        drafts = self._draft(seen)
        self._add_rows([(t, drafts.get(t, ("", ""))[0], drafts.get(t, ("", "sin traducir"))[1]) for t in seen])
        self.progress.setText(f"Añadidas {len(seen)} líneas vistas en el juego.")

    def _add_rows(self, rows: list[tuple[str, str, str]]) -> None:
        self._filling_lines = True
        start = self.lines.rowCount()
        self.lines.setRowCount(start + len(rows))
        for i, (src, tgt, state) in enumerate(rows):
            r = start + i
            self.lines.setItem(r, 0, _ro(src))
            self.lines.setItem(r, 1, QTableWidgetItem(tgt))
            st = _ro(state)
            if state.startswith("borrador") or state == "sin traducir":
                st.setForeground(QColor("#E5A93B"))
            self.lines.setItem(r, 2, st)
        self.lines.resizeRowsToContents()
        self._filling_lines = False
        self._update_progress()

    def _on_line_edited(self, item: QTableWidgetItem) -> None:
        if getattr(self, "_filling_lines", False) or item.column() != 1:
            return
        self.lines.item(item.row(), 2).setText("revisada" if item.text().strip() else "sin traducir")
        self.lines.item(item.row(), 2).setForeground(QColor("#3DBE7A"))
        self._update_progress()

    def _update_progress(self) -> None:
        total = self.lines.rowCount()
        done = sum(1 for r in range(total) if self.lines.item(r, 2).text() in ("revisada", "fan"))
        self.progress.setText(f"{done} de {total} líneas revisadas" if total else "")

    def _apply_filter(self, text: str) -> None:
        q = text.casefold()
        for r in range(self.lines.rowCount()):
            hay = (self.lines.item(r, 0).text() + " " + self.lines.item(r, 1).text()).casefold()
            self.lines.setRowHidden(r, bool(q) and q not in hay)

    def _build_pack(self) -> FanPack:
        lines = []
        for r in range(self.lines.rowCount()):
            src, tgt = self.lines.item(r, 0).text(), self.lines.item(r, 1).text().strip()
            state = self.lines.item(r, 2).text()
            if not tgt or (state.startswith("borrador") and not self.include_drafts.isChecked()):
                continue  # un borrador automático no es una fan-traducción hasta que alguien lo revise
            m = re.fullmatch(r"\(huella ([0-9a-f]+)\)", src)
            lines.append(FanLine(tgt, h=m.group(1)) if m else FanLine(tgt, src=src))
        process = [self.process] if self.process else []
        return FanPack(id=self.f_id.text().strip() or "mi-fan-traduccion",
                       name=self.f_name.text().strip() or "Mi fan-traducción",
                       game=GameRef(self.title or self.game_id, process, self.qid),
                       source_lang=self.cfg.translation.source_lang if self.cfg.translation.source_lang != "auto"
                       else "en", target_lang=self.cfg.translation.target_lang,
                       authors=[a.strip() for a in self.f_authors.text().split(",") if a.strip()],
                       version=self.f_version.text().strip() or "1.0", license=self.f_license.text().strip(),
                       lines=lines)

    def _save_and_install(self) -> None:
        try:
            pack = self.store.install(self._build_pack().to_dict(include_source=True))
        except PackError as exc:
            QMessageBox.warning(self, "Guardar", str(exc))
            return
        self.changed = True
        self.refresh_installed()
        self.progress.setText(f"Guardada y activada «{pack.name}» ({len(pack.lines)} líneas).")

    def _save_pack_file(self, pack: FanPack, include_source: bool) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Exportar fan-traducción", f"{pack.id}.json",
                                              "Fan-traducción (*.json)")
        if path:
            Path(path).write_text(pack.to_json(include_source=include_source), encoding="utf-8")

    def done(self, r: int) -> None:
        self._registry_list()
        for t in self._threads:
            t.wait(3000)
        super().done(r)
