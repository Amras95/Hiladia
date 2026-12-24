"""Diálogos de la capa 3: elegir teclas pulsándolas, editar el perfil y la guía para los ajustes del juego."""
from __future__ import annotations

import copy
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ..onehand import Profile, games, valid_chord
from ..onehand.actions import GROUPS, SPECIAL, TURNS, order_chord
from ..onehand.guide import HINTS, guide_rows
from ..onehand.keys import MODIFIERS, adjacent, from_scan, is_valid
from ..onehand.templates import ESSENTIAL, REDUCED_ROLES
from ..platform.input_remap import key_label

_BUTTONS = {Qt.LeftButton: "mouse:left", Qt.RightButton: "mouse:right", Qt.MiddleButton: "mouse:middle",
            Qt.BackButton: "mouse:x1", Qt.ForwardButton: "mouse:x2"}


def event_key(event) -> str:
    """Tecla física de un evento de Qt ("" si no se puede saber)."""
    code = event.nativeScanCode()
    return from_scan(code) if is_valid(from_scan(code)) else ""


def chord_label(chord: list[str]) -> str:
    return " + ".join(key_label(k) for k in chord) if chord else "Sin tecla: grábala"


class CaptureDialog(QDialog):
    """Espera una tecla o, si `chord`, una combinación de modificadores y una tecla (o un botón del ratón)."""

    def __init__(self, text: str, chord: bool, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Pulsa una tecla")
        self.chord_mode, self.result_keys, self._mods = chord, [], []
        v = QVBoxLayout(self)
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setMinimumSize(420, 140)
        v.addWidget(lbl)
        cancel = QPushButton("Cancelar")
        cancel.setFocusPolicy(Qt.NoFocus)
        cancel.clicked.connect(self.reject)
        v.addWidget(cancel)

    def _done(self, k: str) -> None:
        keys = order_chord([*self._mods, k]) if self.chord_mode else [k]
        if valid_chord(keys):
            self.result_keys = keys
            self.accept()

    def keyPressEvent(self, e):
        k = event_key(e)
        if not k or e.isAutoRepeat():
            return
        if self.chord_mode and k in MODIFIERS:
            if k not in self._mods:
                self._mods.append(k)
        else:
            self._done(k)

    def keyReleaseEvent(self, e):
        k = event_key(e)
        if not e.isAutoRepeat() and k in self._mods:         # un modificador solo también vale (Mayús para correr)
            self._mods.remove(k)
            self._done(k)

    def mousePressEvent(self, e):
        if e.button() in _BUTTONS:
            self._done(_BUTTONS[e.button()])


def capture(text: str, chord: bool, parent: QWidget | None) -> list[str]:
    d = CaptureDialog(text, chord, parent)
    return d.result_keys if d.exec() == QDialog.Accepted else []


class KeyWizard(QDialog):
    """Elegir las teclas sin saber nada de teclados: se pulsa la que mejor salga, y otra vez para confirmar."""

    def __init__(self, profile: Profile, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Elegir teclas")
        self.setMinimumSize(620, 360)
        self.p = copy.deepcopy(profile)
        self.chosen: dict[str, str] = {}
        self.step, self._candidate, self._last = 0, "", 0.0
        v = QVBoxLayout(self)
        self.count = QLabel()
        self.count.setProperty("role", "muted")
        self.big = QLabel()
        self.big.setProperty("role", "title")
        self.big.setWordWrap(True)
        self.info = QLabel()
        self.info.setWordWrap(True)
        for w in (self.count, self.big, self.info):
            w.setAlignment(Qt.AlignCenter)
            v.addWidget(w, 1 if w is self.big else 0)
        row = QHBoxLayout()
        for text, slot in (("Empezar de nuevo", self.restart), ("No usar esta acción", self.skip),
                           ("Cancelar", self.reject)):
            b = QPushButton(text)
            b.setFocusPolicy(Qt.NoFocus)                     # que Espacio e Intro se puedan elegir
            b.clicked.connect(slot)
            row.addWidget(b)
        v.addLayout(row)
        self._show()

    def _show(self, note: str = "") -> None:
        role = REDUCED_ROLES[self.step]
        self.count.setText(f"{self.step + 1} de {len(REDUCED_ROLES)}")
        self.big.setText(f"Pulsa la tecla que mejor te salga para:\n{self.p.action_name(role)}")
        self.info.setText(note or "Puede ser cualquiera del teclado, con la mano que quieras."
                          + ("" if self.step < ESSENTIAL else "\nEsta es opcional: puedes pulsar «No usar esta acción»."))

    def restart(self) -> None:
        self.chosen, self.step, self._candidate = {}, 0, ""
        self._show()

    def skip(self) -> None:
        self._next()

    def _next(self) -> None:
        self._candidate = ""
        self.step += 1
        if self.step < len(REDUCED_ROLES):
            self._show()
            return
        if not self.chosen:
            self.restart()
            return
        extra = {k: a for k, a in self.p.bindings.items() if a[0] not in REDUCED_ROLES and k not in self.chosen.values()}
        self.p.bindings = {k: [role, ""] for role, k in self.chosen.items()} | extra
        for a in REDUCED_ROLES[ESSENTIAL:]:                  # lo que se queda sin tecla sigue a mano en la lista
            if a in TURNS and a not in self.chosen and a not in self.p.list_items:
                self.p.list_items.append(a)
        self.accept()

    def keyPressEvent(self, e):
        k, now = event_key(e), time.monotonic()
        if e.isAutoRepeat() or not k or now - self._last < 0.3:      # temblor o tecla que se queda apretada
            return
        if not self.p.assignable(k):
            self._candidate = ""
            self._show(f"«{key_label(k)}» está reservada. Elige otra.")
        elif k in self.chosen.values():
            self._candidate = ""
            self._show(f"«{key_label(k)}» ya la has usado para otra cosa. Elige otra.")
        elif k == self._candidate:
            self.chosen[REDUCED_ROLES[self.step]] = k
            self._next()
        else:
            self._candidate = k
            near = [c for c in self.chosen.values() if adjacent(k, c)]
            warn = (f"\nEstá pegada a «{key_label(near[0])}»: si se te escapan los dedos, mejor una más lejos." if near
                    else "")
            self._show(f"«{key_label(k)}». Púlsala otra vez para confirmar, o pulsa otra para cambiar.{warn}")

    def keyReleaseEvent(self, e):
        if not e.isAutoRepeat():
            self._last = time.monotonic()


class ProfileEditor(QDialog):
    def __init__(self, profile: Profile, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Teclas de {profile.game}")
        self.resize(860, 640)
        self.p = copy.deepcopy(profile)
        v = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(self._keys_tab(), "Mis teclas")
        if self.p.groups:
            tabs.addTab(self._groups_tab(), "Grupos")
        tabs.addTab(self._game_tab(), "Teclas del juego")
        tabs.addTab(self._list_tab(), "Lista de acciones")
        tabs.addTab(self._tuning_tab(), "Movimiento y tolerancia")
        v.addWidget(tabs)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Save).setText("Guardar")
        box.button(QDialogButtonBox.Cancel).setText("Cancelar")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        v.addWidget(box)
        self._refresh()

    # ------------------------------------------------------------ pestañas
    @staticmethod
    def _table(headers: list[str]) -> QTableWidget:
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().hide()
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        return t

    @staticmethod
    def _page(help_text: str, widget: QWidget, buttons=()) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        lbl = QLabel(help_text)
        lbl.setWordWrap(True)
        v.addWidget(lbl)
        v.addWidget(widget, 1)
        row = QHBoxLayout()
        for text, slot in buttons:
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        v.addLayout(row)
        return w

    def _keys_tab(self) -> QWidget:
        self.keys = self._table(["Tecla que pulsas", "Qué hace", "Segunda capa"])
        return self._page("Qué hace cada una de tus teclas. La segunda capa se usa tras pulsar la tecla «Cambiar de capa».",
                          self.keys, [("Añadir tecla…", self._add_key), ("Cambiar tecla…", self._change_key),
                                      ("Quitar tecla", self._remove_key)])

    def _groups_tab(self) -> QWidget:
        w = QWidget()
        g = QGridLayout(w)
        self.group_names: list[QLineEdit] = []
        self.group_items: list[list[QComboBox]] = []
        for i, group in enumerate(self.p.groups):
            name = QLineEdit(group["name"])
            name.setMaxLength(40)
            name.setAccessibleName(f"Nombre del grupo {i + 1}")
            name.textEdited.connect(lambda text, i=i: self._rename_group(i, text))
            name.editingFinished.connect(self._refresh)
            g.addWidget(name, 0, i + 1)
            self.group_names.append(name)
            row = []
            for j in range(4):
                c = QComboBox()
                c.setMinimumContentsLength(10)
                c.setAccessibleName(f"Grupo {i + 1}, habilidad {j + 1}")
                c.activated.connect(lambda _n, i=i, j=j, c=c: self.p.groups[i]["items"].__setitem__(j, c.currentData()))
                g.addWidget(c, j + 1, i + 1)
                row.append(c)
            self.group_items.append(row)
        self.group_keys = [QLabel() for _ in range(4)]
        g.addWidget(QLabel("Segunda tecla"), 0, 0)
        for j, lbl in enumerate(self.group_keys):
            g.addWidget(lbl, j + 1, 0)
        g.setRowStretch(5, 1)
        return self._page("La primera pulsación abre un grupo y la segunda usa una habilidad: una cada vez. Pon en cada grupo lo que "
                          "más uses. El nombre y la tecla de cada habilidad se cambian en «Teclas del juego».", w)

    def _rename_group(self, i: int, text: str) -> None:
        self.p.groups[i]["name"] = text.strip() or f"Grupo {i + 1}"

    def _game_tab(self) -> QWidget:
        self.game = self._table(["Acción", "Tecla que usa el juego", "Pulsar una vez la deja puesta"])
        self.game.cellDoubleClicked.connect(lambda *_: self._record())
        return self._page("Comprueba que coincide con los controles del juego. Doble clic en una acción para grabar su tecla.",
                          self.game, [("Grabar tecla…", self._record), ("Cambiar nombre…", self._rename), ("Añadir combinación propia…", self._add_custom),
                                      ("Quitar combinación propia", self._remove_custom)])

    def _list_tab(self) -> QWidget:
        self.items = QListWidget()
        self.items.setDragDropMode(QAbstractItemView.InternalMove)
        return self._page("Marca lo que quieres en la lista y arrástralo para ordenarlo.", self.items)

    def _tuning_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        self.fields: dict[str, QWidget] = {}

        def combo(name, label, options):
            c = QComboBox()
            for data, text in options:
                c.addItem(text, data)
            c.setCurrentIndex(max(0, c.findData(getattr(self.p, name))))
            self.fields[name] = c
            f.addRow(label, c)

        def spin(name, label, lo, hi, step, suffix):
            s = QSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setSuffix(suffix)
            s.setValue(getattr(self.p, name))
            self.fields[name] = s
            f.addRow(label, s)

        def check(name, label):
            c = QCheckBox(label)
            c.setChecked(getattr(self.p, name))
            self.fields[name] = c
            f.addRow(c)

        combo("advance", "Avanzar:", [("step", "Un tramo corto (solo juegos de un jugador)"),
                                      ("auto", "Seguido, hasta otra pulsación")])
        spin("step_ms", "Duración del tramo:", 100, 3000, 100, " ms")
        combo("turn_mode", "Girar la cámara:", [("step", "Un paso por pulsación"), ("hold", "Mientras mantengo la tecla")])
        spin("turn_px", "Tamaño del paso:", 10, 3000, 25, "")
        spin("turn_speed", "Velocidad al mantener:", 50, 5000, 50, "")
        combo("turn_method", "Cómo gira el juego:", [
            ("mouse", "Moviendo el ratón"), ("mouse_right", "Moviendo el ratón con el botón derecho"),
            ("keys", "Con sus propias teclas de girar")])
        check("hold_extends", "Mantener la tecla sigue andando o girando hasta soltarla")
        check("steer_walking", "Al ir hacia delante, «izquierda» y «derecha» giran la cámara")
        check("any_key_stops", "Cualquier tecla para al personaje cuando anda solo")
        check("turn_without_stop", "Girar sin pararse cuando anda seguido")
        spin("repeat_ms", "Ignorar la misma tecla repetida antes de:", 0, 2000, 50, " ms")
        spin("min_press_ms", "Ignorar roces de menos de:", 0, 1000, 10, " ms")
        check("ignore_neighbors", "Que las teclas sin usar no hagan nada")
        combo("layer_mode", "Tecla de capa:", [("oneshot", "Pulsar y soltar"), ("hold", "Mantener")])
        spin("scan_ms", "La lista avanza sola cada (0 = no):", 0, 10000, 250, " ms")
        check("tap_only", "Mantener una tecla hace lo mismo que tocarla")
        check("directions", "Un toque anda en una dirección y otro para")
        if games.has_menus(self.p):
            check("auto_menu", "Poner y quitar solo el modo menú al ver los menús del juego")
        check("list_keep_open", "Dejar la lista abierta después de usar una acción")
        if self.p.groups:
            check("group_keep_open", "Dejar el grupo abierto después de usar una habilidad")
        check("chat_pause", "Pausar al pulsar Intro, para escribir en el chat")
        self.pause_btn = QPushButton()
        self.pause_btn.clicked.connect(lambda: self._reserved("pause_key", "pausar"))
        self.stop_btn = QPushButton()
        self.stop_btn.clicked.connect(lambda: self._reserved("emergency_key", "la parada de emergencia"))
        f.addRow("Tecla de pausa:", self.pause_btn)
        f.addRow("Parada de emergencia (mantener):", self.stop_btn)
        return w

    # ------------------------------------------------------------- pintar
    def _action_combo(self, k: str, layer: int) -> QComboBox:
        c = QComboBox()
        c.addItem("—", "")
        for a in [a for a in [*SPECIAL, *GROUPS] if a != "close" and self.p.known(a)] + list(self.p.actions):
            c.addItem(self.p.action_name(a), a)
        c.setCurrentIndex(max(0, c.findData(self.p.bindings[k][layer])))
        c.setAccessibleName(f"{'Segunda capa' if layer else 'Qué hace'}: {key_label(k)}")
        c.activated.connect(lambda _i: self._set_action(k, layer, c.currentData()))
        return c

    def _refresh(self) -> None:
        self.keys.setRowCount(0)
        for r, k in enumerate(self.p.bindings):
            self.keys.insertRow(r)
            it = QTableWidgetItem(key_label(k))
            it.setData(Qt.UserRole, k)
            self.keys.setItem(r, 0, it)
            for layer in (0, 1):
                self.keys.setCellWidget(r, layer + 1, self._action_combo(k, layer))
            self.keys.setRowHeight(r, max(40, self.keys.cellWidget(r, 1).sizeHint().height() + 4))
        self.game.setRowCount(0)
        for r, (aid, a) in enumerate(self.p.actions.items()):
            self.game.insertRow(r)
            it = QTableWidgetItem(a.name)
            it.setData(Qt.UserRole, aid)
            self.game.setItem(r, 0, it)
            self.game.setItem(r, 1, QTableWidgetItem(chord_label(a.chord)))
            c = QCheckBox()
            c.setAccessibleName(f"{a.name}: pulsar una vez la deja puesta")
            c.setChecked(a.toggle)
            c.toggled.connect(lambda on, a=a: setattr(a, "toggle", on))
            self.game.setCellWidget(r, 2, c)
        for i, row in enumerate(self.group_items if self.p.groups else []):
            for j, c in enumerate(row):
                c.clear()
                c.addItem("—", "")
                for aid, a in self.p.actions.items():
                    c.addItem(a.name, aid)
                c.setCurrentIndex(max(0, c.findData(self.p.groups[i]["items"][j])))
                k = self.p.key_for(GROUPS[j])
                self.group_keys[j].setText(f"[{key_label(k)}]" if k else "(sin tecla)")
        chosen = self._chosen_items() if self.items.count() else self.p.list_items
        self.items.clear()
        for a in [*chosen, *[a for a in [*self.p.actions, "advance", *TURNS, "menu_mode"] if a not in chosen]]:
            if not self.p.known(a):
                continue
            it = QListWidgetItem(self.p.action_name(a))
            it.setData(Qt.UserRole, a)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if a in chosen else Qt.Unchecked)
            self.items.addItem(it)
        self.pause_btn.setText(key_label(self.p.pause_key))
        self.stop_btn.setText(f"{key_label(self.p.emergency_key)}, {self.p.emergency_ms / 1000:g} s")

    def _chosen_items(self) -> list[str]:
        rows = [self.items.item(i) for i in range(self.items.count())]
        return [it.data(Qt.UserRole) for it in rows if it.checkState() == Qt.Checked]

    @staticmethod
    def _selected(table: QTableWidget) -> str:
        it = table.item(table.currentRow(), 0) if table.currentRow() >= 0 else None
        return it.data(Qt.UserRole) if it else ""

    # ------------------------------------------------------------- acciones
    def _set_action(self, k: str, layer: int, action: str) -> None:
        both = self.p.bindings[k]
        self.p.assign(k, action, layer)
        self.p.bindings.setdefault(k, both if any(both) else ["", ""])
        self._refresh()

    def _ask_free_key(self, text: str) -> str:
        got = capture(text, False, self)
        if not got:
            return ""
        if not self.p.assignable(got[0]) or got[0] in self.p.bindings:
            QMessageBox.information(self, "Tecla ocupada", f"«{key_label(got[0])}» ya se usa o está reservada.")
            return ""
        return got[0]

    def _add_key(self) -> None:
        k = self._ask_free_key("Pulsa la tecla o el botón que quieres añadir.")
        if k:
            self.p.bindings[k] = ["", ""]
            self._refresh()
            self.keys.selectRow(self.keys.rowCount() - 1)

    def _change_key(self) -> None:
        old = self._selected(self.keys)
        k = self._ask_free_key(f"Pulsa la tecla que sustituye a «{key_label(old)}».") if old else ""
        if k:
            self.p.bindings = {(k if b == old else b): a for b, a in self.p.bindings.items()}
            self._refresh()

    def _remove_key(self) -> None:
        self.p.bindings.pop(self._selected(self.keys), None)
        self._refresh()

    def _record(self) -> None:
        aid = self._selected(self.game)
        if not aid:
            return
        got = capture(f"Pulsa la tecla que usa el juego para «{self.p.actions[aid].name}».\n"
                      "Puede llevar Ctrl, Alt o Mayús, o ser un botón del ratón.", True, self)
        if got:
            self.p.actions[aid].chord = got
            self._refresh()

    def _rename(self) -> None:
        aid = self._selected(self.game)
        if not aid:
            return
        name, ok = QInputDialog.getText(self, "Cambiar nombre", "¿Cómo se llama en el juego?", text=self.p.actions[aid].name)
        if ok and name.strip():
            self.p.actions[aid].name = name.strip()[:60]
            self._refresh()

    def _add_custom(self) -> None:
        name, ok = QInputDialog.getText(self, "Combinación propia", "¿Cómo se llama? (por ejemplo, Curar)")
        if not ok or not name.strip():
            return
        got = capture(f"Pulsa la combinación del juego para «{name.strip()}», por ejemplo Ctrl + 3.\n"
                      "Es una sola tecla con sus modificadores: no se pueden encadenar varias.", True, self)
        if got:
            self.p.add_custom(name, got)
            self._refresh()
            self.game.selectRow(self.game.rowCount() - 1)

    def _remove_custom(self) -> None:
        aid = self._selected(self.game)
        if aid.startswith("custom"):
            del self.p.actions[aid]
            for acts in self.p.bindings.values():
                acts[:] = ["" if a == aid else a for a in acts]
            for g in self.p.groups:
                g["items"] = ["" if a == aid else a for a in g["items"]]
            self._refresh()

    def _reserved(self, field: str, what: str) -> None:
        got = capture(f"Pulsa la tecla para {what}.", False, self)
        if not got:
            return
        other = self.p.pause_key if field == "emergency_key" else self.p.emergency_key
        if got[0].startswith("mouse:") or got[0] in self.p.bindings or got[0] == other or got[0] in MODIFIERS:
            QMessageBox.information(self, "Tecla ocupada", f"«{key_label(got[0])}» ya se usa o no vale para esto.")
            return
        setattr(self.p, field, got[0])
        self._refresh()

    def _save(self) -> None:
        for name, w in self.fields.items():
            setattr(self.p, name, w.currentData() if isinstance(w, QComboBox)
                    else w.value() if isinstance(w, QSpinBox) else w.isChecked())
        self.p.list_items = self._chosen_items()
        self.p.validate()
        if not self.p.bindings:
            QMessageBox.information(self, "Sin teclas", "Asigna al menos una tecla antes de guardar.")
            return
        self.accept()


class GuideDialog(QDialog):
    """Sin riesgo: qué tecla poner a cada acción en los ajustes del propio juego."""

    def __init__(self, profile: Profile, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Guía para {profile.game}")
        self.resize(640, 680)
        v = QVBoxLayout(self)
        intro = QLabel("Abre los ajustes de controles del juego y cambia estas teclas. Marca cada una cuando la tengas. "
                       "Hiladia no toca nada.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.list = QListWidget()
        rows = guide_rows(profile, key_label)
        for r in [*[r for r in rows if r.key], *[r for r in rows if not r.key]]:
            it = QListWidgetItem(f"{r.text}  →  {r.key}" if r.key else f"{r.text}  →  sin sitio cómodo en tus teclas")
            it.setData(Qt.UserRole, r.action)
            if r.key:
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Checked if r.done else Qt.Unchecked)
            self.list.addItem(it)
        v.addWidget(self.list, 1)
        hints = QLabel("<b>Busca también estas ayudas en el juego:</b><br>" + "<br>".join("• " + h for h in HINTS))
        hints.setWordWrap(True)
        v.addWidget(hints)
        box = QDialogButtonBox(QDialogButtonBox.Close)
        box.button(QDialogButtonBox.Close).setText("Cerrar")
        box.rejected.connect(self.accept)
        v.addWidget(box)

    def done_actions(self) -> list[str]:
        its = [self.list.item(i) for i in range(self.list.count())]
        return [i.data(Qt.UserRole) for i in its if i.flags() & Qt.ItemIsUserCheckable and i.checkState() == Qt.Checked]
