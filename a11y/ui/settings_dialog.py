"""Ajustes: traducción, apariencia del overlay, atajos y accesibilidad de la propia app."""
from __future__ import annotations

import copy
import time


from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QScrollArea, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFontComboBox, QFormLayout, QKeySequenceEdit, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QTabWidget, QVBoxLayout, QWidget, QHBoxLayout, QHeaderView, QTableWidget,
                               QTableWidgetItem)

from ..config import AppConfig
from ..ocr import ENGINES
from ..translate import TRANSLATORS, TranslationCache
from ..translate.llm import PRESETS, OpenAICompatTranslator

HOTKEY_LABELS = {
    "toggle_overlay": "Mostrar / ocultar traducciones",
    "toggle_running": "Iniciar / pausar traducción",
    "edit_panel": "Mover / redimensionar el panel",
    "select_region": "Elegir zona con texto",
    "toggle_original": "Mostrar / ocultar texto original",
    "save_snapshot": "Guardar captura con traducciones",
    "toggle_voice": "Activar / desactivar la lectura en voz alta",
    "toggle_side": "Activar / desactivar las frases rápidas a un lado",
    "debug_record": "Grabar / parar la depuración",
    "debug_mark": "Marcar «aquí ha pasado algo raro» (mientras se graba la depuración)",
}


class ColorButton(QPushButton):
    def __init__(self, color: str, title: str):
        super().__init__()
        self.title = title
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, color: str) -> None:
        self.color = color
        self.setText(color.upper())
        fg = "#000" if QColor(color).lightness() > 128 else "#FFF"
        self.setStyleSheet(f"background:{color}; color:{fg};")
        self.setAccessibleName(f"{self.title}: {color}")

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self, self.title)
        if c.isValid():
            self.set_color(c.name())


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    return area


class PeopleDialog(QDialog):
    """Voz de cada personaje del juego: la que se ha averiguado (internet) y la que elija el jugador."""

    LABELS = {"f": "Femenina", "m": "Masculina", "n": "Neutra"}
    SOURCES = {"manual": "tú", "wikidata": "Wikidata", "fandom": "wiki del juego", "seen": "aún no se sabe"}

    def __init__(self, book, game: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.book, self.game = book, game
        self.setWindowTitle(f"Voces de los personajes — {game}")
        self.resize(520, 520)
        lay = QVBoxLayout(self)
        tip = QLabel("Los nombres se añaden solos al aparecer en los diálogos o al buscar el juego en internet. "
                     "Cambia la voz de quien no suene bien.")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Personaje", "Voz", "Origen"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        lay.addWidget(self.table)
        add = QHBoxLayout()
        self.new_name = QLineEdit()
        self.new_name.setPlaceholderText("Nombre tal como aparece en el juego")
        btn = QPushButton("Añadir")
        btn.clicked.connect(self._add)
        add.addWidget(self.new_name, 1)
        add.addWidget(btn)
        lay.addLayout(add)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText("Cerrar")
        close.rejected.connect(self.accept)
        lay.addWidget(close)
        self._fill()

    def _fill(self) -> None:
        chars = sorted(self.book.characters(self.game).items(), key=lambda kv: kv[0].casefold())
        self.table.setRowCount(len(chars))
        for row, (name, entry) in enumerate(chars):
            self.table.setItem(row, 0, QTableWidgetItem(name))
            combo = QComboBox()
            for g, label in self.LABELS.items():
                combo.addItem(label, g)
            combo.setCurrentIndex(max(0, combo.findData(entry.get("g", "n"))))
            combo.currentIndexChanged.connect(lambda _i, n=name, c=combo: self._changed(n, c))
            self.table.setCellWidget(row, 1, combo)
            self.table.setItem(row, 2, QTableWidgetItem(self.SOURCES.get(entry.get("src", ""), entry.get("src", ""))))

    def _changed(self, name: str, combo: QComboBox) -> None:
        self.book.set(self.game, name, combo.currentData(), "manual")

    def _add(self) -> None:
        name = self.new_name.text().strip()
        if name:
            self.book.set(self.game, name, "n", "manual")
            self.new_name.clear()
            self._fill()


class SettingsDialog(QDialog):
    def __init__(self, cfg: AppConfig, cache: TranslationCache | None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Ajustes")
        self.resize(720, 680)
        self.cfg = copy.deepcopy(cfg)
        self.cache = cache
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        tabs.addTab(_scroll(self._translation_tab()), "Traducción")
        tabs.addTab(self._glossary_tab(), "Glosario")
        tabs.addTab(self._appearance_tab(), "Apariencia")
        tabs.addTab(_scroll(self._voice_tab()), "Lectura en voz alta")
        tabs.addTab(_scroll(self._community_tab()), "Comunidad")
        tabs.addTab(self._hotkeys_tab(), "Atajos")
        tabs.addTab(self._app_tab(), "Esta aplicación")
        layout.addWidget(tabs)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Guardar")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # ------------------------------------------------------------- tabs
    def _translation_tab(self) -> QWidget:
        t = self.cfg.translation
        w = QWidget()
        f = QFormLayout(w)
        self.ocr = QComboBox()
        self.ocr.addItem("Automático (recomendado)", "auto")
        for name, cls in ENGINES.items():
            self.ocr.addItem(cls.label + ("" if cls.available() else "  — no instalado"), name)
        self.ocr.setCurrentIndex(max(0, self.ocr.findData(t.ocr_engine)))
        f.addRow("Motor de lectura (OCR):", self.ocr)

        self.translator = QComboBox()
        for name, cls in TRANSLATORS.items():
            self.translator.addItem(cls.label + ("" if cls.available() else "  — no instalado"), name)
        self.translator.setCurrentIndex(max(0, self.translator.findData(t.translator)))
        f.addRow("Traductor:", self.translator)

        self.deepl = QLineEdit(t.deepl_api_key)
        self.deepl.setEchoMode(QLineEdit.Password)
        self.deepl.setPlaceholderText("Solo si usas DeepL")
        f.addRow("Clave API de DeepL:", self.deepl)

        self.ms_key = QLineEdit(t.microsoft_api_key)
        self.ms_key.setEchoMode(QLineEdit.Password)
        self.ms_key.setPlaceholderText("Solo si usas Microsoft Translator")
        f.addRow("Clave de Microsoft:", self.ms_key)
        self.ms_region = QLineEdit(t.microsoft_region)
        self.ms_region.setPlaceholderText("p. ej. westeurope (la región de tu recurso de Azure)")
        f.addRow("Región de Microsoft:", self.ms_region)

        # ----- IA a elegir (Ollama/LM Studio gratis en el PC, o servicios con la clave de cada usuario)
        ia_title = QLabel("IA a elegir")
        ia_title.setProperty("role", "h2")
        f.addRow(ia_title)
        self.llm_preset = QComboBox()
        for key, preset in PRESETS.items():
            self.llm_preset.addItem(preset.label, key)
        self.llm_preset.setCurrentIndex(max(0, self.llm_preset.findData(t.llm_preset)))
        f.addRow("Servicio:", self.llm_preset)
        self.llm_help = QLabel("")
        self.llm_help.setWordWrap(True)
        self.llm_help.setProperty("role", "muted")
        f.addRow(self.llm_help)
        self.llm_url = QLineEdit(t.llm_base_url)
        f.addRow("Dirección:", self.llm_url)
        self.llm_model = QLineEdit(t.llm_model)
        self.llm_model.setToolTip("Para Ollama: gemma3:4b (equilibrado), gemma3:12b (mejor, necesita más memoria), "
                                  "qwen2.5:3b (más ligero)")
        f.addRow("Modelo:", self.llm_model)
        self.llm_key = QLineEdit(t.llm_api_key)
        self.llm_key.setEchoMode(QLineEdit.Password)
        f.addRow("Clave (si el servicio la pide):", self.llm_key)
        self.llm_test = QPushButton("Probar conexión")
        self.llm_test.clicked.connect(self._test_llm)
        self.llm_result = QLabel("")
        self.llm_result.setWordWrap(True)
        f.addRow(self.llm_test, self.llm_result)
        self.llm_preset.currentIndexChanged.connect(self._on_preset)
        self._on_preset(fill=False)
        self._test_thread = None

        claude_title = QLabel("IA Claude")
        claude_title.setProperty("role", "h2")
        f.addRow(claude_title)
        self.claude_key = QLineEdit(t.claude_api_key)
        self.claude_key.setEchoMode(QLineEdit.Password)
        self.claude_key.setPlaceholderText("Solo si usas «IA Claude» (console.anthropic.com → API Keys)")
        f.addRow("Clave de la API de Claude:", self.claude_key)
        self.claude_model = QLineEdit(t.claude_model)
        self.claude_model.setToolTip("claude-haiku-4-5-20251001 es el más rápido y barato; "
                                     "claude-sonnet-5-5 traduce mejor pero tarda y cuesta más")
        f.addRow("Modelo de Claude:", self.claude_model)

        self.fast_first = QCheckBox("Dos velocidades: traducción local al instante y la del traductor elegido "
                                    "en cuanto llegue (se guarda para la próxima vez)")
        self.fast_first.setChecked(t.fast_first)
        f.addRow(self.fast_first)
        self.live_typing = QCheckBox("Traducir en directo el texto que se va escribiendo (con el traductor local)")
        self.live_typing.setChecked(t.live_typing)
        f.addRow(self.live_typing)
        self.scenery = QCheckBox("Traducir también carteles, fondos e imágenes del escenario (y textos en otros "
                                 "idiomas)")
        self.scenery.setToolTip("Si no está marcado, solo se traduce la interfaz del juego (diálogos, menús, "
                                "botones): los carteles pintados en el fondo, los rótulos en japonés de un juego en "
                                "inglés, etc. se dejan como están.")
        self.scenery.setChecked(getattr(t, "translate_scenery", False))
        f.addRow(self.scenery)
        self.cutscenes = QCheckBox("Recordar las cinemáticas: las frases que pasan solas se guardan y, la próxima "
                                   "vez, su traducción sale al instante")
        self.cutscenes.setToolTip("Si el texto cambia sin que pulses ninguna tecla ni botón, se guarda un recorte "
                                  "de cada frase en este ordenador (nunca se sube). Para saberlo solo se mira "
                                  "CUÁNDO se pulsa algo, nunca qué tecla.")
        self.cutscenes.setChecked(getattr(t, "remember_cutscenes", True))
        f.addRow(self.cutscenes)
        self.pause_unfocused = QCheckBox("Pausar y ocultar las traducciones cuando cambio a otra ventana")
        self.pause_unfocused.setChecked(t.pause_when_unfocused)
        f.addRow(self.pause_unfocused)
        self.fallback_local = QCheckBox("Si el traductor en línea se bloquea, usar el traductor local mientras tanto")
        self.fallback_local.setChecked(t.fallback_local)
        f.addRow(self.fallback_local)
        self.local_threads = QSpinBox()
        self.local_threads.setRange(1, 8)
        self.local_threads.setValue(t.local_threads)
        self.local_threads.setToolTip("Más hilos = traduce más rápido, pero resta más CPU al juego")
        f.addRow("Hilos del traductor local:", self.local_threads)
        local_info = QLabel("El traductor local descarga una sola vez el modelo de cada par de idiomas "
                            "(unos 100 MB) y después funciona sin Internet y sin límites.")
        local_info.setWordWrap(True)
        local_info.setProperty("role", "muted")
        f.addRow(local_info)

        self.interval = QSpinBox()
        self.interval.setRange(100, 5000)
        self.interval.setSingleStep(100)
        self.interval.setSuffix(" ms")
        self.interval.setValue(t.interval_ms)
        self.interval.setToolTip("Cada cuánto se mira si ha cambiado algo en el juego (mirar es muy barato; "
                                 "solo se lee el texto con el OCR cuando hay un cambio)")
        f.addRow("Comprobar cambios cada:", self.interval)

        self.refresh = QSpinBox()
        self.refresh.setRange(0, 10000)
        self.refresh.setSingleStep(250)
        self.refresh.setSuffix(" ms")
        self.refresh.setSpecialValueText("Solo al detectar cambios")
        self.refresh.setValue(int(getattr(t, "refresh_ms", 1000)))
        self.refresh.setToolTip("Vuelve a leer el texto aunque la imagen no parezca cambiar, por si un cambio "
                                "muy pequeño pasó desapercibido. 0 = solo cuando se detecta un cambio.")
        f.addRow("Releer el texto siempre cada:", self.refresh)

        self.ocr_side = QComboBox()
        for label, side in (("Rápida (recomendada para juegos)", 1280), ("Muy rápida (texto grande)", 1024),
                            ("Precisa (texto pequeño, más lenta)", 1920)):
            self.ocr_side.addItem(label, side)
        self.ocr_side.setCurrentIndex(max(0, self.ocr_side.findData(t.max_ocr_side)))
        f.addRow("Velocidad de lectura:", self.ocr_side)

        self.stability = QSpinBox()
        self.stability.setRange(1, 5)
        self.stability.setValue(t.stability_passes)
        self.stability.setToolTip("Espera a que el texto deje de cambiar antes de traducirlo "
                                  "(útil con diálogos que aparecen letra a letra)")
        f.addRow("Lecturas iguales antes de traducir:", self.stability)

        self.confidence = QDoubleSpinBox()
        self.confidence.setRange(0.0, 1.0)
        self.confidence.setSingleStep(0.05)
        self.confidence.setValue(t.min_confidence)
        f.addRow("Confianza mínima del OCR:", self.confidence)

        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0.0, 50.0)
        self.threshold.setSingleStep(0.5)
        self.threshold.setValue(t.change_threshold)
        self.threshold.setToolTip("Cuánto tiene que cambiar una zona de la imagen para volver a leer el texto. "
                                  "Más bajo = detecta cambios más pequeños (una letra nueva); más alto = menos CPU.")
        f.addRow("Sensibilidad a cambios:", self.threshold)

        self.ignore_numeric = QCheckBox("Ignorar marcadores numéricos (vida, munición, contadores…)")
        self.ignore_numeric.setChecked(t.ignore_numeric)
        f.addRow(self.ignore_numeric)
        self.ignore_dimmed = QCheckBox("Ignorar texto atenuado (lo que queda detrás de un menú, logotipos apagados)")
        self.ignore_dimmed.setChecked(t.ignore_dimmed)
        f.addRow(self.ignore_dimmed)

        self.low_priority = QCheckBox("Prioridad baja para no restar rendimiento al juego")
        self.low_priority.setChecked(t.low_priority)
        f.addRow(self.low_priority)

        self.capture_method = QComboBox()
        self.capture_method.addItem("Automático (recomendado): lee la ventana del juego, nunca el overlay", "auto")
        self.capture_method.addItem("Lo que se ve en pantalla", "screen")
        self.capture_method.addItem("Contenido de la ventana con PrintWindow (juegos antiguos)", "printwindow")
        self.capture_method.setCurrentIndex(max(0, self.capture_method.findData(self.cfg.source.capture_method)))
        f.addRow("Captura de ventanas:", self.capture_method)

        if self.cache is not None:
            clear = QPushButton(f"Vaciar caché de traducciones ({self.cache.count()} guardadas)")
            clear.clicked.connect(lambda: (self.cache.clear(), clear.setText("Caché vaciada")))
            f.addRow(clear)
        return w

    def _glossary_tab(self) -> QWidget:
        gc = self.cfg.glossary
        w = QWidget()
        f = QFormLayout(w)
        info = QLabel("Los nombres de personajes, lugares y conceptos del juego (p. ej. «Kaname Date», "
                      "«Somnium») no deberían traducirse. Cada juego tiene su propio glosario.")
        info.setWordWrap(True)
        info.setProperty("role", "muted")
        f.addRow(info)
        self.gloss_enabled = QCheckBox("No traducir los términos del glosario")
        self.gloss_enabled.setChecked(gc.enabled)
        f.addRow(self.gloss_enabled)
        self.gloss_web = QCheckBox("Buscar en internet los nombres del juego (personajes, lugares, conceptos) "
                                   "al elegir su ventana")
        self.gloss_web.setChecked(gc.web_lookup)
        f.addRow(self.gloss_web)
        self.gloss_learn = QCheckBox("Aprender automáticamente los nombres y conceptos que se repiten")
        self.gloss_learn.setChecked(gc.auto_learn)
        f.addRow(self.gloss_learn)
        self.gloss_threshold = QSpinBox()
        self.gloss_threshold.setRange(2, 20)
        self.gloss_threshold.setValue(gc.threshold)
        self.gloss_threshold.setSuffix(" frases distintas")
        self.gloss_threshold.setToolTip("Cuántas frases distintas deben mencionar un término antes de aprenderlo. "
                                        "Más alto = menos errores, pero tarda más en aprender.")
        f.addRow("Aprender tras aparecer en:", self.gloss_threshold)
        return w

    def _on_preset(self, _index: int = 0, fill: bool = True) -> None:
        preset = PRESETS[self.llm_preset.currentData()]
        self.llm_help.setText(preset.help)
        if fill:
            self.llm_url.setText(preset.base_url)
            self.llm_model.setText(preset.model)
        self.llm_key.setEnabled(preset.needs_key or self.llm_preset.currentData() == "custom")

    def _test_llm(self) -> None:
        if self._test_thread is not None and self._test_thread.isRunning():
            return
        translator = OpenAICompatTranslator(self.llm_url.text(), self.llm_model.text(), self.llm_key.text())
        src, tgt = "en", self.cfg.translation.target_lang

        class Probe(QThread):
            done = Signal(bool, str)
            progress = Signal(str)

            def run(self_inner):
                translator.progress = self_inner.progress.emit
                try:
                    t0 = time.perf_counter()
                    out = translator.translate_many(["Well... we lost. Von Karma did a real number on us."], src, tgt)
                    self_inner.done.emit(True, f"✓ Funciona ({time.perf_counter() - t0:.1f} s): «{out[0]}»")
                except Exception as exc:
                    self_inner.done.emit(False, f"✗ {exc}")

        self._test_thread = Probe(self)
        self._test_thread.progress.connect(self.llm_result.setText)
        self._test_thread.done.connect(lambda ok, msg: self.llm_result.setText(msg))
        self.llm_result.setText("Probando… (con un modelo local la primera vez puede tardar)")
        self._test_thread.start()

    def done(self, r: int) -> None:
        if self._test_thread is not None and self._test_thread.isRunning():
            self._test_thread.wait(200)
        super().done(r)

    def _appearance_tab(self) -> QWidget:
        o = self.cfg.overlay
        w = QWidget()
        f = QFormLayout(w)
        self.font = QFontComboBox()
        self.font.setCurrentText(o.font_family)
        f.addRow("Tipo de letra:", self.font)
        self.font_size = QSpinBox()
        self.font_size.setRange(8, 72)
        self.font_size.setValue(o.font_size)
        f.addRow("Tamaño de letra:", self.font_size)
        self.text_color = ColorButton(o.text_color, "Color del texto")
        f.addRow("Color del texto:", self.text_color)
        self.bg_color = ColorButton(o.bg_color, "Color de fondo")
        f.addRow("Color de fondo:", self.bg_color)
        self.opacity = QSpinBox()
        self.opacity.setRange(0, 100)
        self.opacity.setSuffix(" %")
        self.opacity.setValue(int(round(o.bg_opacity * 100)))
        f.addRow("Opacidad del fondo:", self.opacity)
        self.match_style = QCheckBox("«Encima del texto»: copiar el color y el tamaño del texto del juego")
        self.match_style.setChecked(o.match_game_style)
        f.addRow(self.match_style)
        self.match_font = QCheckBox("«Encima del texto»: imitar la letra del juego (busca la fuente más parecida)")
        self.match_font.setChecked(getattr(o, "match_font", True))
        f.addRow(self.match_font)
        self.natural_bg = QCheckBox("«Encima del texto»: fondo natural (borra las letras originales y deja el fondo "
                                    "del juego, sin recuadro)")
        self.natural_bg.setChecked(getattr(o, "natural_background", True))
        f.addRow(self.natural_bg)
        self.smooth = QCheckBox("Transiciones suaves (la traducción aparece y se escribe poco a poco)")
        self.smooth.setChecked(getattr(o, "smooth", True))
        f.addRow(self.smooth)
        self.instant = QCheckBox("Traducción de golpe (sin ir escribiéndose ni versiones provisionales que cambian)")
        self.instant.setChecked(getattr(o, "instant_text", True))
        self.instant.setToolTip("Ver el texto generarse o cambiar molesta a algunas personas: la traducción, su letra "
                                "y su fondo se preparan sin verse y se ponen una sola vez, todo a la vez. Mientras, "
                                "se ve el texto original (a cambio, a veces tarda un poco más en aparecer).")
        f.addRow(self.instant)
        self.hint = QCheckBox("Con «de golpe»: avisar con «Traduciendo…» en una esquina mientras llega la traducción")
        self.hint.setChecked(getattr(o, "translating_hint", True))
        self.hint.setEnabled(self.instant.isChecked())
        self.instant.toggled.connect(self.hint.setEnabled)
        f.addRow(self.hint)
        self.track_motion = QCheckBox("«Encima del texto»: mover la traducción si el texto se desplaza por la pantalla")
        self.track_motion.setChecked(o.track_motion)
        f.addRow(self.track_motion)
        self.show_streams = QCheckBox("Mostrar las traducciones en streams, grabaciones y capturas "
                                      "(Discord, OBS…)")
        self.show_streams.setToolTip("Funciona en los dos modos si eliges la VENTANA del juego: la app la lee "
                                     "directamente con Windows Graphics Capture, sin ver su propio overlay.\n"
                                     "Si capturas la pantalla entera, solo funciona en modo panel.")
        self.show_streams.setChecked(o.show_in_streams)
        f.addRow(self.show_streams)
        self.show_original = QCheckBox("Mostrar también el texto original (en el panel)")
        self.show_original.setChecked(o.show_original)
        f.addRow(self.show_original)
        self.persist = QDoubleSpinBox()
        self.persist.setRange(0.0, 60.0)
        self.persist.setSuffix(" s")
        self.persist.setValue(o.persist_seconds)
        self.persist.setToolTip("Tiempo extra para terminar de leer cuando el texto desaparece del juego")
        f.addRow("Mantener traducción tras desaparecer:", self.persist)
        self.max_items = QSpinBox()
        self.max_items.setRange(1, 20)
        self.max_items.setValue(o.max_items)
        f.addRow("Máximo de textos en el panel:", self.max_items)
        self.subs = QComboBox()
        for value, label in (("off", "No"), ("right", "A la derecha"), ("left", "A la izquierda"),
                             ("bottom", "Abajo")):
            self.subs.addItem(label, value)
        self.subs.setCurrentIndex(max(0, self.subs.findData(getattr(o, "subtitle_panel", "off"))))
        self.subs.setToolTip("Para cinemáticas muy rápidas: las últimas frases traducidas se quedan un rato más, "
                             "quietas a un lado de la pantalla, para poder leerlas con calma.")
        f.addRow("Panel de subtítulos (cinemáticas rápidas):", self.subs)
        self.subs_secs = QSpinBox()
        self.subs_secs.setRange(3, 120)
        self.subs_secs.setSuffix(" s")
        self.subs_secs.setValue(int(getattr(o, "subtitle_seconds", 15)))
        f.addRow("Cada frase se queda en el panel:", self.subs_secs)
        self.quick = QCheckBox("Si una frase pasa demasiado rápido, dejar su traducción a un lado el tiempo de leerla")
        self.quick.setChecked(bool(getattr(o, "quick_catch", True)))
        self.quick.setToolTip("Sin panel de subtítulos: cuando una frase desaparece antes de que dé tiempo a leer su "
                              "traducción, se queda en una zona libre de la pantalla: 1 s + 0,3 s por palabra "
                              "(entre 2,5 y 12 s).")
        f.addRow("", self.quick)
        return w

    def _community_tab(self) -> QWidget:
        from ..cloud import COMMUNITY_URL

        c = self.cfg.community
        w = QWidget()
        f = QFormLayout(w)
        info = QLabel("Lo que traduces se puede compartir para que la siguiente persona que juegue al mismo juego lo "
                      "tenga ya traducido, sin esperar a la traducción en directo (y sin gastar su DeepL o su IA). "
                      "Se envía la traducción y una huella del texto original —no el texto del juego—, el nombre del "
                      "juego y un identificador aleatorio de esta instalación. Nunca capturas de pantalla ni textos "
                      "que parezcan datos personales (correos, enlaces, números largos).")
        info.setWordWrap(True)
        info.setProperty("role", "muted")
        f.addRow(info)
        self.comm_share = QCheckBox("Compartir automáticamente lo que traduzco")
        self.comm_share.setChecked(bool(c.share))
        f.addRow(self.comm_share)
        self.comm_download = QCheckBox("Usar las traducciones de la comunidad (se descargan al empezar a jugar)")
        self.comm_download.setChecked(c.download)
        f.addRow(self.comm_download)
        self.comm_url = QLineEdit(c.url)
        self.comm_url.setPlaceholderText(COMMUNITY_URL or "https://… (dirección del servidor de la comunidad)")
        f.addRow("Servidor:", self.comm_url)
        url = (c.url or COMMUNITY_URL).rstrip("/")
        if url:
            link = QLabel(f'<a href="{url}/privacy">Qué se guarda y para qué</a>')
            link.setOpenExternalLinks(True)
            f.addRow(link)
        else:
            f.addRow(QLabel("Aún no hay servidor configurado: compartir y descargar están desactivados."))
        return w

    def _voice_tab(self) -> QWidget:
        from ..voice import pick_defaults, voices_for
        from ..voice.tts import create_engine

        v = self.cfg.voice
        w = QWidget()
        f = QFormLayout(w)
        info = QLabel("Lee en voz alta los diálogos traducidos (los menús y botones no). La voz depende de quién "
                      "habla: femenina para las chicas, masculina para los chicos y neutra cuando no se ve a nadie "
                      "mover la boca (narración, pensamientos) o no se sabe quién es.")
        info.setWordWrap(True)
        info.setProperty("role", "muted")
        f.addRow(info)
        self.voice_on = QCheckBox("Leer en voz alta los diálogos")
        self.voice_on.setChecked(v.enabled)
        f.addRow(self.voice_on)
        self.voice_read = QComboBox()
        self.voice_read.addItem("La traducción", "translation")
        self.voice_read.addItem("El texto del juego tal cual, sin traducir (accesibilidad)", "original")
        self.voice_read.setCurrentIndex(max(0, self.voice_read.findData(getattr(v, "read", "translation"))))
        self.voice_read.setToolTip("Sin traducir: lee el texto original con voces del idioma del juego. "
                                   "Para solo leer, elige también el traductor «Sin traducir».")
        f.addRow("Qué leer:", self.voice_read)

        self._tts = create_engine()
        try:
            voices = self._tts.voices() if self._tts else []
        except Exception as exc:  # noqa: BLE001
            voices = []
            f.addRow(QLabel(f"No se pudieron leer las voces de Windows: {exc}"))
        if not voices:
            f.addRow(QLabel("No se han encontrado voces. Instálalas en Windows: Configuración → Hora e idioma → "
                            "Voz → Agregar voces (español)."))
        lang = self.cfg.translation.target_lang
        src = self.cfg.translation.source_lang if self.cfg.translation.source_lang != "auto" else "en"
        if getattr(v, "read", "translation") == "original" or self.cfg.translation.translator == "none":
            lang = src  # se lee el texto del juego: voces de su idioma primero
        mine = voices_for(voices, lang)
        ordered = mine + [x for x in voices if x not in mine]
        defaults = pick_defaults(voices, lang)
        self._voice_list = ordered
        self.voice_combos: dict[str, QComboBox] = {}
        for key, label, current in (("f", "Voz femenina:", v.female), ("m", "Voz masculina:", v.male),
                                    ("n", "Voz neutra (narración):", v.neutral)):
            combo = QComboBox()
            auto = defaults.get(key)
            combo.addItem(f"Automática ({auto.name})" if auto else "Automática", "")
            for x in ordered:
                combo.addItem(x.label, x.id)
            combo.setCurrentIndex(max(0, combo.findData(current)))
            test = QPushButton("Probar")
            test.clicked.connect(lambda _=False, k=key, c=combo: self._test_voice(k, c))
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(combo, 1)
            hl.addWidget(test)
            f.addRow(label, row)
            self.voice_combos[key] = combo

        self.voice_rate = QDoubleSpinBox()
        self.voice_rate.setRange(0.5, 2.5)
        self.voice_rate.setSingleStep(0.1)
        self.voice_rate.setValue(v.rate)
        self.voice_rate.setSuffix(" ×")
        f.addRow("Velocidad:", self.voice_rate)
        self.voice_by_char = QCheckBox("Voz según el personaje (chica / chico, por el nombre que aparece en el diálogo)")
        self.voice_by_char.setChecked(v.by_character)
        f.addRow(self.voice_by_char)
        self.voice_still = QCheckBox("Voz neutra si no se ve a nadie mover la boca")
        self.voice_still.setChecked(v.neutral_if_still)
        f.addRow(self.voice_still)
        people = QPushButton("Voces de los personajes…")
        people.clicked.connect(self._edit_people)
        f.addRow(people)
        return w

    def _test_voice(self, key: str, combo: QComboBox) -> None:
        import threading

        from ..voice import pick_defaults
        from ..voice.tts import Player

        vid = combo.currentData()
        voice = next((x for x in self._voice_list if x.id == vid), None) or \
            pick_defaults(self._voice_list, self.cfg.translation.target_lang).get(key)
        text = {"f": "Hola. Así sonará la voz de los personajes femeninos.",
                "m": "Hola. Así sonará la voz de los personajes masculinos.",
                "n": "Así sonará la narración y los pensamientos."}[key]
        rate = self.voice_rate.value()

        def run():
            try:
                Player().play(self._tts.synthesize(text, voice, rate))
            except Exception as exc:  # noqa: BLE001
                import logging
                logging.getLogger(__name__).warning("Prueba de voz fallida: %s", exc)

        if self._tts is not None:
            threading.Thread(target=run, daemon=True).start()

    def _edit_people(self) -> None:
        book = getattr(self.parent(), "speakers", None)
        if book is None:
            from ..config import app_data_dir
            from ..voice import SpeakerBook

            book = SpeakerBook(app_data_dir() / "voices.json")
            if self.parent() is not None:
                self.parent().speakers = book
        PeopleDialog(book, self.cfg.glossary.game, self).exec()

    def _hotkeys_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)
        info = QLabel("Funcionan aunque el juego tenga el foco. Pulsa la nueva combinación en cada campo.")
        info.setWordWrap(True)
        info.setProperty("role", "muted")
        f.addRow(info)
        self.hotkey_edits: dict[str, QKeySequenceEdit] = {}
        for key, label in HOTKEY_LABELS.items():
            edit = QKeySequenceEdit(QKeySequence(getattr(self.cfg.hotkeys, key)))
            edit.setMaximumSequenceLength(1)
            edit.setAccessibleName(label)
            self.hotkey_edits[key] = edit
            f.addRow(label + ":", edit)
        return w

    def _app_tab(self) -> QWidget:
        u = self.cfg.ui
        w = QWidget()
        f = QFormLayout(w)
        self.ui_font = QSpinBox()
        self.ui_font.setRange(9, 28)
        self.ui_font.setValue(u.font_size)
        f.addRow("Tamaño de letra de la aplicación:", self.ui_font)
        self.high_contrast = QCheckBox("Alto contraste")
        self.high_contrast.setChecked(u.high_contrast)
        f.addRow(self.high_contrast)
        self.tray = QCheckBox("Al cerrar, seguir en la bandeja del sistema")
        self.tray.setChecked(u.minimize_to_tray)
        f.addRow(self.tray)
        self.updates = QCheckBox("Al abrir, mirar en GitHub si hay una versión nueva (nunca se instala sola)")
        self.updates.setChecked(u.check_updates)
        f.addRow(self.updates)
        return w

    # ------------------------------------------------------------- save
    def _save(self) -> None:
        t, o, u = self.cfg.translation, self.cfg.overlay, self.cfg.ui
        t.ocr_engine = self.ocr.currentData()
        t.translator = self.translator.currentData()
        t.deepl_api_key = self.deepl.text().strip()
        t.microsoft_api_key = self.ms_key.text().strip()
        t.microsoft_region = self.ms_region.text().strip()
        t.llm_preset = self.llm_preset.currentData()
        t.llm_base_url = self.llm_url.text().strip()
        t.llm_model = self.llm_model.text().strip()
        t.llm_api_key = self.llm_key.text().strip()
        t.claude_api_key = self.claude_key.text().strip()
        t.claude_model = self.claude_model.text().strip() or "claude-haiku-4-5-20251001"
        t.fallback_local = self.fallback_local.isChecked()
        t.fast_first = self.fast_first.isChecked()
        t.live_typing = self.live_typing.isChecked()
        t.remember_cutscenes = self.cutscenes.isChecked()
        t.translate_scenery = self.scenery.isChecked()
        t.pause_when_unfocused = self.pause_unfocused.isChecked()
        t.local_threads = self.local_threads.value()
        t.interval_ms = self.interval.value()
        t.refresh_ms = self.refresh.value()
        t.stability_passes = self.stability.value()
        t.max_ocr_side = int(self.ocr_side.currentData() or 1280)
        t.min_confidence = self.confidence.value()
        t.change_threshold = self.threshold.value()
        t.ignore_numeric = self.ignore_numeric.isChecked()
        t.ignore_dimmed = self.ignore_dimmed.isChecked()
        t.low_priority = self.low_priority.isChecked()
        self.cfg.source.capture_method = self.capture_method.currentData()
        o.font_family = self.font.currentFont().family()
        o.font_size = self.font_size.value()
        o.text_color = self.text_color.color
        o.bg_color = self.bg_color.color
        o.bg_opacity = self.opacity.value() / 100.0
        o.show_original = self.show_original.isChecked()
        o.match_game_style = self.match_style.isChecked()
        o.track_motion = self.track_motion.isChecked()
        o.match_font = self.match_font.isChecked()
        o.natural_background = self.natural_bg.isChecked()
        o.smooth = self.smooth.isChecked()
        o.instant_text = self.instant.isChecked()
        o.translating_hint = self.hint.isChecked()
        o.show_in_streams = self.show_streams.isChecked()
        o.persist_seconds = self.persist.value()
        o.max_items = self.max_items.value()
        o.subtitle_panel = self.subs.currentData() or "off"
        o.subtitle_seconds = self.subs_secs.value()
        o.quick_catch = self.quick.isChecked()
        for key, edit in self.hotkey_edits.items():
            seq = edit.keySequence().toString(QKeySequence.PortableText)
            if seq:
                setattr(self.cfg.hotkeys, key, seq)
        c = self.cfg.community
        c.share = self.comm_share.isChecked()
        c.download = self.comm_download.isChecked()
        c.url = self.comm_url.text().strip()
        v = self.cfg.voice
        v.enabled = self.voice_on.isChecked()
        v.read = self.voice_read.currentData() or "translation"
        v.female, v.male, v.neutral = (self.voice_combos[k].currentData() or "" for k in ("f", "m", "n"))
        v.rate = self.voice_rate.value()
        v.by_character = self.voice_by_char.isChecked()
        v.neutral_if_still = self.voice_still.isChecked()
        g = self.cfg.glossary
        g.enabled = self.gloss_enabled.isChecked()
        g.auto_learn = self.gloss_learn.isChecked()
        g.web_lookup = self.gloss_web.isChecked()
        g.threshold = self.gloss_threshold.value()
        u.font_size = self.ui_font.value()
        u.high_contrast = self.high_contrast.isChecked()
        u.minimize_to_tray = self.tray.isChecked()
        u.check_updates = self.updates.isChecked()
        self.accept()
