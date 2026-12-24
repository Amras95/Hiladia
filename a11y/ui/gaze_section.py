"""Capa 4 en la ventana principal: probar, activar y ajustar el tablero que se elige con la mirada.

Usa el juego y las teclas del juego elegidos en la capa 3, y sus mismas protecciones.
"""
from __future__ import annotations

import copy
import logging
import time

from PySide6.QtCore import QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QSlider, QTabWidget, QVBoxLayout, QWidget)

from ..config import AppConfig, app_data_dir
from ..gaze import SLOTS, Board, BoardStore, default_pages
from ..gaze import calibration
from ..gaze.board import MAX_PAGES, SLOT_NAMES, usable
from ..gaze.camera import FAILED, ON, Camera
from ..onehand import Profile, anticheat
from ..onehand.actions import TURNS
from ..platform import input_remap, win32
from ..platform.input_remap import RemapProcess, key_label
from .common import physical_to_logical
from .gaze_board import GazeBoard
from .gaze_calibration import CalibrationWindow
from .onehand_section import ENDINGS, OneHandSection, check_game

log = logging.getLogger(__name__)
LOST_NOTICE, LOST_REST = 1.0, 3.0      # segundos sin ver la cara: avisar, y soltar todo y descansar
QUALITY = {"good": "La calibración ha salido bien", "fair": "La calibración ha salido regular: si falla, repítela con más luz "
           "delante de ti o sube el tamaño de los botones", "poor": "La calibración no ha salido bien. Repítela más cerca de la "
           "cámara, con luz delante de ti y sin mover la cabeza"}


def gaze_profile(p: Profile) -> Profile:
    """El perfil del juego sin teclas asignadas: el teclado sigue siendo el normal, salvo la pausa y la emergencia."""
    q = copy.deepcopy(p)
    q.bindings, q.mode, q.advance, q.chat_pause, q.ignore_neighbors = {}, "keyboard", "auto", False, False
    return q


class BoardEditor(QDialog):
    """Qué acción va en cada botón de cada página."""

    def __init__(self, board: Board, profile: Profile, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Botones del tablero")
        self.profile = profile
        v = QVBoxLayout(self)
        note = QLabel("«Más» y «Descansar» están siempre abajo. Las páginas vacías no salen. "
                      "Las teclas de cada acción se cambian en la capa 3, en «Editar todo…».")
        note.setWordWrap(True)
        v.addWidget(note)
        self.tabs = QTabWidget()
        self.combos: list[list[QComboBox]] = []
        names = [(a, profile.action_name(a)) for a in ("advance", *TURNS, *profile.actions) if usable(profile, a)]
        for i in range(MAX_PAGES):
            page, g, row = QWidget(), QGridLayout(), []
            page.setLayout(g)
            for j, slot in enumerate(SLOTS):
                c = QComboBox()
                c.addItem("(vacío)", "")
                for a, name in names:
                    c.addItem(name, a)
                c.setCurrentIndex(max(0, c.findData(board.pages[i][j])) if i < len(board.pages) else 0)
                lbl = QLabel(SLOT_NAMES[slot])
                lbl.setBuddy(c)
                c.setAccessibleName(f"Página {i + 1}, {SLOT_NAMES[slot]}")
                g.addWidget(lbl, j, 0)
                g.addWidget(c, j, 1)
                row.append(c)
            self.combos.append(row)
            self.tabs.addTab(page, f"Página {i + 1}")
        v.addWidget(self.tabs)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        for b, text in ((QDialogButtonBox.Save, "Guardar"), (QDialogButtonBox.Cancel, "Cancelar"),
                        (QDialogButtonBox.RestoreDefaults, "Botones de partida")):
            box.button(b).setText(text)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        box.button(QDialogButtonBox.RestoreDefaults).clicked.connect(lambda: self._fill(default_pages(profile)))
        v.addWidget(box)

    def _fill(self, pages: list[list[str]]) -> None:
        for i, row in enumerate(self.combos):
            for j, c in enumerate(row):
                c.setCurrentIndex(max(0, c.findData(pages[i][j])) if i < len(pages) else 0)

    def pages(self) -> list[list[str]]:
        return [[c.currentData() for c in row] for row in self.combos]


class GazeSection(QFrame):
    def __init__(self, cfg: AppConfig, onehand: OneHandSection):
        super().__init__()
        self.cfg, self.onehand = cfg, onehand
        self.store = BoardStore(app_data_dir() / "gaze")
        self.board: GazeBoard | None = None
        self.process: RemapProcess | None = None
        self._saved: Board | None = None
        self.camera: Camera | None = None
        self.window: CalibrationWindow | None = None
        self.calibration = calibration.load(self._calibration_path())
        self._smooth = calibration.Smoother()
        self._read = 0
        self._seen_at = 0.0
        self._where: QPointF | None = None
        self._hwnd = self._pid = self._ticks = 0
        self._timer = QTimer(self, interval=30, timeout=self._tick)
        self.setProperty("role", "card")
        self._build()
        self._sync()

    def _build(self) -> None:
        g = QGridLayout(self)
        g.setContentsMargins(18, 16, 18, 16)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)
        g.setColumnStretch(1, 1)
        intro = QLabel("Ocho botones grandes en los bordes de la pantalla. Mira uno hasta que se llene y se elige, sin pulsar "
                       "nada. El centro queda libre para ver el juego.")
        intro.setWordWrap(True)
        g.addWidget(intro, 0, 0, 1, 3)
        self.sliders: dict[str, tuple[QSlider, QLabel, str]] = {}
        gz = self.cfg.gaze
        for row, (name, text, lo, hi, value, unit) in enumerate((
                ("dwell_ms", "Tiempo mirando:", 4, 30, gz.dwell_ms // 100, "s"),
                ("size", "Tamaño de los botones:", 14, 30, gz.size, "%"),
                ("opacity", "Fondo de los botones:", 10, 95, gz.opacity, "%")), 1):
            s = QSlider(Qt.Horizontal)
            s.setRange(lo, hi)
            s.setValue(value)
            s.setAccessibleName(text.rstrip(":"))
            lbl, shown = QLabel(text), QLabel()
            lbl.setBuddy(s)
            g.addWidget(lbl, row, 0)
            g.addWidget(s, row, 1)
            g.addWidget(shown, row, 2)
            self.sliders[name] = (s, shown, unit)
            s.valueChanged.connect(lambda _v: self._change())
        row = QHBoxLayout()
        self.edit_btn = QPushButton("Elegir los botones…")
        self.try_btn = QPushButton("Probar sin juego")
        row.addWidget(self.edit_btn)
        row.addWidget(self.try_btn)
        g.addLayout(row, 6, 0, 1, 3)
        self.source_combo = QComboBox()
        self.source_combo.addItem("Con el puntero, sin hacer clic", "pointer")
        self.source_combo.addItem("Con los ojos, por la cámara (en pruebas)", "camera")
        self.source_combo.setCurrentIndex(max(0, self.source_combo.findData(gz.source)))
        lbl = QLabel("Cómo apuntas:")
        lbl.setBuddy(self.source_combo)
        self.source_combo.setAccessibleName("Cómo apuntas")
        g.addWidget(lbl, 4, 0)
        g.addWidget(self.source_combo, 4, 1, 1, 2)
        self.camera_combo = QComboBox()
        for i in range(4):
            self.camera_combo.addItem(f"Cámara {i + 1}", i)
        self.camera_combo.setCurrentIndex(max(0, self.camera_combo.findData(gz.camera)))
        self.camera_combo.setAccessibleName("Cámara")
        self.calibrate_btn = QPushButton("Calibrar la cámara…")
        g.addWidget(self.camera_combo, 5, 1)
        g.addWidget(self.calibrate_btn, 5, 2)
        self.start_btn = QPushButton()
        self.start_btn.setProperty("role", "primary")
        g.addWidget(self.start_btn, 7, 0, 1, 3)
        self.status = QLabel("Usa el juego elegido en la capa 3 y sus teclas. «Probar sin juego» no envía nada.")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Estado del control con la mirada")
        g.addWidget(self.status, 8, 0, 1, 3)
        self.edit_btn.clicked.connect(self._edit)
        self.try_btn.clicked.connect(self.practice)
        self.start_btn.clicked.connect(self.toggle)
        self.calibrate_btn.clicked.connect(self.calibrate)
        self.source_combo.activated.connect(lambda _i: self._choose_source())
        self.camera_combo.activated.connect(lambda _i: self._choose_source())
        self._change()

    def _change(self) -> None:
        gz = self.cfg.gaze
        gz.dwell_ms = self.sliders["dwell_ms"][0].value() * 100
        gz.size, gz.opacity = self.sliders["size"][0].value(), self.sliders["opacity"][0].value()
        for name, (s, shown, unit) in self.sliders.items():
            shown.setText(f"{s.value() / 10:.1f} s".replace(".", ",") if name == "dwell_ms" else f"{s.value()} {unit}")
        if self.board is not None:                            # se nota al momento
            self.board.dwell.seconds = gz.dwell_ms / 1000
            self.board.size_pct, self.board.opacity = gz.size, gz.opacity
            self.board.update()

    def _sync(self) -> None:
        on = self.board is not None or self.window is not None
        self.source_combo.setEnabled(not on)
        for w in (self.camera_combo, self.calibrate_btn):
            w.setVisible(self.cfg.gaze.source == "camera")
            w.setEnabled(not on)
        self.edit_btn.setEnabled(not on)
        self.try_btn.setEnabled(not on)
        self.start_btn.setEnabled(self.window is None)
        self.start_btn.setText("■ Desactivar" if on else "▶ Activar en el juego")
        self.start_btn.setProperty("running", "true" if on else "false")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        self.onehand.other_layer = "Desactiva antes el control con la mirada (capa 4)." if self.process is not None else ""

    # --------------------------------------------------------------- cámara
    @staticmethod
    def _calibration_path():
        return app_data_dir() / "gaze" / "calibracion" / "camara.json"

    def _choose_source(self) -> None:
        gz = self.cfg.gaze
        if gz.camera != self.camera_combo.currentData():
            gz.camera, self.calibration = self.camera_combo.currentData(), None        # cada cámara ve de otra manera
        gz.source = self.source_combo.currentData()
        if gz.source == "camera":
            self.status.setText("La cámara está apagada. Pulsa «Calibrar la cámara…» para empezar." if self.calibration is None
                                else "La cámara está apagada. Se enciende al probar, calibrar o activar.")
        self._sync()

    def _camera_allowed(self) -> bool:
        if self.cfg.gaze.camera_ok:
            return True
        box = QMessageBox(QMessageBox.Question, "Encender la cámara",
                          "Hiladia va a encender la cámara para ver hacia dónde miras.\n\n"
                          "• Las imágenes se usan en este PC y se olvidan: no se guardan ni se envían.\n"
                          "• Solo está encendida al calibrar, al probar y mientras esta capa está activa.\n"
                          "• Se guarda la calibración (números, no imágenes).\n", parent=self)
        yes = box.addButton("Encender la cámara", QMessageBox.AcceptRole)
        no = box.addButton("Ahora no", QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        self.cfg.gaze.camera_ok = box.clickedButton() is yes
        return self.cfg.gaze.camera_ok

    def calibrate(self) -> None:
        if self.window is not None or self.board is not None or not self._camera_allowed():
            return
        self.camera = Camera(self.cfg.gaze.camera)
        self.window = CalibrationWindow(self.camera, self.screen() or QGuiApplication.primaryScreen(), self.cfg.gaze.size)
        self.window.message.connect(self.status.setText)
        self.window.done.connect(self._calibrated)
        self.window.showFullScreen()
        self.window.activateWindow()
        self._sync()

    def _calibrated(self, result) -> None:
        self._camera_off()
        self.window.deleteLater()
        self.window = None
        if result is not None:
            log.info("Capa 4: calibración %d de %d (%s)", result.hits, result.total, result.quality)
            self.status.setText(f"{QUALITY[result.quality]} (aciertos: {result.hits} de {result.total}). La cámara está apagada."
                                + (" Prueba ahora con «Probar sin juego»." if result.quality != "poor" else ""))
            self.calibration = result
            result.save(self._calibration_path())
        self._sync()

    def _camera_off(self) -> None:
        if self.camera is not None:
            self.camera.stop()
            self.camera = None

    def _camera_ready(self) -> bool:
        """Antes de enseñar el tablero: permiso y una calibración que sirva para esta pantalla."""
        if self.cfg.gaze.source != "camera":
            return True
        if not self._camera_allowed():
            return False
        screens = [s.geometry().getRect() for s in QGuiApplication.screens()]
        if self.calibration is None or self.calibration.screen not in screens:
            self.status.setText("Antes hay que calibrar la cámara para esta pantalla: pulsa «Calibrar la cámara…».")
            return False
        return True

    # ------------------------------------------------------ activar y parar
    def _load(self) -> tuple[Profile, Board]:
        p = gaze_profile(self.onehand.profile or Profile())
        return p, self.store.load(p.game, p)

    def _edit(self) -> None:
        p, b = self._load()
        d = BoardEditor(b, p, self)
        if d.exec() == QDialog.Accepted:
            b.pages = d.pages()
            self.store.save(b.clean(p))

    def toggle(self) -> None:
        if self.board is not None:
            self.stop()
        else:
            self.start()

    def practice(self) -> None:
        if not self._camera_ready():
            return
        p, b = self._load()
        self._hwnd = self._pid = 0
        self._show_board(p, b)
        self.status.setText("Prueba: no se envía nada. " + (
            "Mira «Empezar», abajo a la derecha, hasta que se llene." if self.camera is not None else
            "Lleva el puntero a «Empezar», abajo a la derecha, y déjalo quieto."))

    def start(self) -> None:
        if self.onehand.process is not None:
            self.status.setText("Desactiva antes el juego a una mano (capa 3): las dos a la vez se estorban.")
            return
        w = self.onehand.game_combo.currentData()
        if w is None or not win32.is_window(w.hwnd):
            self.status.setText("Abre el juego y elígelo arriba, en la capa 3.")
            return
        pid = win32.window_pid(w.hwnd)
        check = check_game(pid, w.process)
        if not check.allowed:
            self.status.setText(check.reason.replace("aquí solo se puede usar la guía", "la mirada no se puede activar aquí")
                                .replace(" o usa la guía", "").replace(" Puedes usar la guía.", ""))
            return
        if not self._camera_ready():
            return
        p, b = self._load()
        if not b.risk_accepted:
            if not self._accept_risk(p, check.online):
                return
            b.risk_accepted = True
            self.store.save(b)
        self._hwnd, self._pid = w.hwnd, pid
        self.process = RemapProcess(p, pid)
        self._show_board(p, b)
        self.board.waiting = True
        self.status.setText("Activando… Vuelve al juego.")
        log.info("Capa 4: activada en %s (%s)", p.game, w.process)

    def _accept_risk(self, p: Profile, online: str) -> bool:
        text = ("Hiladia va a enviar a este juego la acción del botón que mires.\n\n"
                "• Mirar un botón hace una sola acción: no juega por ti.\n"
                "• No se ha detectado ningún antitrampas, pero eso no asegura que esté permitido. Si juegas en línea, "
                "mira antes las normas del juego: podrían sancionar la cuenta.\n"
                f"• Para pararlo todo, mantén {key_label(p.emergency_key)} {p.emergency_ms / 1000:g} segundos. "
                "Con la mirada, elige «Descansar».\n")
        if online:
            text += f"\n{online} es un juego en línea con normas estrictas: te recomendamos no activarlo.\n"
        box = QMessageBox(QMessageBox.Warning, "Antes de activar", text, parent=self)
        yes = box.addButton("Lo entiendo, activar", QMessageBox.AcceptRole)
        no = box.addButton("No activar", QMessageBox.RejectRole)
        box.setDefaultButton(no)
        box.exec()
        return box.clickedButton() is yes

    def _show_board(self, p: Profile, b: Board) -> None:
        gz = self.cfg.gaze
        self._saved, self._ticks = b, 0
        self.board = GazeBoard(p, b.pages, gz.dwell_ms / 1000, gz.size, gz.opacity)
        if self.cfg.gaze.source == "camera":
            self.camera, self.board.by_zones = Camera(self.cfg.gaze.camera), True
            self._smooth.clear()
            self._read, self._seen_at, self._where = 0, time.perf_counter(), None
        self.board.chosen.connect(self._chosen)
        self.board.turn_started.connect(self._turn)
        self.board.turn_ended.connect(lambda: self.process and self.process.end_hold())
        self.board.rested.connect(self._rested)
        self._place()
        self.board.show()
        self._timer.start()
        self._sync()

    def stop(self, reason: str = "closed") -> None:
        self._timer.stop()
        if self.board is not None:
            self.board.hide()
            self.board.deleteLater()
            self.board = None
        self._camera_off()
        if self.process is not None:
            self.process.stop()
            self.process = None
            log.info("Capa 4: fin (%s)", reason)
        self.status.setText(ENDINGS.get(reason, reason))
        self._sync()

    def close_layer(self) -> None:
        if self.window is not None:
            self.window.close()
        if self.board is not None:
            self.stop()

    # ------------------------------------------------------------ mientras
    def _chosen(self, action: str) -> None:
        if self.process is not None:
            self.process.perform(action)
            return
        self.status.setText(f"Prueba: has elegido «{self.board.profile.action_name(action)}».")
        a = self.board.profile.actions.get(action)
        if action == "advance" or a and a.toggle:             # que se vea igual que en el juego
            self.board.on = self.board.on ^ {action}

    def _turn(self, action: str) -> None:
        if self.process is not None:
            self.process.hold_turn(action)
        else:
            self.status.setText(f"Prueba: «{self.board.profile.action_name(action)}» mientras lo mires.")

    def _rested(self, resting: bool) -> None:
        if self.process is not None:
            if resting:
                self.process.release()
        elif resting:
            self.board.on = set()

    def _place(self) -> bool:
        """Encima del juego, o de toda la pantalla al probar."""
        if not self._hwnd:
            self.board.cover(QRect(*self.calibration.screen) if self.camera is not None else
                             (self.screen() or QGuiApplication.primaryScreen()).geometry())
            return True
        r = win32.client_rect_on_screen(self._hwnd)
        if r is None:
            return False
        self.board.cover(physical_to_logical(*r))
        return True

    def _point(self) -> QPointF | None:
        """Dónde se mira, o dónde está el puntero."""
        if self.camera is None:
            return QPointF(QCursor.pos() - self.board.pos())
        now, (n, when, face) = time.perf_counter(), self.camera.latest
        if n != self._read:
            self._read, self._where = n, None
            if face is not None:
                self._seen_at = when
                spot = None if self.calibration.blinking(face.openness) else self.calibration.point(face.features)
                if spot is not None:
                    x, y = self._smooth.add(spot, when)
                    sx, sy, w, h = self.calibration.screen
                    self._where = QPointF(sx + x * w, sy + y * h) - QPointF(self.board.pos())
        lost = now - self._seen_at
        opening = self.camera.state != ON
        self.board.notice = "" if lost < LOST_NOTICE else "Encendiendo la cámara…" if opening else "No te veo la cara"
        if lost >= LOST_REST:
            self.board.rest()
        return self._where if lost < LOST_NOTICE else None

    def _tick(self) -> None:
        self._ticks += 1
        if self.camera is not None and self.camera.state == FAILED:
            self.stop("No se ha podido usar la cámara. Mira si la tiene abierta otro programa o elige otra.")
            return
        if self._ticks % 3 == 0 and self.process is not None and not self._poll():
            return
        if self._ticks % 10 == 0:
            self.board.setVisible(self._place())
        self.board.look(self._point() if self.board.isVisible() else None, time.perf_counter())

    def _poll(self) -> bool:
        for m in self.process.poll():
            if m[0] == "end":
                self.stop(m[1])
                return False
            s = m[1]
            self.board.set_state(s.state != "active", {*s.toggled, *(["advance"] if s.walking else [])})
            self.status.setText({"active": "Activo en el juego.", "paused": f"En pausa. Pulsa {key_label(self.board.profile.pause_key)} "
                                 "para seguir."}.get(s.state, "Esperando al juego: vuelve a su ventana."))
        if self._ticks % 33 == 0 and not input_remap.process_path(self._pid):
            self.stop("game_closed")
            return False
        if self._ticks % 165 == 0:
            found = anticheat.match_names(input_remap.running_processes() or [])
            if found:
                self.stop(f"Se ha detectado un antitrampas ({', '.join(found)}): la capa se ha desactivado.")
                return False
        return True
