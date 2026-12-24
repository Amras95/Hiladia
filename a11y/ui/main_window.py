"""Ventana principal: capas de accesibilidad + control de la capa 1 (traducción)."""
from __future__ import annotations

import copy
import os
import logging
import time
from pathlib import Path

from PySide6.QtCore import QLocale, QObject, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QPainter
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow,
                               QMenu, QMessageBox, QPushButton, QScrollArea, QStatusBar, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, APP_TAGLINE, DONATE_URL, VERSION, updater
from ..capture import REGION_PRESETS, CaptureSource, Grabber, resolve_source, source_rect
from ..capture.wgc import available as wgc_available
from ..config import AppConfig, app_data_dir
from ..fan import FanIndex, FanStore
from ..glossary import Glossary, GlossaryView, game_id_for
from ..layers import LAYERS
from ..layers.tracker import TrackerWorker
from ..layers.translation import GameTitle, PipelineWorker, StepResult, TranslationPipeline
from ..ocr import create_ocr
from ..platform import IS_WINDOWS, win32
from ..translate import LANGUAGES, TRANSLATORS, TranslationCache, TranslationService, create_translator, missing_key
from .common import app_icon, bgr_to_qimage, stylesheet
from .fan_dialog import FanDialog
from .glossary_dialog import GlossaryDialog
from .web_lookup import WebLookupThread
from .gaze_board import GazeBoard
from .gaze_section import GazeSection
from .onehand_panel import OneHandPanel
from .onehand_section import OneHandSection
from .overlay import InplaceOverlay, OverlayBase, PanelOverlay
from .region_selector import RegionSelector
from .settings_dialog import HOTKEY_LABELS, SettingsDialog
from .source_picker import SourcePicker
from .update_banner import UpdateBanner

log = logging.getLogger(__name__)


class HotkeyBridge(QObject):
    """Recibe atajos globales desde el hilo de Windows y los pasa al hilo de la interfaz."""

    triggered = Signal(str)

    def __init__(self):
        super().__init__()
        self._listener: win32.HotkeyListener | None = None

    def start(self, bindings: dict[str, str]) -> list[str]:
        self.stop()
        if not IS_WINDOWS:
            return []
        self._listener = win32.HotkeyListener(bindings, self.triggered.emit)
        self._listener.start()
        self._listener.wait_ready()
        return list(self._listener.failed)

    def stop(self) -> None:
        if self._listener:
            self._listener.stop()
            self._listener.join(1.0)
            self._listener = None


def _label(text: str, role: str | None = None, wrap: bool = False) -> QLabel:
    lbl = QLabel(text)
    if role:
        lbl.setProperty("role", role)
    lbl.setWordWrap(wrap)
    return lbl


class MainWindow(QMainWindow):
    lookup_finished = Signal(str)
    community_ready = Signal(str)   # llegó el paquete de traducciones de la comunidad (id del paquete)
    def __init__(self, cfg: AppConfig):
        super().__init__()
        self.cfg = cfg
        self.cache = TranslationCache(app_data_dir() / "translations.sqlite")
        self.glossary = Glossary(app_data_dir() / "glossary.sqlite")
        self.fan_store = FanStore(app_data_dir() / "fanpacks")
        self.source: CaptureSource | None = None
        self.worker: PipelineWorker | None = None
        self._debug_rec = None   # DebugRecorder: grabación de depuración en marcha
        self._book = None        # TranslationBook del juego en marcha (para la ventana del libro)
        self.overlay: OverlayBase | None = None
        self.overlay_hidden = False
        self._quitting = False
        self._own_hwnds: list[int] = []  # ventanas propias visibles, para no leerlas con el OCR
        self._lookup_thread = None
        self._lookup_tried: set[str] = set()
        self._capture_mode = "screen"
        self._warnings: dict[str, str] = {}
        self.tracker = None
        self.font_matcher = None
        self.input_watch = None   # ¿pulsa el jugador algo? (para reconocer las cinemáticas)
        self.subtitles = None     # panel de subtítulos (últimas frases, quietas a un lado)
        self.narrator = None
        self.speakers = None
        self._retiring: list = []   # hilos que se están cerrando solos tras «Detener»
        self._game_timer = QTimer(self, interval=1000, timeout=self._watch_game)
        self._game_timer.start()
        self.community_ready.connect(self._on_community_ready)
        self._own_timer = QTimer(self, interval=500, timeout=self._refresh_own_windows)
        self._own_timer.start()
        self._fs_checks = 0
        # Al hacer clic en el juego, este puede ponerse encima del overlay: se recoloca al instante
        self._fg_watcher = win32.ForegroundWatcher(self._on_foreground_changed)
        self._tray_hint_shown = False

        self.setWindowTitle(f"{APP_NAME} — {APP_TAGLINE}")
        self.setWindowIcon(app_icon())
        self.resize(880, 860)
        self._build_ui()
        self._build_tray()
        self.apply_theme()

        self.hotkeys = HotkeyBridge()
        self.hotkeys.triggered.connect(self._on_hotkey)
        self._register_hotkeys()

        QTimer.singleShot(0, self._restore_source)

    # ================================================================== UI
    def _build_ui(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        root = QWidget()
        scroll.setWidget(root)
        self.setCentralWidget(scroll)
        v = QVBoxLayout(root)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(14)

        head = QHBoxLayout()
        head.addWidget(_label(APP_NAME, "title"))
        head.addStretch(1)
        self.donate_btn = QPushButton("☕ Invítame a un Ko-fi")
        self.donate_btn.setAccessibleName("Apoyar Hiladia en Ko-fi. Abre el navegador")
        self.donate_btn.setToolTip(f"Hiladia es gratis. Si te ayuda, puedes apoyarla en {DONATE_URL}")
        self.donate_btn.clicked.connect(self.open_donate)
        head.addWidget(self.donate_btn)
        v.addLayout(head)
        v.addWidget(_label(APP_TAGLINE + ". Activa solo lo que necesites: las capas van de menos a más "
                           "intrusivas.", "muted", wrap=True))
        self.updates = UpdateBanner()
        self.updates.ready.connect(self._install_update)
        v.addWidget(self.updates)

        # ------------------------------------------------------- capas
        v.addWidget(_label("Capas", "h2"))
        for layer in LAYERS:
            card = QFrame()
            card.setProperty("role", "card")
            card.setProperty("active", "true" if layer.available else "false")
            g = QGridLayout(card)
            g.setContentsMargins(16, 12, 16, 12)
            num = _label(str(layer.level), "badge" if layer.available else "badge-off")
            num.setAlignment(Qt.AlignCenter)
            num.setFixedWidth(40)
            g.addWidget(num, 0, 0, 2, 1, Qt.AlignTop)
            g.addWidget(_label(layer.name, "h2"), 0, 1)
            state = _label("Disponible" if layer.available else "Próximamente",
                           "badge" if layer.available else "badge-off")
            g.addWidget(state, 0, 2, Qt.AlignRight)
            g.addWidget(_label(f"{layer.description}  ·  Intrusión: {layer.intrusiveness}", "muted", wrap=True),
                        1, 1, 1, 2)
            g.setColumnStretch(1, 1)
            card.setAccessibleName(f"Capa {layer.level}: {layer.name}. "
                                   f"{'Disponible' if layer.available else 'Próximamente'}")
            v.addWidget(card)

        # ------------------------------------------------ capa 1: ajustes
        v.addSpacing(6)
        v.addWidget(_label("Capa 1 · Traducción en pantalla", "h2"))
        card = QFrame()
        card.setProperty("role", "card")
        grid = QGridLayout(card)
        grid.setContentsMargins(18, 16, 18, 16)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        row = 0

        grid.addWidget(_label("Qué capturar:"), row, 0)
        self.source_label = _label("Sin elegir", wrap=True)
        grid.addWidget(self.source_label, row, 1)
        pick = QPushButton("Elegir pantalla o ventana…")
        pick.clicked.connect(self.pick_source)
        grid.addWidget(pick, row, 2)
        row += 1

        grid.addWidget(_label("Zona con texto:"), row, 0)
        self.region_combo = QComboBox()
        for key, (label, _) in REGION_PRESETS.items():
            self.region_combo.addItem(label, key)
        self.region_combo.setCurrentIndex(max(0, self.region_combo.findData(self.cfg.source.region_preset)))
        self.region_combo.activated.connect(self._on_region_preset)
        self.region_combo.setAccessibleName("Zona de la pantalla donde buscar texto")
        grid.addWidget(self.region_combo, row, 1)
        draw = QPushButton("Dibujar zona…")
        draw.clicked.connect(self.select_region)
        grid.addWidget(draw, row, 2)
        row += 1

        grid.addWidget(_label("Idioma del juego:"), row, 0)
        self.src_combo = QComboBox()
        for code, name in LANGUAGES:
            self.src_combo.addItem(name, code)
        self.src_combo.setCurrentIndex(max(0, self.src_combo.findData(self.cfg.translation.source_lang)))
        self.src_combo.currentIndexChanged.connect(self._on_quick_setting)
        grid.addWidget(self.src_combo, row, 1, 1, 2)
        row += 1

        grid.addWidget(_label("Traducir a:"), row, 0)
        self.tgt_combo = QComboBox()
        for code, name in LANGUAGES[1:]:
            self.tgt_combo.addItem(name, code)
        self.tgt_combo.setCurrentIndex(max(0, self.tgt_combo.findData(self.cfg.translation.target_lang)))
        self.tgt_combo.currentIndexChanged.connect(self._on_quick_setting)
        grid.addWidget(self.tgt_combo, row, 1, 1, 2)
        row += 1

        grid.addWidget(_label("Traductor:"), row, 0)
        self.translator_combo = QComboBox()
        for name, cls in TRANSLATORS.items():
            if cls.available():
                self.translator_combo.addItem(cls.label, name)
        self.translator_combo.setCurrentIndex(max(0, self.translator_combo.findData(self.cfg.translation.translator)))
        self.translator_combo.currentIndexChanged.connect(self._on_quick_setting)
        self.translator_combo.setAccessibleName("Servicio de traducción")
        grid.addWidget(self.translator_combo, row, 1, 1, 2)
        row += 1

        grid.addWidget(_label("Cómo mostrarlo:"), row, 0)
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Panel tipo subtítulos (no tapa nada del juego)", "panel")
        self.mode_combo.addItem("Encima del texto original", "inplace")
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(self.cfg.overlay.mode)))
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        grid.addWidget(self.mode_combo, row, 1, 1, 2)
        row += 1

        grid.addWidget(_label("Leer en voz alta:"), row, 0)
        self.voice_combo = QComboBox()
        self.voice_combo.addItem("No", "off")
        self.voice_combo.addItem("Sí: los diálogos traducidos", "translation")
        self.voice_combo.addItem("Sí: los diálogos tal cual, sin traducir", "original")
        self.voice_combo.setToolTip("Lee los diálogos con las voces de Windows (los menús y botones no). "
                                    "«Sin traducir» sirve para quien no puede leer bien la pantalla. "
                                    "Voces y velocidad: Ajustes → Lectura en voz alta. Atajo: Ctrl+Alt+V.")
        self.voice_combo.setAccessibleName("Leer en voz alta")
        self._sync_voice_combo()
        self.voice_combo.currentIndexChanged.connect(self._on_voice_combo)
        grid.addWidget(self.voice_combo, row, 1, 1, 2)
        row += 1

        grid.addWidget(_label("Frases rápidas:"), row, 0)
        self.side_check = QCheckBox("Dejarlas a un lado el tiempo de leerlas")
        self.side_check.setToolTip("Si una frase desaparece del juego antes de que dé tiempo a leer su traducción, se "
                                   "queda un momento en una zona libre de la pantalla (las opciones de los menús no). "
                                   "Atajo: " + self.cfg.hotkeys.toggle_side)
        self.side_check.setAccessibleName("Frases rápidas a un lado")
        self.side_check.setChecked(self._side_on())
        self.side_check.toggled.connect(self._set_side)
        grid.addWidget(self.side_check, row, 1, 1, 2)
        row += 1

        grid.addWidget(_label("Glosario del juego:"), row, 0)
        self.game_combo = QComboBox()
        self.game_combo.setEditable(True)
        self.game_combo.setToolTip("Cada juego tiene su glosario de nombres y conceptos que no se traducen. "
                                   "Al elegir una ventana se usa el nombre de su ejecutable.")
        self.game_combo.setAccessibleName("Juego cuyo glosario se usa")
        self._fill_games()
        self.game_combo.lineEdit().editingFinished.connect(self._on_game_changed)
        self.game_combo.activated.connect(lambda _i: self._on_game_changed())
        grid.addWidget(self.game_combo, row, 1)
        gloss_btn = QPushButton("Ver glosario…")
        gloss_btn.clicked.connect(self.open_glossary)
        grid.addWidget(gloss_btn, row, 2)
        row += 1

        grid.addWidget(_label("Fan-traducciones:"), row, 0)
        self.fan_label = _label("", wrap=True)
        grid.addWidget(self.fan_label, row, 1)
        fan_btn = QPushButton("Buscar / gestionar…")
        fan_btn.setToolTip("Busca traducciones hechas por fans para este juego, instálalas o crea la tuya")
        fan_btn.clicked.connect(self.open_fan)
        grid.addWidget(fan_btn, row, 2)
        row += 1

        buttons = QHBoxLayout()
        self.run_btn = QPushButton()
        self.run_btn.setProperty("role", "primary")
        self.run_btn.clicked.connect(self.toggle_running)
        buttons.addWidget(self.run_btn, 2)
        self.move_btn = QPushButton("Mover / redimensionar panel")
        self.move_btn.setCheckable(True)
        self.move_btn.toggled.connect(self._on_move_toggled)
        buttons.addWidget(self.move_btn, 1)
        self.test_btn = QPushButton("Probar superposición")
        self.test_btn.setToolTip("Muestra un aviso encima del juego durante 5 s para comprobar que se ve")
        self.test_btn.clicked.connect(self.test_overlay)
        buttons.addWidget(self.test_btn, 1)
        self.snap_btn = QPushButton("Guardar captura")
        self.snap_btn.setToolTip("Guarda una imagen del juego CON las traducciones encima (las capturas normales "
                                 "no las muestran). Atajo: " + self.cfg.hotkeys.save_snapshot)
        self.snap_btn.clicked.connect(self.save_snapshot)
        buttons.addWidget(self.snap_btn, 1)
        grid.addLayout(buttons, row, 0, 1, 3)
        row += 1
        dbg = QHBoxLayout()
        self.debug_btn = QPushButton("●  Grabar depuración")
        self.debug_btn.setCheckable(True)
        self.debug_btn.setToolTip(
            "Graba lo que ve el programa imagen a imagen (lo que lee, lo que descarta y por qué, y lo que pone "
            "encima) en una carpeta, para poder enseñar exactamente dónde falla. Atajo: "
            + self.cfg.hotkeys.debug_record)
        self.debug_btn.toggled.connect(self._on_debug_toggled)
        dbg.addWidget(self.debug_btn, 1)
        self.debug_open_btn = QPushButton("Abrir carpeta de depuración")
        self.debug_open_btn.clicked.connect(self._open_debug_folder)
        dbg.addWidget(self.debug_open_btn, 1)
        grid.addLayout(dbg, row, 0, 1, 3)
        row += 1

        self.status_label = _label("", "muted", wrap=True)
        self.status_label.setAccessibleName("Estado de la traducción")
        grid.addWidget(self.status_label, row, 0, 1, 3)
        row += 1
        self.warn_label = QLabel("")
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet("color: #FF6B6B; font-weight: 600;")
        self.warn_label.setVisible(False)
        grid.addWidget(self.warn_label, row, 0, 1, 3)
        grid.setColumnStretch(1, 1)
        v.addWidget(card)

        self.hotkey_label = _label("", "muted", wrap=True)
        v.addWidget(self.hotkey_label)

        # ------------------------------------------------ capa 3: una mano
        v.addSpacing(6)
        v.addWidget(_label("Capa 3 · Juego a una mano", "h2"))
        self.onehand = OneHandSection(self.cfg)
        v.addWidget(self.onehand)

        # ------------------------------------------------ capa 4: la mirada
        v.addSpacing(6)
        v.addWidget(_label("Capa 4 · Control con la mirada (en pruebas)", "h2"))
        self.gaze = GazeSection(self.cfg, self.onehand)
        v.addWidget(self.gaze)
        v.addStretch(1)

        # ------------------------------------------------------ menús
        menu = self.menuBar()
        m_app = menu.addMenu("&Aplicación")
        act = QAction("&Ajustes…", self, shortcut=QKeySequence("Ctrl+,"), triggered=self.open_settings)
        m_app.addAction(act)
        m_app.addAction(QAction("&Glosario del juego…", self, shortcut=QKeySequence("Ctrl+G"),
                                triggered=self.open_glossary))
        m_app.addAction(QAction("&Fan-traducciones…", self, shortcut=QKeySequence("Ctrl+F"),
                                triggered=self.open_fan))
        m_app.addAction(QAction("&Libro de traducciones del juego…", self, shortcut=QKeySequence("Ctrl+L"),
                                triggered=self.open_book))
        m_app.addAction(QAction("Borrar lo &aprendido de este juego (cinemáticas y frases vistas)…", self,
                                triggered=self.clear_cutscenes))
        m_app.addSeparator()
        m_app.addAction(QAction("&Salir", self, shortcut=QKeySequence("Ctrl+Q"), triggered=self.quit))
        m_help = menu.addMenu("A&yuda")
        m_help.addAction(QAction("&Buscar actualizaciones", self, triggered=lambda: self.updates.check(manual=True)))
        m_help.addAction(QAction("A&poyar Hiladia en Ko-fi", self, triggered=self.open_donate))
        m_help.addAction(QAction("&Acerca de", self, triggered=self._about))

        self.setStatusBar(QStatusBar())
        self._set_running_ui(False)

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        m = QMenu()
        m.addAction("Mostrar ventana", self.show_normal)
        self.tray_toggle = m.addAction("Iniciar traducción", self.toggle_running)
        m.addAction("Mostrar / ocultar traducciones", self.toggle_overlay)
        m.addSeparator()
        m.addAction("Salir", self.quit)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(lambda reason: self.show_normal()
                                    if reason == QSystemTrayIcon.Trigger else None)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def apply_theme(self) -> None:
        QApplication.instance().setStyleSheet(stylesheet(self.cfg.ui.font_size, self.cfg.ui.high_contrast))

    # ============================================================= source
    def _restore_source(self) -> None:
        try:
            self.source = resolve_source(self.cfg.source)
        except Exception:
            log.exception("No se pudo recuperar la fuente guardada")
            self.source = None
        self._update_source_label()

    def _update_source_label(self) -> None:
        if hasattr(self, "fan_label"):
            self._update_fan_label()
        self._update_source_text()

    def _update_source_text(self) -> None:
        if self.source is None:
            if self.cfg.source.kind == "window" and self.cfg.source.window_title:
                self.source_label.setText(f"«{self.cfg.source.window_title}» no está abierta ahora")
            else:
                self.source_label.setText("Sin elegir")
        else:
            prefix = "Pantalla" if self.source.kind == "monitor" else "Ventana"
            self.source_label.setText(f"{prefix}: {self.source.label}" if self.source.kind == "window"
                                      else self.source.title)

    def pick_source(self) -> None:
        dlg = SourcePicker(self)
        if dlg.exec() and dlg.chosen:
            self.source = dlg.chosen
            self.source.to_config(self.cfg.source)
            if self.source.kind == "window":
                self.cfg.glossary.game = game_id_for(self.source.process, self.source.title)
                self._fill_games()
            self.cfg.save()
            self.lookup_game()
            self._update_source_label()
            self._restart_if_running()

    def _on_region_preset(self, _index: int) -> None:
        key = self.region_combo.currentData()
        if key == "custom":
            self.select_region()
            return
        self.cfg.source.region_preset = key
        self.cfg.source.region = REGION_PRESETS[key][1]
        self.cfg.save()
        self._restart_if_running()

    def select_region(self) -> None:
        if self.source is None:
            self._restore_source()
        if self.source is None:
            self._warn("Primero elige qué capturar (pantalla o ventana).")
            return
        grabber = Grabber(self.source, self.cfg.source.capture_method)
        try:
            frame = grabber.grab(use_region=False)
        finally:
            grabber.close()
        if frame is None:
            self._warn("No se puede capturar la fuente ahora mismo (¿está minimizada?).")
            return
        current = self.cfg.source.region if self.cfg.source.region_preset == "custom" else None
        self._selector = RegionSelector(bgr_to_qimage(frame.image), frame.source_rect, current)
        self._selector.selected.connect(self._on_region_selected)
        self._selector.cancelled.connect(lambda: self.region_combo.setCurrentIndex(
            max(0, self.region_combo.findData(self.cfg.source.region_preset))))
        self._selector.show()

    def _on_region_selected(self, rel: list) -> None:
        full = rel[2] > 0.99 and rel[3] > 0.99
        self.cfg.source.region_preset = "full" if full else "custom"
        self.cfg.source.region = None if full else [round(v, 4) for v in rel]
        self.region_combo.setCurrentIndex(self.region_combo.findData(self.cfg.source.region_preset))
        self.cfg.save()
        self._restart_if_running()

    # ============================================================ running
    def toggle_running(self) -> None:
        if self.worker is not None:
            self.stop()
        else:
            self.start()

    def start(self) -> None:
        self._reading_from = ""
        if self.source is None:
            self._restore_source()
        if self.source is None:
            self._warn("Primero elige qué capturar (pantalla o ventana del juego).")
            return
        if self.cfg.translation.low_priority:
            win32.lower_process_priority()
        self._ensure_overlay()
        self._check_translator_key()
        source = copy.deepcopy(self.source)
        scfg = copy.deepcopy(self.cfg.source)
        scfg.capture_method = self._plan_stream_visibility(scfg.capture_method)
        tcfg = copy.deepcopy(self.cfg.translation)
        gcfg = copy.deepcopy(self.cfg.glossary)
        cache, glossary = self.cache, self.glossary
        from ..cloud import rank_of

        min_rank = rank_of(tcfg.translator)
        fan_index = FanIndex(self._fan_packs(), min_rank)
        community = self._community_setup()
        info = self.glossary.web_info(self.cfg.glossary.game) or {}
        titles = [self.game_title(), info.get("label", ""), info.get("query", ""), *(info.get("titles") or [])]
        ocfg = self.cfg.overlay
        make_plates = ocfg.mode == "inplace" and ocfg.match_game_style and ocfg.natural_background
        speech = True  # anotar diálogos y personajes (barato); la lectura solo si está activada
        cine_game = self.cfg.glossary.game if getattr(tcfg, "remember_cutscenes", True) else None
        if cine_game and self.input_watch is None:
            from ..platform.input_watch import InputWatcher

            self.input_watch = InputWatcher().start()
        watcher = self.input_watch

        def build(progress) -> TranslationPipeline:
            grabber = Grabber(source, scfg.capture_method, scfg.region)
            ocr = create_ocr(tcfg.ocr_engine, tcfg.source_lang)
            translator = create_translator(tcfg.translator, tcfg, progress=progress, game=gcfg.game)
            if hasattr(translator, "prepare"):
                # traductor local u Ollama: descarga el modelo si falta (con progreso en la barra de estado)
                translator.prepare(tcfg.source_lang, tcfg.target_lang)
            local = None

            def get_local():
                nonlocal local
                if local is None:
                    local = create_translator("local", tcfg, progress=progress)
                    local.prepare(tcfg.source_lang, tcfg.target_lang)
                return local

            fast = fallback = None
            live_note = ""
            if (tcfg.fast_first and translator.name not in ("local", "none")
                    and TRANSLATORS["local"].available()):
                try:
                    fast = get_local()  # al instante; la buena llega después y se queda en caché
                except Exception as exc:
                    log.warning("Sin traducción rápida local: %s", exc)
                    live_note = f"no se pudo preparar el traductor local ({exc})"
            if tcfg.live_typing and translator.name != "local" and fast is None and not live_note:
                if translator.name == "none":
                    live_note = ""
                elif not TRANSLATORS["local"].available():
                    live_note = "falta el componente del traductor local (vuelve a ejecutar install.bat)"
                elif not tcfg.fast_first:
                    live_note = "activa «Dos velocidades» en Ajustes → Traducción"
            if not tcfg.live_typing:
                live_note = ""
            if translator.online and tcfg.fallback_local and TRANSLATORS["local"].available():
                try:
                    fallback = get_local()
                except Exception as exc:  # sin reserva no pasa nada: se sigue con el principal
                    log.warning("Traductor local de reserva no disponible: %s", exc)
            view = GlossaryView(glossary, gcfg.game, auto_learn=gcfg.auto_learn, threshold=gcfg.threshold,
                                enabled=gcfg.enabled, lang=tcfg.source_lang)
            title = GameTitle(titles, tcfg.source_lang)
            # el nombre del juego tampoco se traduce dentro de las frases ("…de Ace Attorney…")
            view.extra_terms = {**{ph: None for ph in title.phrases}, **fan_index.glossary}
            service = TranslationService(translator, cache, tcfg.source_lang, tcfg.target_lang, view, fallback, fast,
                                         fan=fan_index)
            if gcfg.game:
                from ..translate.book import TranslationBook

                # libro de traducciones del juego: lo ya traducido (con su imagen) y tus correcciones
                service.book = TranslationBook(app_data_dir() / "referencia", gcfg.game, tcfg.source_lang,
                                               tcfg.target_lang)
                self._book = service.book
            progress("Traduciendo")
            # "de golpe": la traducción rápida provisional no se enseña, así que ni se calcula (va directo a la buena)
            service.defer_fast = bool(getattr(ocfg, "instant_text", True))
            pipeline = TranslationPipeline(grabber, ocr, service, tcfg)
            if community is not None:
                from ..cloud import CommunityUploader

                pipeline.community = CommunityUploader(resolve=service.best_cached, **community)
            pipeline.make_plates = make_plates
            # las cinemáticas se graban imagen a imagen con su propia captura (aparte del OCR, que tarda)
            pipeline.recorder_grabber = lambda: Grabber(source, scfg.capture_method, scfg.region, wgc_interval_ms=33)
            pipeline.track_templates = ocfg.mode == "inplace" and (ocfg.track_motion or make_plates)
            pipeline.speech = speech
            pipeline.game_title = title
            if cine_game:
                from ..layers.cutscene import CutsceneMemory

                pipeline.cutscenes = CutsceneMemory(app_data_dir() / "cinematicas", cine_game)
                pipeline.input_watch = watcher
            if live_note:
                pipeline.live_note = ("Traducción en directo no disponible: " + live_note +
                                      ". El texto se traducirá cuando termine de escribirse.")
            return pipeline

        self.worker = PipelineWorker(build, tcfg.interval_ms)
        # Solo hace falta filtrar el propio texto si el OCR puede verlo (overlay visible y captura de pantalla)
        self.worker.filter_own_output = (self.overlay is not None and self._capture_mode != "wgc"
                                         and (self.overlay.excluded is False or self.overlay.capture_visible))
        self.worker.mask_provider = lambda: win32.visible_parts(list(self._own_hwnds))
        if self.cfg.translation.pause_when_unfocused and source.kind == "window":
            game_hwnd = source.hwnd
            self.worker.active_provider = lambda: win32.is_game_foreground(game_hwnd)
        self.worker.result.connect(self._on_result)
        self._start_tracker(source, scfg.capture_method)
        self._start_font_matcher()
        self._start_narrator()
        self.worker.status.connect(self._set_status)
        self.worker.failed.connect(self._on_failed)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()
        self._ensure_subtitles()
        self._set_running_ui(True)
        self.lookup_game()

    # ============================================================ comunidad
    def _community_url(self) -> str:
        from ..cloud import COMMUNITY_URL

        return (self.cfg.community.url or COMMUNITY_URL).strip()

    def _community_setup(self) -> dict | None:
        """Pregunta una vez si compartir, descarga las traducciones de la comunidad y prepara el envío."""
        url = self._community_url()
        c = self.cfg.community
        if not url or self.cfg.translation.translator == "none":
            return None
        if not c.client_id:
            import uuid

            c.client_id = uuid.uuid4().hex
            self.cfg.save()
        if c.share is None:
            answer = QMessageBox.question(
                self, "Compartir traducciones",
                "¿Quieres compartir automáticamente lo que traduzcas para que otras personas puedan jugar a este "
                "juego ya traducido, sin esperar a la traducción en directo?\n\n"
                "Se envía la traducción de cada texto y una huella del texto original (no el texto del juego), "
                "el nombre del juego y un identificador aleatorio de esta instalación. Nunca capturas, ni textos "
                "que parezcan datos personales.\n\nPuedes cambiarlo cuando quieras en Ajustes → Comunidad.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
            c.share = answer == QMessageBox.Yes
            self.cfg.save()
        game, title, qid, process = self._game_identity()
        if c.download:
            self._download_community(url, game or process, title, process, qid)
        if not c.share:
            return None
        from ..config import app_data_dir

        return {"base_url": url, "client_id": c.client_id,
                "game": {"id": game or process or "general", "title": title, "process": process, "qid": qid},
                "src": self.cfg.translation.source_lang, "tgt": self.cfg.translation.target_lang,
                "state_path": app_data_dir() / "community_sent.json"}

    def _download_community(self, url: str, game_id: str, title: str, process: str, qid: str) -> None:
        import threading

        from ..cloud import fetch_pack

        src = self.cfg.translation.source_lang if self.cfg.translation.source_lang != "auto" else "en"
        tgt = self.cfg.translation.target_lang

        def run():
            try:
                data = fetch_pack(url, game_id, src, tgt)
            except Exception as exc:
                log.info("No se pudieron descargar las traducciones de la comunidad: %s", exc)
                return
            if not data:
                return
            g = data.setdefault("game", {})
            # que el paquete se reconozca con este mismo juego aunque el servidor tenga otro título
            g["process"] = list(dict.fromkeys((g.get("process") or []) + ([process] if process else [])
                                              + ([game_id] if game_id else [])))
            g.setdefault("title", title)
            try:
                pack = self.fan_store.install(data)
            except Exception as exc:
                log.warning("Paquete de la comunidad no válido: %s", exc)
                return
            self.community_ready.emit(pack.id)

        threading.Thread(target=run, name="community-download", daemon=True).start()

    def _on_community_ready(self, pack_id: str) -> None:
        from ..cloud import rank_of

        pack = self.fan_store.get(pack_id)
        self._update_fan_label()
        pipeline = getattr(self.worker, "pipeline", None) if self.worker is not None else None
        if pipeline is not None:
            pipeline.service.fan = FanIndex(self._fan_packs(), rank_of(self.cfg.translation.translator))
        if pack is not None:
            self.statusBar().showMessage(f"Traducciones de la comunidad: {len(pack.lines)} textos de este juego "
                                         "ya traducidos por otros jugadores (no hace falta traducirlos).", 10000)

    def _translator_label(self) -> str:
        cls = TRANSLATORS.get(self.cfg.translation.translator)
        return cls.label.split(" (")[0] if cls is not None else self.cfg.translation.translator

    def _check_translator_key(self) -> bool:
        """Avisa (en rojo, sin esconderlo en el registro) si el traductor elegido no tiene su clave."""
        name = missing_key(self.cfg.translation)
        if name:
            self.set_warning("translator", f"{name} no tiene clave API, así que NO se está usando: lo que ves es el "
                             "traductor local (más literal con las expresiones). Pon la clave en Ajustes → "
                             "Traducción o elige otro traductor.")
        else:
            self.set_warning("translator", "")
        return not name

    def stop(self, status: str = "Detenido") -> None:
        """Detiene la traducción AL MOMENTO: los hilos se avisan y terminan solos en segundo plano.

        Antes se esperaba a que acabaran (hasta 5 s por hilo) y, si el juego se había cerrado, la captura podía
        tardar mucho en soltarse: la ventana no respondía y no dejaba detener ni cerrar la app.
        """
        for key in ("capture", "live", "translator", "voice"):
            self.set_warning(key, "")
        threads = []
        if self.tracker is not None:
            self.tracker.stop()
            threads.append(self.tracker)
            self.tracker = None
        if self.font_matcher is not None:
            threads.append(self.font_matcher.close())
            self.font_matcher = None
        if self.narrator is not None:
            self.narrator.stop()
        if self.input_watch is not None:
            self.input_watch.close()
            self.input_watch = None
        if self._debug_rec is not None:
            self._stop_debug("Traducción detenida")
        w, self.worker = self.worker, None
        self._ensure_subtitles()   # sin traducción en marcha, el panel de subtítulos se quita
        if w is not None:
            w.stop()
            threads.append(w)
        for t in threads:
            if t is None or t.isFinished():
                continue
            for sig in ("result", "status", "failed", "moved", "gone", "seen"):
                try:
                    getattr(t, sig).disconnect()  # que no llegue nada tarde al overlay
                except (AttributeError, RuntimeError, TypeError):
                    pass
            self._retiring.append(t)
            t.finished.connect(self._reap_threads)
        if self.overlay:
            self.overlay.clear()
        self._set_running_ui(False)
        self._set_status(status)

    def _reap_threads(self) -> None:
        self._retiring = [t for t in self._retiring if not t.isFinished()]

    def _watch_game(self) -> None:
        """Si se cierra el juego, se detiene la traducción sola (en vez de quedarse esperando su ventana)."""
        if (self.worker is not None and self.source is not None and self.source.kind == "window"
                and IS_WINDOWS and not win32.is_window(self.source.hwnd)):
            self.stop("El juego se ha cerrado: traducción detenida")

    def _restart_if_running(self) -> None:
        if self.worker is not None:
            self.stop()
            self.start()

    def _on_worker_finished(self) -> None:
        if self.worker is not None and self.worker.isFinished():
            self.worker = None
            self._set_running_ui(False)

    def _on_failed(self, msg: str) -> None:
        self._set_running_ui(False)
        self.worker = None
        self._warn(f"No se pudo iniciar la traducción:\n\n{msg}")
        self._set_status("Error al iniciar")

    def _on_result(self, res: StepResult) -> None:
        if self.narrator is not None and self.cfg.voice.enabled:
            self.narrator.feed(res)
            self.set_warning("voice", self.narrator.error)
        if getattr(self, "font_matcher", None) is not None:
            for it in res.items:
                st = it.style
                if st is not None and st.sample is not None:
                    self.font_matcher.offer(st.sig, st.sample, st.sample_ink_h, st.line_h, st.sample_text)
        if self.overlay and not self.overlay_hidden:
            self.overlay.update_result(res)
            if self.subtitles is not None:
                self.subtitles.feed(res)
        if self._debug_rec is not None:
            self._debug_overlay(res)
        if res.learned:
            names = ", ".join(f"«{t}»" for t in res.learned)
            self.statusBar().showMessage(
                f"Aprendido como término del juego: {names}. No se traducirá "
                "(puedes cambiarlo en Glosario del juego).", 10000)
        self.set_warning("live", res.live_note)
        if res.upgrade_error:
            self.set_warning("translator", f"No llega la traducción de {self._translator_label()}: {res.upgrade_error}. "
                             "Mientras, se ve la traducción local (más literal).")
        elif self._check_translator_key():
            pass
        if self.tracker is not None and not res.paused:
            # la foto de cada texto viene de la misma imagen que leyó el OCR (no de una posterior)
            self.tracker.set_targets([(it.key, it.rect, it.style.track_tpl if it.style is not None else None)
                                      for it in res.items if it.translation])
            self.tracker.set_plates([(it.key, it.style.plate, it.style.plate_alpha, it.style.plate_rect,
                                      it.style.plate_anchor)
                                     for it in res.items if it.translation and it.style is not None
                                     and it.style.plate is not None and it.style.plate_alpha is not None])
        if res.paused:
            self._set_status(res.status)
            return
        if (res.capture_method and res.capture_method != "wgc" and self._capture_mode == "wgc"
                and self.overlay is not None and self.overlay.capture_visible):
            # WGC no funcionó con este juego: se vuelve a ocultar el overlay para no leerlo
            self._capture_mode = res.capture_method
            if isinstance(self.overlay, InplaceOverlay):
                self.overlay.set_capture_visible(False)
            elif self.worker is not None:
                self.worker.filter_own_output = True
            self.statusBar().showMessage("Este juego no permite la captura de ventana (Windows Graphics Capture): "
                                         "las traducciones dejan de verse en el stream.", 12000)
        if res.error or res.status:
            self._set_status(res.error or res.status)
            return
        if res.notice:
            self.statusBar().showMessage(res.notice, 5000)
        if res.capture_method:
            self._reading_from = res.capture_method
        pending = sum(1 for it in res.items if it.translation is None and not it.stuck)
        parts = [f"{len(res.items)} textos en pantalla"]
        how = {"wgc": "leyendo la ventana del juego", "screen": "leyendo la pantalla",
               "printwindow": "leyendo la ventana (PrintWindow)"}.get(getattr(self, "_reading_from", ""), "")
        if how:
            parts.insert(0, how[0].upper() + how[1:])
        if pending:
            parts.append(f"{pending} esperando a que el texto se estabilice")
        if res.ocr_ms:
            parts.append(f"lectura {res.ocr_ms:.0f} ms")
        if res.translate_ms:
            parts.append(f"traducción {res.translate_ms:.0f} ms")
        if res.requests:
            parts.append(f"{res.requests} peticiones de traducción")
        if res.improving:
            parts.append(f"mejorando {res.improving} en segundo plano")
        uploader = getattr(getattr(self.worker, "pipeline", None), "community", None) if self.worker else None
        if uploader is not None and uploader.sent_total:
            parts.append(f"{uploader.sent_total} compartidas con la comunidad")
        self._set_status(" · ".join(parts))

    def _set_running_ui(self, running: bool) -> None:
        self.run_btn.setText("■  Detener traducción" if running else "▶  Iniciar traducción")
        self.run_btn.setProperty("running", "true" if running else "false")
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
        if hasattr(self, "tray_toggle"):
            self.tray_toggle.setText("Detener traducción" if running else "Iniciar traducción")

    def _set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def _refresh_own_windows(self) -> None:
        if not IS_WINDOWS or self.worker is None:
            return
        from .subtitles import SubtitleLog

        # El panel de subtítulos no se tapa si la captura no lo ve (WGC, u oculto de las capturas): taparlo borraría
        # el texto del juego que haya debajo (con el panel abajo, el cuadro de diálogo entero)
        self._own_hwnds = [int(w.winId()) for w in QApplication.topLevelWidgets()
                           if w.isVisible() and not isinstance(w, (OverlayBase, RegionSelector, OneHandPanel, GazeBoard))
                           and not (isinstance(w, SubtitleLog) and (w.excluded or self._capture_mode == "wgc"))]
        self._fs_checks += 1
        if self._fs_checks % 4 == 0:  # cada 2 s
            exclusive = win32.exclusive_fullscreen_running()
            self.set_warning("fullscreen",
                             "El juego está en pantalla completa EXCLUSIVA: Windows no deja dibujar nada encima. "
                             "En las opciones de vídeo del juego elige «Ventana sin bordes» (Borderless) o «Ventana»."
                             if exclusive else "")

    def _start_narrator(self) -> None:
        """Lectura en voz alta de los diálogos (se crea siempre; solo habla si está activada)."""
        from ..voice import Narrator, SpeakerBook

        if self.speakers is None:
            self.speakers = SpeakerBook(app_data_dir() / "voices.json")
        info = self.glossary.web_info(self.cfg.glossary.game) or {}
        wikis = list(info.get("wikis") or [])
        if self.narrator is not None:
            self.narrator.close()
        self.narrator = Narrator(self.cfg.voice, self.speakers, self.cfg.glossary.game,
                                 self.cfg.translation.target_lang, wikis,
                                 source_lang=self.cfg.translation.source_lang,
                                 translating=self.cfg.translation.translator != "none")

    def _sync_voice_combo(self) -> None:
        v = self.cfg.voice
        self.voice_combo.blockSignals(True)
        self.voice_combo.setCurrentIndex(max(0, self.voice_combo.findData(v.read if v.enabled else "off")))
        self.voice_combo.blockSignals(False)

    def _on_voice_combo(self) -> None:
        choice = self.voice_combo.currentData()
        v = self.cfg.voice
        v.enabled = choice != "off"
        if choice != "off":
            v.read = choice
        self.cfg.save()
        if self.narrator is not None:
            self.narrator.cfg = v
            self.narrator._spoken.clear()
            if not v.enabled:
                self.narrator.stop()
                self.set_warning("voice", "")

    def _side_on(self) -> bool:
        o = self.cfg.overlay
        return getattr(o, "subtitle_panel", "off") != "off" or bool(getattr(o, "quick_catch", True))

    def _set_side(self, on: bool) -> None:
        """Frases a un lado (las rápidas o el panel de subtítulos): sí / no."""
        o = self.cfg.overlay
        if on == self._side_on():
            return
        if on:
            o.quick_catch = True
        else:
            o.quick_catch = False
            o.subtitle_panel = "off"
        self.cfg.save()
        self._ensure_subtitles()
        self.statusBar().showMessage("Frases rápidas a un lado: activadas" if on
                                     else "Frases rápidas a un lado: desactivadas", 4000)

    def toggle_side(self) -> None:
        self.side_check.setChecked(not self.side_check.isChecked())

    def toggle_voice(self) -> None:
        self.cfg.voice.enabled = not self.cfg.voice.enabled
        self._sync_voice_combo()
        self.cfg.save()
        if not self.cfg.voice.enabled and self.narrator is not None:
            self.narrator.stop()
            self.set_warning("voice", "")
        self.statusBar().showMessage("Lectura en voz alta activada" if self.cfg.voice.enabled
                                     else "Lectura en voz alta desactivada", 4000)

    def _start_font_matcher(self) -> None:
        """Imitar la letra del juego: busca la fuente instalada más parecida a cada estilo de texto."""
        if self.font_matcher is not None:
            self.font_matcher.close()
        self.font_matcher = None
        if self.overlay is None:
            return
        self.overlay.font_matcher = None
        if not (self.cfg.overlay.mode == "inplace" and self.cfg.overlay.match_game_style
                and self.cfg.overlay.match_font):
            return
        from ..config import app_data_dir
        from .fontmatch import FontMatcher

        self.font_matcher = FontMatcher(self.cfg.glossary.game, app_data_dir() / "fonts.json")
        self.font_matcher.matched.connect(lambda *_: self.overlay.update() if self.overlay else None)
        self.overlay.font_matcher = self.font_matcher

    def _start_tracker(self, source, method: str) -> None:
        """Seguimiento rápido del texto que se mueve (solo tiene sentido en el modo «Encima del texto»)."""
        o = self.cfg.overlay
        natural = o.match_game_style and o.natural_background
        if not (o.mode == "inplace" and (o.track_motion or natural)):
            return
        self.tracker = TrackerWorker(lambda: Grabber(source, method, None, wgc_interval_ms=16), fps=30)
        self.tracker.track_moves = o.track_motion
        if self.cfg.translation.pause_when_unfocused and source.kind == "window":
            hwnd = source.hwnd
            self.tracker.active_provider = lambda: win32.is_game_foreground(hwnd)
        # Solo se puede saber que un texto "desapareció" si la captura no ve el propio overlay
        self.tracker.gone_allowed = lambda: (self.overlay is not None and self.overlay.excluded is True
                                             and not self.overlay.capture_visible)
        self.tracker.moved.connect(lambda moves: self.overlay.apply_moves(moves) if self.overlay else None)
        self.tracker.gone.connect(lambda keys: self.overlay.apply_gone(keys) if self.overlay else None)
        self.tracker.seen.connect(lambda keys: self.overlay.apply_seen(keys) if self.overlay else None)
        self.tracker.plates.connect(lambda p: self.overlay.apply_plates(p)
                                    if isinstance(self.overlay, InplaceOverlay) else None)
        self.tracker.start()

    def set_warning(self, key: str, text: str) -> None:
        """Avisos persistentes (rojo) bajo el estado; cada uno con su clave para no pisarse."""
        if text:
            self._warnings[key] = text
        else:
            self._warnings.pop(key, None)
        self.warn_label.setText("\n\n".join(self._warnings.values()))
        self.warn_label.setVisible(bool(self._warnings))

    def _on_foreground_changed(self, _hwnd: int) -> None:
        if (self.overlay is not None and self.worker is not None and self.source is not None
                and self.source.kind == "window" and self.cfg.translation.pause_when_unfocused
                and not win32.is_game_foreground(self.source.hwnd)):
            self.overlay.clear()  # al cambiar de ventana se ocultan las traducciones al instante
            if self.narrator is not None:
                self.narrator.stop()
            return
        if self.overlay is not None and self.overlay.isVisible():
            self.overlay.keep_on_top()
            QTimer.singleShot(150, self.overlay.keep_on_top)  # el juego a veces se reafirma justo después
            QTimer.singleShot(600, self.overlay.keep_on_top)

    def save_snapshot(self) -> None:
        """Imagen del juego + lo que dibuja el overlay, para enseñar exactamente lo que se ve."""
        if self.source is None:
            self._restore_source()
        if self.source is None:
            self._warn("Primero elige qué capturar.")
            return
        grabber = Grabber(self.source, self.cfg.source.capture_method)
        try:
            frame = grabber.grab(use_region=False)
        finally:
            grabber.close()
        if frame is None:
            self._warn("No se puede capturar la fuente ahora mismo.")
            return
        img = bgr_to_qimage(frame.image)
        sx, sy, sw, sh = frame.source_rect
        if self.overlay is not None and self.overlay.isVisible():
            pm = self.overlay.grab()
            rect = win32.window_rect(int(self.overlay.winId())) if IS_WINDOWS else None
            if rect is None:
                dpr = self.overlay.devicePixelRatioF() or 1.0
                g = self.overlay.geometry()
                rect = (int(g.x() * dpr), int(g.y() * dpr), int(g.width() * dpr), int(g.height() * dpr))
            painter = QPainter(img)
            painter.drawPixmap(QRect(rect[0] - frame.left, rect[1] - frame.top, rect[2], rect[3]), pm)
            painter.end()
        folder = Path.home() / "Pictures" / APP_NAME.replace(" ", "")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / time.strftime("captura-%Y%m%d-%H%M%S.png")
        img.save(str(path))
        self.statusBar().showMessage(f"Captura guardada en {path}", 10000)
        log.info("Captura con traducciones guardada en %s", path)

    def test_overlay(self) -> None:
        if self.source is None:
            self._restore_source()
        self._ensure_overlay()
        if isinstance(self.overlay, InplaceOverlay) and self.source is not None:
            rect = source_rect(self.source)
            if rect:
                self.overlay.cover(rect)
        self.overlay.show()
        self.overlay.keep_on_top()
        self.overlay.show_test(5.0)
        if self.worker is None:
            QTimer.singleShot(5300, lambda: self.overlay.hide() if self.worker is None and self.overlay
                              and not getattr(self.overlay, "edit_mode", False) else None)
        self.statusBar().showMessage("Mira el juego: debería verse «Hiladia se ve encima del juego». "
                                     "Si no aparece, el juego está tapando el overlay.", 8000)

    # ============================================================ overlay
    def _ensure_subtitles(self) -> None:
        """Panel de subtítulos (Ajustes → Apariencia): se crea, se cambia o se quita según los ajustes."""
        from .subtitles import SubtitleLog

        o = self.cfg.overlay
        side = getattr(o, "subtitle_panel", "off")
        if side == "off" and getattr(o, "quick_catch", True):
            side = "auto"   # solo las frases que pasan demasiado rápido, en una franja libre
        if side == "off" or self.worker is None:
            if self.subtitles is not None:
                self.subtitles.close()
                self.subtitles.deleteLater()
                self.subtitles = None
            return
        if self.subtitles is not None and self.subtitles.side == side:
            self.subtitles.seconds = float(o.subtitle_seconds)
            return
        if self.subtitles is not None:
            self.subtitles.close()
            self.subtitles.deleteLater()
        self.subtitles = SubtitleLog(side, o.subtitle_seconds, 4, o.font_family, max(14, o.font_size))
        self.subtitles.show()

    def _ensure_overlay(self) -> None:
        want = PanelOverlay if self.cfg.overlay.mode == "panel" else InplaceOverlay
        if isinstance(self.overlay, want):
            self.overlay.target_hwnd = self.source.hwnd if self.source and self.source.kind == "window" else 0
            if not self.overlay_hidden:
                self.overlay.show()
            return
        if self.overlay is not None:
            self.overlay.close()
            self.overlay.deleteLater()
        self.overlay = want(self.cfg.overlay)
        self.overlay.capture_excluded.connect(self._on_capture_excluded)
        self.overlay.target_hwnd = self.source.hwnd if self.source and self.source.kind == "window" else 0
        if isinstance(self.overlay, PanelOverlay):
            self.overlay.geometry_committed.connect(self._on_panel_geometry)
            self.overlay.edit_mode_changed.connect(self._on_edit_mode_changed)
        self.move_btn.setEnabled(isinstance(self.overlay, PanelOverlay))
        if not self.overlay_hidden:
            self.overlay.show()

    def _plan_stream_visibility(self, method: str) -> str:
        """Decide cómo leer el juego y si el overlay puede verse en Discord/OBS sin que la app lo lea."""
        if method in ("auto", "wgc"):
            # Leer el CONTENIDO de la ventana del juego (WGC): el OCR ve siempre el texto original de debajo,
            # nunca la traducción, aunque Windows no consiga ocultar el overlay de las capturas.
            method = "wgc" if self.source.kind == "window" and wgc_available() else "screen"
        self._capture_mode = method
        visible = False
        note = ""
        if self.cfg.overlay.show_in_streams:
            if method == "wgc" or (self.source.kind == "window" and wgc_available()):
                method, visible = "wgc", True  # lee solo la ventana del juego: el overlay no le estorba
                self._capture_mode = "wgc"
            elif self.cfg.overlay.mode == "panel":
                visible = True  # el panel se ve; la app filtra su propio texto
            elif self.source.kind != "window":
                note = ("Para que las traducciones se vean en el stream en modo «Encima del texto», elige la "
                        "VENTANA del juego en vez de la pantalla entera.")
            else:
                note = ("Para que se vean en el stream falta el componente «windows-capture» "
                        "(vuelve a ejecutar install.bat).")
        if self.overlay is not None:
            self.overlay.set_capture_visible(visible)
        if note:
            self.statusBar().showMessage(note, 12000)
        return method

    def _on_capture_excluded(self, ok: bool) -> None:
        if self.worker is not None:
            self.worker.filter_own_output = not ok and self._capture_mode != "wgc"
        if not ok and self._capture_mode != "wgc" and self.overlay is not None and not self.overlay.capture_visible:
            # Leyendo la pantalla y sin poder ocultar el overlay: la app vería su propia traducción
            self.set_warning("capture", "Windows no permite ocultar las traducciones de la captura de pantalla, así "
                             "que la app podría leerlas en vez del texto original. Elige la VENTANA del juego (no la "
                             "pantalla entera) para que lea siempre el texto de debajo.")
        if not ok and self.overlay is not None and not self.overlay.allow_capture():
            self.statusBar().showMessage("Aviso: este Windows no permite ocultar el overlay de la captura; "
                                         "se filtrará su texto para no traducirlo dos veces.", 10000)

    def _on_mode_changed(self) -> None:
        self.cfg.overlay.mode = self.mode_combo.currentData()
        self.cfg.save()
        self.move_btn.setEnabled(self.cfg.overlay.mode == "panel")
        if self.overlay is not None:
            self._ensure_overlay()
        pipeline = getattr(self.worker, "pipeline", None) if self.worker is not None else None
        if pipeline is not None:
            o = self.cfg.overlay
            pipeline.make_plates = o.mode == "inplace" and o.match_game_style and o.natural_background
            pipeline.service.defer_fast = bool(getattr(o, "instant_text", True))
            pipeline.track_templates = self.tracker is not None
            if self.tracker is not None:
                self.tracker.track_moves = o.track_motion
        self._ensure_subtitles()

    def toggle_overlay(self) -> None:
        self.overlay_hidden = not self.overlay_hidden
        if self.overlay:
            self.overlay.setVisible(not self.overlay_hidden)
            if self.overlay_hidden:
                self.overlay.clear()
        self.statusBar().showMessage("Traducciones ocultas" if self.overlay_hidden else "Traducciones visibles", 3000)

    def toggle_original(self) -> None:
        self.cfg.overlay.show_original = not self.cfg.overlay.show_original
        self.cfg.save()
        if self.overlay:
            self.overlay.apply_style(self.cfg.overlay)

    def _on_move_toggled(self, on: bool) -> None:
        if self.cfg.overlay.mode != "panel":
            self.move_btn.setChecked(False)
            return
        self._ensure_overlay()
        if isinstance(self.overlay, PanelOverlay):
            self.overlay.set_edit_mode(on)

    def _on_edit_mode_changed(self, on: bool) -> None:
        self.move_btn.blockSignals(True)
        self.move_btn.setChecked(on)
        self.move_btn.setText("Terminar de mover" if on else "Mover / redimensionar panel")
        self.move_btn.blockSignals(False)
        if not on and self.worker is None and self.overlay is not None:
            self.overlay.hide()

    def _on_panel_geometry(self, geom: list) -> None:
        self.cfg.overlay.panel_geometry = [int(v) for v in geom]
        self.cfg.save()

    # ============================================================ glossary
    def _fill_games(self) -> None:
        current = self.cfg.glossary.game
        self.game_combo.blockSignals(True)
        self.game_combo.clear()
        for g in dict.fromkeys([current, *self.glossary.games()]):
            self.game_combo.addItem(g)
        self.game_combo.setCurrentText(current)
        self.game_combo.blockSignals(False)

    def _on_game_changed(self) -> None:
        game = self.game_combo.currentText().strip()
        if not game or game == self.cfg.glossary.game:
            return
        self.cfg.glossary.game = game
        self.cfg.save()
        self._update_fan_label()
        self._restart_if_running()

    def game_title(self) -> str:
        """Nombre con el que buscar el juego: el título de su ventana o el nombre del glosario."""
        if self.source is not None and self.source.kind == "window":
            return self.source.title
        game = self.cfg.glossary.game
        info = self.glossary.web_info(game)
        return (info or {}).get("query") or ("" if game == "General" else game)

    def lookup_game(self, force: bool = False, title: str | None = None) -> None:
        """Busca en internet los nombres del juego (una vez cada 30 días por juego) sin bloquear nada."""
        gcfg = self.cfg.glossary
        title = (title or self.game_title()).strip()
        if not title or (not force and not gcfg.web_lookup):
            return
        game = gcfg.game
        if not force and (not self.glossary.needs_web_lookup(game) or game in self._lookup_tried):
            return
        if self._lookup_thread is not None and self._lookup_thread.isRunning():
            return
        self._lookup_tried.add(game)
        t = WebLookupThread(title, self.cfg.translation.source_lang, self.cfg.translation.target_lang, self)
        t.progress.connect(lambda m: self.statusBar().showMessage(m, 8000))
        t.failed.connect(lambda m: self.statusBar().showMessage(m, 10000))

        def done(info) -> None:
            n = self.glossary.add_web_terms(game, info.terms, {"query": info.query, "qid": info.qid,
                                                              "label": info.label, "wikis": info.fandom_wikis,
                                                              "titles": getattr(info, "titles", [])})
            pipeline = getattr(self.worker, "pipeline", None) if self.worker is not None else None
            if pipeline is not None and getattr(info, "titles", None):
                pipeline.game_title = GameTitle([self.game_title(), info.label, *info.titles],
                                                self.cfg.translation.source_lang)
            people = {t.term: t.gender for t in info.terms if getattr(t, "gender", "")}
            if people:
                from ..voice import SpeakerBook

                if self.speakers is None:
                    self.speakers = SpeakerBook(app_data_dir() / "voices.json")
                self.speakers.add_known(game, people, "wikidata")
            if self.narrator is not None and info.fandom_wikis:
                self.narrator.wikis = list(info.fandom_wikis)
            name = info.label or info.query
            self.statusBar().showMessage(f"Hiladia conoce ya {n} nombres de «{name}» (personajes, lugares "
                                         "y conceptos): no se traducirán.", 12000)
            self.lookup_finished.emit(game)

        t.found.connect(done)
        self._lookup_thread = t
        t.start()

    # ============================================================ fan
    def _game_identity(self) -> tuple[str, str, str, str]:
        game = self.cfg.glossary.game
        qid = (self.glossary.web_info(game) or {}).get("qid", "")
        process = self.source.process if self.source is not None and self.source.kind == "window" else ""
        return game, self.game_title(), qid, process

    def _fan_packs(self) -> list:
        game, title, qid, process = self._game_identity()
        return self.fan_store.packs_for(game_id=game or process, title=title, qid=qid,
                                        target_lang=self.cfg.translation.target_lang)

    def _update_fan_label(self) -> None:
        packs = self._fan_packs()
        if packs:
            self.fan_label.setText(", ".join(f"{p.name} ({len(p.lines)} líneas)" for p in packs))
        else:
            self.fan_label.setText("Ninguna activa para este juego")

    def open_fan(self) -> None:
        game, title, qid, process = self._game_identity()
        dlg = FanDialog(self.fan_store, self.glossary, self.cache, self.cfg, game, title, qid, process, self)
        dlg.exec()
        if dlg.changed:
            self.cfg.save()
            self._update_fan_label()
            self._restart_if_running()

    def open_book(self) -> None:
        """Lo traducido del juego (original, traducción e imagen): para revisarlo y corregirlo."""
        from ..translate.book import TranslationBook
        from .book_dialog import BookDialog

        game = self.cfg.glossary.game
        if not game:
            self._warn("Primero elige el juego (Glosario del juego).")
            return
        t = self.cfg.translation
        book = self._book if (self._book is not None and self.worker is not None) else \
            TranslationBook(app_data_dir() / "referencia", game, t.source_lang, t.target_lang)
        BookDialog(book, game, self).exec()

    def open_glossary(self) -> None:
        GlossaryDialog(self.glossary, self.cfg.glossary.game, self).exec()
        self._fill_games()
        # Los cambios del glosario se aplican solos: el pipeline detecta la nueva versión

    # ============================================================ hotkeys
    def _register_hotkeys(self) -> None:
        bindings = {k: getattr(self.cfg.hotkeys, k) for k in HOTKEY_LABELS}
        failed = self.hotkeys.start(bindings)
        lines = [f"{HOTKEY_LABELS[k]}: {v}" for k, v in bindings.items()]
        text = "Atajos globales — " + " · ".join(lines)
        if not IS_WINDOWS:
            text = "Los atajos globales solo están disponibles en Windows."
        elif failed:
            text += "\nNo se pudieron registrar: " + "; ".join(failed)
        self.hotkey_label.setText(text)

    def _on_hotkey(self, action: str) -> None:
        if action == "toggle_overlay":
            self.toggle_overlay()
        elif action == "toggle_running":
            self.toggle_running()
        elif action == "edit_panel":
            self.move_btn.setChecked(not self.move_btn.isChecked())
        elif action == "select_region":
            self.select_region()
        elif action == "toggle_original":
            self.toggle_original()
        elif action == "save_snapshot":
            self.save_snapshot()
        elif action == "toggle_voice":
            self.toggle_voice()
        elif action == "toggle_side":
            self.toggle_side()
        elif action == "debug_record":
            self.debug_btn.setChecked(not self.debug_btn.isChecked())
        elif action == "debug_mark":
            if self._debug_rec is not None:
                self._debug_rec.mark()
                self.statusBar().showMessage("Marcado: aquí ha pasado algo raro (se apunta en la depuración)", 4000)
            else:
                self.statusBar().showMessage("Para marcar un momento, primero pulsa «Grabar depuración».", 6000)

    def clear_cutscenes(self) -> None:
        """Empieza de cero lo aprendido del juego: las cinemáticas grabadas y las frases ya vistas (las que sirven
        para reconocer una frase a medio escribir). Útil si se guardaron mal con una versión anterior."""
        import shutil

        from ..layers.cutscene import game_slug

        game = self.cfg.glossary.game
        if not game:
            self._warn("Primero elige el juego (Glosario del juego).")
            return
        folder = app_data_dir() / "cinematicas" / game_slug(game)
        answer = QMessageBox.question(
            self, APP_NAME, f"¿Borrar las cinemáticas guardadas y las frases ya vistas de «{game}»? Se volverán a "
            "aprender al jugar. (Las traducciones y el glosario no se tocan.)",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        running = self.worker is not None
        if running:
            self.stop("Borrando lo aprendido del juego…")
        shutil.rmtree(folder, ignore_errors=True)
        n = self.glossary.forget_lines(game)
        self.statusBar().showMessage(f"Borradas las cinemáticas y {n} frases vistas de {game}.", 8000)
        log.info("Borrado lo aprendido de %s: cinemáticas (%s) y %d frases", game, folder, n)
        if running:
            QTimer.singleShot(800, self.start)

    # ============================================================ depuración
    def _debug_root(self) -> Path:
        return app_data_dir() / "depuracion"

    def _on_debug_toggled(self, on: bool) -> None:
        if on:
            self._start_debug()
        else:
            self._stop_debug()

    def _start_debug(self) -> None:
        if self._debug_rec is not None:
            return
        if self.worker is None:
            self.debug_btn.blockSignals(True)
            self.debug_btn.setChecked(False)
            self.debug_btn.blockSignals(False)
            self._warn("Inicia la traducción primero: la depuración graba lo que el programa lee del juego.")
            return
        from ..layers.debugrec import DebugRecorder

        folder = self._debug_root() / time.strftime("%Y%m%d-%H%M%S")
        self._debug_rec = DebugRecorder(folder)
        self.worker.debug = self._debug_rec
        self.debug_btn.setText("■  Parar depuración (grabando…)")
        self.statusBar().showMessage(f"Grabando depuración en {folder}", 8000)
        log.info("Grabación de depuración en %s", folder)

    def _stop_debug(self, reason: str = "") -> None:
        rec, self._debug_rec = self._debug_rec, None
        if self.worker is not None:
            self.worker.debug = None
        self.debug_btn.blockSignals(True)
        self.debug_btn.setChecked(False)
        self.debug_btn.blockSignals(False)
        self.debug_btn.setText("●  Grabar depuración")
        if rec is None:
            return
        import threading

        def finish() -> None:
            folder = rec.close()
            log.info("Depuración terminada: %d imágenes en %s", rec.count, folder)
            if IS_WINDOWS and rec.count:
                try:
                    os.startfile(str(folder))   # se abre la carpeta para poder enviar las imágenes
                except OSError:
                    pass

        threading.Thread(target=finish, name="debug-close", daemon=True).start()
        msg = f"Depuración guardada ({rec.count} imágenes) en {rec.root}"
        self.statusBar().showMessage((reason + ". " if reason else "") + msg, 15000)

    def _open_debug_folder(self) -> None:
        folder = self._debug_root()
        folder.mkdir(parents=True, exist_ok=True)
        if IS_WINDOWS:
            try:
                os.startfile(str(folder))
            except OSError as exc:
                self._warn(f"No se pudo abrir la carpeta: {exc}")
        else:
            self.statusBar().showMessage(str(folder), 10000)

    def _debug_overlay(self, res: StepResult) -> None:
        """Pone lo que dibuja el overlay encima de la imagen de depuración (lo que ve el jugador)."""
        rec = self._debug_rec
        if rec is None:
            return
        if rec.full:
            self._stop_debug("Límite de imágenes alcanzado")
            return
        self.debug_btn.setText(f"■  Parar depuración ({rec.count})")
        if res.debug_seq is None or self.overlay is None or not self.overlay.isVisible():
            return
        try:
            import numpy as np
            from PySide6.QtGui import QImage

            pm = self.overlay.grab()
            rect = win32.window_rect(int(self.overlay.winId())) if IS_WINDOWS else None
            if rect is None:
                dpr = self.overlay.devicePixelRatioF() or 1.0
                g = self.overlay.geometry()
                rect = (int(g.x() * dpr), int(g.y() * dpr), int(g.width() * dpr), int(g.height() * dpr))
            img = pm.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            w, h = img.width(), img.height()
            arr = np.frombuffer(img.constBits(), np.uint8, count=img.bytesPerLine() * h)
            arr = arr.reshape(h, img.bytesPerLine())[:, : w * 4].reshape(h, w, 4).copy()
            rec.add_overlay(res.debug_seq, arr, rect)
        except Exception:
            log.debug("Depuración: no se pudo capturar el overlay", exc_info=True)

    # ============================================================ settings
    def _on_quick_setting(self) -> None:
        self.cfg.translation.source_lang = self.src_combo.currentData()
        self.cfg.translation.target_lang = self.tgt_combo.currentData()
        if self.translator_combo.currentData():
            self.cfg.translation.translator = self.translator_combo.currentData()
        self.cfg.save()
        self._restart_if_running()

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.cfg, self.cache, self)
        if not dlg.exec():
            return
        old = self.cfg
        self.cfg = dlg.cfg
        # conserva lo que se cambia fuera del diálogo
        self.cfg.source.kind, self.cfg.source.region = old.source.kind, old.source.region
        self.cfg.save()
        self.translator_combo.blockSignals(True)
        self.translator_combo.setCurrentIndex(max(0, self.translator_combo.findData(self.cfg.translation.translator)))
        self.translator_combo.blockSignals(False)
        self.apply_theme()
        if self.overlay:
            self.overlay.apply_style(self.cfg.overlay)
        self._sync_voice_combo()
        self.side_check.blockSignals(True)
        self.side_check.setChecked(self._side_on())   # (se puede haber cambiado en Ajustes)
        self.side_check.blockSignals(False)
        if self.narrator is not None:
            self.narrator.cfg = self.cfg.voice
            self.narrator._voices = None  # por si se han instalado voces nuevas
            if not self.cfg.voice.enabled:
                self.narrator.stop()
                self.set_warning("voice", "")
        if old.hotkeys != self.cfg.hotkeys:
            self._register_hotkeys()
        self.cfg.glossary.game = old.glossary.game
        if (old.translation != self.cfg.translation or old.glossary != self.cfg.glossary
                or old.source.capture_method != self.cfg.source.capture_method):
            self._restart_if_running()

    # ============================================================ window
    def show_normal(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        if (not self._quitting and self.cfg.ui.minimize_to_tray and self.tray.isVisible()):
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self.tray.showMessage(APP_NAME, "Sigue funcionando en la bandeja del sistema.",
                                      QSystemTrayIcon.Information, 3000)
                self._tray_hint_shown = True
            return
        self._shutdown()
        event.accept()
        QApplication.instance().quit()

    def quit(self) -> None:
        self._quitting = True
        self._shutdown()
        QApplication.instance().quit()

    def open_donate(self) -> None:
        QDesktopServices.openUrl(QUrl(DONATE_URL))

    def _install_update(self, setup: Path) -> None:
        try:
            updater.install(setup)
        except updater.UpdateError as exc:
            self._warn(str(exc))
            return
        self.quit()

    def _shutdown(self) -> None:
        if getattr(self, "_shut", False):
            return
        self._shut = True
        self.onehand.close_layer()
        self.gaze.close_layer()
        self.updates.close_jobs()
        if self.worker is not None:
            self.stop()
        if self.narrator is not None:
            self.narrator.close()
        self.hotkeys.stop()
        self._fg_watcher.close()
        if self.overlay:
            self.overlay.close()
        self.tray.hide()
        self.cfg.save()
        # Se espera un poco a los hilos; si alguno sigue atascado (captura de un juego cerrado, una
        # petición de red lenta…), se sale igualmente en vez de dejar la app colgada.
        deadline = time.monotonic() + 2.5
        for t in list(self._retiring):
            t.wait(max(0, int((deadline - time.monotonic()) * 1000)))
        stuck = [t for t in self._retiring if not t.isFinished()]
        self.cache.close()
        self.glossary.close()
        if stuck:
            log.warning("%d hilos no terminaron a tiempo al salir; se fuerza el cierre", len(stuck))
            logging.shutdown()
            os._exit(0)

    def _warn(self, text: str) -> None:
        QMessageBox.warning(self, APP_NAME, text)

    def _about(self) -> None:
        QMessageBox.about(self, f"Acerca de {APP_NAME}",
                          f"<b>{APP_NAME}</b> {VERSION}<br>{APP_TAGLINE}.<br><br>"
                          "Capa 1: traducción en pantalla mediante OCR, sin tocar el juego.<br>"
                          "Capa 3: juego a una mano. Solo cambia las teclas si eliges reasignar.<br>"
                          f"Datos y caché en: {app_data_dir()}")


def default_target_lang() -> str:
    code = QLocale.system().name().split("_")[0]
    return code if any(code == c for c, _ in LANGUAGES[1:]) else "es"
