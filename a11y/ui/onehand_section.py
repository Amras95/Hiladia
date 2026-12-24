"""Capa 3 en la ventana principal: elegir juego, plantilla y vía, y activar o parar."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QSlider)

from ..config import AppConfig, app_data_dir
from ..glossary import game_id_for
from ..onehand import Profile, ProfileStore, TEMPLATES, anticheat, build, games
from ..onehand.templates import MODES
from ..platform import input_remap, win32
from ..platform.input_remap import RemapProcess, key_label
from .onehand_dialogs import GuideDialog, KeyWizard, ProfileEditor
from .onehand_panel import STATES, OneHandPanel
from .source_picker import SourcePicker

log = logging.getLogger(__name__)
ENDINGS = {
    "emergency": "Parada de emergencia: la capa está desactivada y el teclado vuelve a ser el normal.",
    "closed": "Desactivada. El teclado es el normal.",
    "game_closed": "El juego se ha cerrado: la capa se ha desactivado.",
    "crashed": "Algo ha fallado y la capa se ha desactivado. El teclado es el normal.",
    "no_heartbeat": "Hiladia ha tardado en responder y la capa se ha desactivado por seguridad.",
    "hook_lost": "Windows ha dejado de avisar de las teclas y la capa se ha desactivado. Vuelve a activarla.",
    "no_hook": "Windows no ha dejado activar la capa.",
}


_GAME = Qt.UserRole + 1             # nombre con el que se guarda el perfil; en pantalla se ve el título


class GameCombo(QComboBox):
    """Vuelve a buscar los juegos abiertos cada vez que se despliega."""
    opening = Signal()

    def showPopup(self):
        self.opening.emit()
        super().showPopup()


def game_text(title: str, game: str) -> str:
    """El título es lo que se reconoce: el archivo del programa puede llamarse de cualquier manera."""
    title = " ".join(title.split())
    title = title if len(title) <= 60 else title[:59] + "…"
    return title if title.lower() == game.lower() else f"{title} ({game})"


@dataclass(frozen=True)
class Check:
    allowed: bool
    reason: str = ""
    online: str = ""


def check_game(pid: int, process: str) -> Check:
    """¿Se puede reasignar en este juego? Ante la duda, no."""
    path, names = input_remap.process_path(pid), input_remap.running_processes()
    folder = anticheat.scan_folder(anticheat.game_root(path)) if path else None
    if folder is None or names is None:
        return Check(False, "No se ha podido comprobar si este juego lleva un antitrampas. Puedes usar la guía.")
    found = sorted({*folder, *anticheat.match_names(names)})
    if found:
        return Check(False, f"Se ha detectado un antitrampas ({', '.join(found)}). Para no poner en riesgo la cuenta, "
                            "aquí solo se puede usar la guía.")
    if input_remap.can_send_to(pid) is not True:
        return Check(False, "Windows no deja enviar teclas a este juego, normalmente porque se ha abierto como "
                            "administrador. Ábrelo sin esos permisos o usa la guía.")
    return Check(True, online=anticheat.online_game(process))


class OneHandSection(QFrame):
    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg = cfg
        self.store = ProfileStore(app_data_dir() / "onehand")
        self.profile: Profile | None = None
        self.process: RemapProcess | None = None
        self.panel: OneHandPanel | None = None
        self._picked: win32.WindowInfo | None = None   # la elegida a mano: puede no salir en la lista normal
        self.other_layer = ""                          # aviso si la capa 4 está activa: las dos a la vez se estorban
        self._pid = 0
        self._ticks = 0
        self._count = (0, 0)                           # pulsaciones recibidas y enviadas
        self._state = ""
        self._other = ""                               # programa que está delante en lugar del juego
        self._timer = QTimer(self, interval=100, timeout=self._poll)
        self.setProperty("role", "card")
        self._build()
        self.refresh_games()

    # ------------------------------------------------------------- interfaz
    def _build(self) -> None:
        self._labels: dict[QComboBox, QLabel] = {}
        g = QGridLayout(self)
        g.setContentsMargins(18, 16, 18, 16)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)
        g.setColumnStretch(1, 1)

        def combo(row, text, options=(), cls=QComboBox):
            c = cls()
            for data, name in options:
                c.addItem(name, data)
            c.setAccessibleName(text.rstrip(":"))
            c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)   # que un texto largo no ensanche la ventana
            c.setMinimumContentsLength(18)
            lbl = QLabel(text)
            lbl.setBuddy(c)
            self._labels[c] = lbl
            g.addWidget(lbl, row, 0)
            g.addWidget(c, row, 1, 1, 1 if row == 0 else 2)     # la primera fila lleva un botón al lado
            return c

        self.game_combo = combo(0, "Juego:", cls=GameCombo)
        self.game_combo.opening.connect(self.refresh_games)
        self.refresh_btn = QPushButton("Elegir aplicación abierta…")
        g.addWidget(self.refresh_btn, 0, 2)
        self.template_combo = combo(1, "Plantilla:", TEMPLATES.items())
        self.hand_combo = combo(2, "Mano:", [("left", "Izquierda"), ("right", "Derecha")])
        self.mode_combo = combo(3, "Forma de jugar:", MODES.items())
        self.route_combo = combo(4, "Cómo llega al juego:", [
            ("guide", "Guía: cambio yo las teclas en los ajustes del juego (sin riesgo)"),
            ("remap", "Reasignar: Hiladia cambia las teclas mientras juego")])
        self.single_check = QCheckBox("Un toque avanza un tramo corto y se para solo (solo si juego sin otras personas)")
        g.addWidget(self.single_check, 5, 0, 1, 3)
        row = QHBoxLayout()
        self.wizard_btn = QPushButton("Elegir teclas pulsándolas…")
        self.edit_btn = QPushButton("Editar todo…")
        self.guide_btn = QPushButton("Ver guía…")
        self.reset_btn = QPushButton("Volver a la plantilla")
        for b in (self.wizard_btn, self.edit_btn, self.reset_btn, self.guide_btn):
            row.addWidget(b)
        g.addLayout(row, 6, 0, 1, 3)
        self.start_btn = QPushButton()
        self.start_btn.setProperty("role", "primary")
        g.addWidget(self.start_btn, 7, 0, 1, 3)
        row = QHBoxLayout()
        self.panel_check = QCheckBox("Mostrar las teclas en pantalla")
        self.panel_check.setChecked(self.cfg.onehand.show_panel)
        self.move_check = QCheckBox("Mover el panel")
        self.turn_btn = QPushButton("Probar un giro")
        for w in (self.panel_check, self.move_check, self.turn_btn):
            row.addWidget(w)
        g.addLayout(row, 8, 0, 1, 3)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Estado del juego a una mano")
        g.addWidget(self.status, 10, 0, 1, 3)
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(3, 50)                           # cientos de píxeles por segundo
        self.speed.setPageStep(5)
        self.speed.setAccessibleName("Velocidad de giro de la cámara")
        lbl = QLabel("Velocidad de giro:")
        lbl.setBuddy(self.speed)
        self.speed_value = QLabel()
        g.addWidget(lbl, 9, 0)
        g.addWidget(self.speed, 9, 1)
        g.addWidget(self.speed_value, 9, 2)
        self._save_speed = QTimer(self, interval=400, singleShot=True, timeout=lambda: self.store.save(self.profile))

        self.refresh_btn.clicked.connect(self._pick_game)
        self.game_combo.activated.connect(lambda _i: self._choose_game())
        for c in (self.template_combo, self.hand_combo, self.mode_combo):
            c.activated.connect(lambda _i: self._change_template())
        self.route_combo.activated.connect(lambda _i: self._quick())
        self.single_check.clicked.connect(lambda _on: self._quick())
        self.wizard_btn.clicked.connect(lambda: self._dialog(KeyWizard))
        self.edit_btn.clicked.connect(lambda: self._dialog(ProfileEditor))
        self.reset_btn.clicked.connect(lambda: self._change_template(reset=True))
        self.guide_btn.clicked.connect(self.show_guide)
        self.start_btn.clicked.connect(self.toggle)
        self.speed.valueChanged.connect(self._change_speed)
        self.panel_check.clicked.connect(self._toggle_panel)
        self.move_check.toggled.connect(lambda on: self.panel and self.panel.set_movable(on))
        self.turn_btn.clicked.connect(self._test_turn)

    def refresh_games(self) -> None:
        current = self.game_combo.currentData(_GAME) or self.cfg.onehand.game
        self.game_combo.clear()
        if self._picked is not None and not win32.is_window(self._picked.hwnd):
            self._picked = None
        for w in [*([self._picked] if self._picked else []), *win32.list_windows()]:
            game = game_id_for(w.process, w.title)
            if self.game_combo.findData(game, _GAME) < 0:
                self._add_game(game_text(w.title, game), game, w)
        if current and self.game_combo.findData(current, _GAME) < 0:
            self._add_game(f"{current} (no está abierto)", current, None)   # se puede preparar igualmente
        self.game_combo.setCurrentIndex(self.game_combo.findData(current, _GAME) if current else -1)
        self._choose_game()

    def _pick_game(self) -> None:
        d = SourcePicker(self, game_only=True)
        if d.exec() == QDialog.Accepted and d.chosen is not None:
            c = d.chosen
            self._use_window(win32.WindowInfo(c.hwnd, c.title, c.process, c.minimized))

    def _use_window(self, w) -> None:
        self._picked = w
        self.refresh_games()
        self.game_combo.setCurrentIndex(self.game_combo.findData(game_id_for(w.process, w.title), _GAME))
        self._choose_game()
        check = check_game(win32.window_pid(w.hwnd), w.process)
        if not check.allowed:                                # mejor saberlo ya que después de preparar las teclas
            self.status.setText(check.reason)

    def _add_game(self, text: str, game: str, window) -> None:
        self.game_combo.addItem(text, window)
        self.game_combo.setItemData(self.game_combo.count() - 1, game, _GAME)

    def _choose_game(self) -> None:
        if self._save_speed.isActive():                      # que no se guarde en el juego siguiente
            self._save_speed.stop()
            self.store.save(self.profile)
        game = self.game_combo.currentData(_GAME) or ""
        if self.profile is None or self.profile.game != game:
            self.status.setText("")
        self.profile = (self.store.load(game) or build("reduced", game)) if game else None
        if game:
            self._known_keys(self.profile)
        if game:
            self.cfg.onehand.game = game
        self._sync()

    def _known_keys(self, p: Profile) -> None:
        w = self.game_combo.currentData()
        games.apply(p, games.find(p.game, w.title if w else ""))

    def _sync(self) -> None:
        p, on = self.profile, self.process is not None
        for w in (self.template_combo, self.hand_combo, self.mode_combo, self.route_combo, self.single_check,
                  self.wizard_btn, self.edit_btn, self.reset_btn):
            w.setEnabled(p is not None and not on)
        self.game_combo.setEnabled(not on)
        self.refresh_btn.setEnabled(not on)
        self.guide_btn.setEnabled(p is not None)
        self.speed.setEnabled(p is not None and p.route == "remap" and p.turn_method != "keys")
        self.turn_btn.setEnabled(on)
        self.move_check.setEnabled(on)
        if p is not None:
            for c, value in ((self.template_combo, p.template), (self.hand_combo, p.hand), (self.mode_combo, p.mode),
                             (self.route_combo, p.route)):
                c.setCurrentIndex(max(0, c.findData(value)))
            self.single_check.setChecked(p.single_player)
            self.speed.blockSignals(True)
            self.speed.setValue(round(p.turn_speed / 100))
            self.speed.blockSignals(False)
            self.speed_value.setText(str(self.speed.value()))
            reduced = p.template == "reduced"
            self.single_check.setVisible(reduced or "step" in (p.advance, p.turn_mode))   # en los demás casos no cambia nada
            for c, on_ in ((self.hand_combo, True), (self.mode_combo, p.template == "general")):
                c.setVisible(on_)
                self._labels[c].setVisible(on_)
            self.wizard_btn.setVisible(reduced)
        guide = p is None or p.route == "guide"
        self.start_btn.setEnabled(p is not None)
        self.start_btn.setText("■ Desactivar" if on else "Abrir la guía" if guide else "▶ Activar")
        self.start_btn.setProperty("running", "true" if on else "false")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        if not on and not self.status.text():
            self.status.setText("Abre el juego y pulsa «Elegir aplicación abierta…»." if p is None else
                                "Con la guía, Hiladia no cambia ninguna tecla: las cambias tú en los ajustes del juego. Para que "
                                "las cambie ella, elige «Reasignar»." if guide else
                                f"Teclas: {', '.join(key_label(k) for k in p.bindings)}. Vale para teclado y ratón, no para mando."
                                + (f" Preparado con las teclas de {p.known_keys}." if p.known_keys else ""))

    # -------------------------------------------------------------- cambios
    def _keep(self, profile: Profile) -> None:
        self.profile = profile
        self.store.save(profile)
        self.status.setText("")
        self._sync()

    def _quick(self) -> None:
        self.profile.route = self.route_combo.currentData()
        self.profile.single_player = self.single_check.isChecked()
        self._keep(self.profile)

    def _change_speed(self, value: int) -> None:
        self.profile.turn_speed = value * 100
        self.speed_value.setText(str(value))
        self._save_speed.start()
        if self.process is not None:
            self.process.set_turn_speed(value * 100)         # se nota al momento, sin desactivar

    def _change_template(self, reset: bool = False) -> None:
        old = self.profile
        template, hand, mode = (c.currentData() for c in (self.template_combo, self.hand_combo, self.mode_combo))
        if template != "general":
            mode = "keyboard"
        if not reset and (template, hand, mode) == (old.template, old.hand, old.mode):
            return
        if self.store.path(old.game).exists() and QMessageBox.question(
                self, "Cambiar de plantilla", "Tus teclas y ajustes de este juego se cambiarán por los de la plantilla. "
                "Las teclas del juego y tus combinaciones se conservan. ¿Seguir?") != QMessageBox.Yes:
            self._sync()
            return
        new = build(template, old.game, hand, mode)
        new.actions = new.actions | old.actions              # las habilidades de MMORPG solo están en su plantilla
        self._known_keys(new)
        new.route, new.single_player, new.risk_accepted = old.route, old.single_player, old.risk_accepted
        self._keep(new)
        if new.mode == "mouse":
            QMessageBox.information(self, "Solo ratón", "Antes de jugar, quita en los ajustes del juego lo que hagan el botón "
                                    "derecho, el central, la rueda y los laterales. Hiladia no puede evitar que lleguen "
                                    "también al juego, y si no harían las dos cosas.")

    def _dialog(self, cls) -> None:
        d = cls(self.profile, self)
        if d.exec() == QDialog.Accepted:
            self._keep(d.p)

    def show_guide(self) -> None:
        d = GuideDialog(self.profile, self)
        d.exec()
        self.profile.guide_done = d.done_actions()
        self.store.save(self.profile)

    # ------------------------------------------------------ activar y parar
    def toggle(self) -> None:
        if self.process is not None:
            self.stop()
        elif self.profile.route == "guide":
            self.show_guide()
        else:
            self.start()

    def start(self) -> None:
        if self.other_layer:
            self.status.setText(self.other_layer)
            return
        w = self.game_combo.currentData()
        if w is None or not win32.is_window(w.hwnd):
            self.status.setText("El juego no está abierto. Ábrelo y elígelo otra vez.")
            return
        pid = win32.window_pid(w.hwnd)
        check = check_game(pid, w.process)
        if not check.allowed:
            self.status.setText(check.reason)
            return
        if not self.profile.risk_accepted:
            if not self._accept_risk(check):
                return
            self.profile.risk_accepted = True
            self.store.save(self.profile)
        self._pid, self._ticks, self._count, self._other = pid, 0, (0, 0), ""
        log.info("Capa 3: activada en %s (%s), plantilla %s/%s/%s, giro %s", self.profile.game, w.process,
                 self.profile.template, self.profile.hand, self.profile.mode, self.profile.turn_method)
        self.process = RemapProcess(self.profile, pid)
        self.panel = OneHandPanel(self.profile, self.cfg.onehand.panel_pos, not self.cfg.onehand.show_panel,
                                  self.cfg.ui.font_size)
        self.panel.moved.connect(self._panel_moved)
        self.panel.show()
        self.status.setText("Activando… Vuelve al juego.")
        self._timer.start()
        self._sync()

    def _accept_risk(self, check: Check) -> bool:
        text = ("Hiladia va a recibir tus pulsaciones y a enviar otras a este juego.\n\n"
                "• Una pulsación hace una sola acción: no juega por ti.\n"
                "• No se ha detectado ningún antitrampas, pero eso no asegura que esté permitido. Si juegas en línea, "
                "mira antes las normas del juego: podrían sancionar la cuenta.\n"
                f"• Para pararlo todo, mantén {key_label(self.profile.emergency_key)} "
                f"{self.profile.emergency_ms / 1000:g} segundos.\n")
        if check.online:
            text += f"\n{check.online} es un juego en línea con normas estrictas: te recomendamos la guía.\n"
        box = QMessageBox(QMessageBox.Warning, "Antes de activar", text, parent=self)
        yes = box.addButton("Lo entiendo, activar", QMessageBox.AcceptRole)
        no = box.addButton("No activar", QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() is yes

    def stop(self, reason: str = "closed") -> None:
        self._timer.stop()
        if self.process is not None:
            self.process.stop()
            self.process = None
            log.info("Capa 3: fin (%s); pulsaciones recibidas %d, enviadas %d", reason, *self._count)
        if self.panel is not None:
            self.panel.close()
            self.panel.deleteLater()
            self.panel = None
        self.move_check.setChecked(False)
        self.status.setText(ENDINGS.get(reason, reason))
        self._sync()

    def close_layer(self) -> None:
        if self.process is not None:
            self.stop()

    def _poll(self) -> None:
        for m in self.process.poll():
            if m[0] == "state":
                self.panel.update_state(m[1])
                if m[1].state != self._state:
                    log.info("Capa 3: estado %s; pulsaciones recibidas %d, enviadas %d", m[1].state, *self._count)
                self._state, self._count = m[1].state, m[3] if len(m) > 3 else self._count
                self._show_state()
            else:
                self.stop(m[1])
                return
        self._ticks += 1
        if self._ticks % 10 == 0:
            self._look_in_front()
        if self._ticks % 10 == 0 and not input_remap.process_path(self._pid):
            self.stop("game_closed")
        elif self._ticks % 50 == 0:
            found = anticheat.match_names(input_remap.running_processes() or [])
            if found:
                self.stop(f"Se ha detectado un antitrampas ({', '.join(found)}): la capa se ha desactivado.")

    def _show_state(self) -> None:
        text = f"Estado: {STATES[self._state].lower()}. Pulsaciones recibidas: {self._count[0]}, enviadas al juego: {self._count[1]}."
        if self._state == "waiting" and self._other:
            text += (f" Delante está «{self._other}». Si ese es tu juego, desactiva y elígelo con «Elegir aplicación abierta…».")
        self.status.setText(text)

    def _look_in_front(self) -> None:
        """Si se eligió otro programa (un lanzador, por ejemplo), la capa espera para siempre: hay que decirlo."""
        if self._state != "waiting":
            return
        pid = input_remap.foreground_pid()
        if pid in (0, self._pid, os.getpid()):
            return                                           # se conserva el último, para leerlo al volver a Hiladia
        name = win32.process_name(pid)
        if name and name.lower() != "explorer.exe" and name != self._other:
            self._other = name
            log.info("Capa 3: esperando al juego; delante está %s", name)
            self._show_state()

    # --------------------------------------------------------------- panel
    def _toggle_panel(self, on: bool) -> None:
        self.cfg.onehand.show_panel = on
        if self.panel is not None:
            self.panel.set_compact(not on)

    def _panel_moved(self, pos: list) -> None:
        self.cfg.onehand.panel_pos = pos

    def _test_turn(self) -> None:
        self.status.setText("Vuelve al juego: en 4 segundos girará un paso a la derecha.")
        QTimer.singleShot(4000, self, lambda: self.process and self.process.perform("turn_right"))
