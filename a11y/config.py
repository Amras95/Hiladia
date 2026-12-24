"""Configuración persistente (JSON en la carpeta de datos del usuario)."""
from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

from . import APP_ID

log = logging.getLogger(__name__)


def app_data_dir() -> Path:
    """%APPDATA%/<APP_ID> en Windows, ~/.config/<APP_ID> en otros sistemas.

    Se puede forzar con la variable de entorno A11Y_DATA_DIR (útil en tests).
    """
    override = os.environ.get("A11Y_DATA_DIR")
    if override:
        d = Path(override)
    elif sys.platform == "win32":
        d = Path(os.environ.get("APPDATA", Path.home())) / APP_ID
    else:
        d = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_ID
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class SourceConfig:
    kind: str = "monitor"            # "monitor" | "window"
    monitor_index: int = 1           # índice de mss (1 = primera pantalla)
    window_title: str = ""
    window_process: str = ""         # p. ej. "eldenring.exe", para reencontrar la ventana
    capture_method: str = "auto"     # auto (ventana: WGC; pantalla: lo que se ve) | wgc | screen | printwindow
    region_preset: str = "full"      # full | bottom_third | bottom_half | top_half | custom
    region: list[float] | None = None  # [x, y, w, h] relativos (0..1) dentro de la fuente


@dataclass
class TranslationConfig:
    source_lang: str = "auto"
    target_lang: str = "es"
    ocr_engine: str = "auto"         # auto | rapidocr | windows | tesseract
    translator: str = "local"        # local | google | deepl | microsoft | argos | none
    fallback_local: bool = True      # si el traductor en línea bloquea, usar el local un rato
    fast_first: bool = True          # dos velocidades: local al instante y la buena en segundo plano
    live_typing: bool = True         # traducir en directo el texto que se va escribiendo (con el motor local)
    pause_when_unfocused: bool = True  # pausar y ocultar cuando el juego no está en primer plano
    local_threads: int = 2           # hilos de CPU del traductor local
    deepl_api_key: str = ""
    microsoft_api_key: str = ""
    microsoft_region: str = ""
    llm_preset: str = "ollama"       # ver translate/llm.py: ollama, lmstudio, openrouter, groq…
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "gemma3:4b"
    llm_api_key: str = ""
    claude_api_key: str = ""
    claude_model: str = "claude-haiku-4-5-20251001"
    interval_ms: int = 250
    min_confidence: float = 0.6
    stability_passes: int = 2        # pasadas iguales antes de traducir (evita el efecto "máquina de escribir")
    change_threshold: float = 1.5    # sensibilidad a cambios (más bajo = detecta cambios más pequeños)
    refresh_ms: int = 1000           # relee la pantalla al menos cada X ms aunque no parezca cambiar (0 = nunca)
    max_ocr_side: int = 1280         # se reduce la imagen si es mayor (más rápido; el texto de juego es grande)
    ignore_numeric: bool = True      # ignora "HP 120/120", contadores, etc.
    ignore_dimmed: bool = True       # ignora texto atenuado (fondos detrás de menús, logotipos apagados)
    min_chars: int = 2
    translate_scenery: bool = False  # traducir también carteles, fondos e imágenes del escenario (y texto en otros idiomas)
    remember_cutscenes: bool = True  # recordar las frases que pasan solas (cinemáticas) y ponerlas al instante
    low_priority: bool = True        # baja la prioridad del proceso para no robar CPU al juego


@dataclass
class GlossaryConfig:
    enabled: bool = True             # proteger los términos del glosario al traducir
    auto_learn: bool = True          # aprender nombres y conceptos que se repiten
    threshold: int = 3               # textos distintos en los que debe aparecer antes de aprenderlo
    game: str = "General"            # glosario activo (al elegir una ventana se pone su ejecutable)
    web_lookup: bool = True          # buscar nombres de personajes, lugares y conceptos en internet


@dataclass
class FanConfig:
    # Índices de repositorios de fan-traducciones (JSON "ariadna-fanindex/1"), uno por URL
    registries: list[str] = field(default_factory=list)


@dataclass
class VoiceConfig:
    enabled: bool = False            # leer en voz alta los diálogos traducidos (los menús no)
    read: str = "translation"        # "translation" (la traducción) | "original" (el texto del juego, sin traducir)
    female: str = ""                 # id de la voz femenina ("" = la primera del idioma)
    male: str = ""
    neutral: str = ""                # narración, pensamientos o cuando no se sabe quién habla
    rate: float = 1.0                # velocidad (1 = normal)
    by_character: bool = True        # voz según el personaje (chica/chico)
    neutral_if_still: bool = True    # voz neutra si no se ve a nadie mover la boca


@dataclass
class CommunityConfig:
    share: bool | None = None        # compartir lo traducido (None = aún no se ha preguntado)
    download: bool = True            # usar las traducciones de la comunidad al jugar
    url: str = ""                    # servidor ("" = el de la app, a11y/cloud/community.py)
    client_id: str = ""              # identificador aleatorio de esta instalación (no es personal)


@dataclass
class OverlayConfig:
    mode: str = "panel"              # "panel" | "inplace"
    translating_hint: bool = True    # con "de golpe": «Traduciendo…» en una esquina mientras llega la traducción
    instant_text: bool = True        # la traducción sale de golpe: sin ir escribiéndose ni versiones provisionales
    font_family: str = "Segoe UI"
    font_size: int = 18
    text_color: str = "#FFFFFF"
    bg_color: str = "#0E1116"
    bg_opacity: float = 0.82
    show_original: bool = False
    persist_seconds: float = 4.0     # cuánto se mantiene una traducción tras desaparecer del juego
    max_items: int = 6
    panel_geometry: list[int] | None = None  # [x, y, w, h] lógicos
    match_game_style: bool = True    # "encima del texto": copiar colores y tamaño del texto del juego
    track_motion: bool = True        # "encima del texto": mover la traducción si el texto se desplaza
    match_font: bool = True          # "encima del texto": usar la fuente instalada más parecida a la del juego
    natural_background: bool = True  # "encima del texto": borrar las letras y dejar el fondo del juego (sin recuadro)
    smooth: bool = True              # aparición suave, traducción que se "escribe" y menos cambios al escribirse
    hide_from_capture: bool = True   # (obsoleto, sustituido por show_in_streams)
    show_in_streams: bool = False    # que las traducciones se vean en Discord, OBS, grabaciones y capturas
    subtitle_panel: str = "off"      # últimas frases traducidas, quietas a un lado: "off" | "left" | "right" | "bottom"
    subtitle_seconds: int = 15       # cuánto se queda cada frase en ese panel
    quick_catch: bool = True         # sin panel: las frases que pasan demasiado rápido se quedan a un lado lo que
                                     # haga falta para leerlas (más palabras, más tiempo)


@dataclass
class OneHandConfig:
    game: str = ""                   # último juego elegido (los perfiles van en onehand/<juego>.json)
    show_panel: bool = True          # teclas y estado en pantalla (si no, solo una marca mínima)
    panel_pos: list[int] | None = None  # [x, y] lógicos


@dataclass
class GazeConfig:
    dwell_ms: int = 900              # cuánto hay que mirar un botón para elegirlo
    size: int = 24                   # tanto por ciento de la pantalla que ocupa cada botón
    opacity: int = 55                # de los botones que no se miran
    source: str = "pointer"          # pointer (el puntero) | camera (los ojos)
    camera: int = 0
    camera_ok: bool = False          # ha dado permiso para encender la cámara


@dataclass
class HotkeyConfig:
    toggle_overlay: str = "Ctrl+Alt+T"
    toggle_running: str = "Ctrl+Alt+P"
    edit_panel: str = "Ctrl+Alt+E"
    select_region: str = "Ctrl+Alt+R"
    toggle_original: str = "Ctrl+Alt+O"
    save_snapshot: str = "Ctrl+Alt+S"
    toggle_voice: str = "Ctrl+Alt+V"
    toggle_side: str = "Ctrl+Alt+F"
    debug_record: str = "Ctrl+Alt+D"
    debug_mark: str = "Ctrl+Alt+M"


@dataclass
class UiConfig:
    font_size: int = 12
    high_contrast: bool = False
    minimize_to_tray: bool = True
    check_updates: bool = True        # mirar en GitHub si hay una versión nueva al abrir


@dataclass
class AppConfig:
    source: SourceConfig = field(default_factory=SourceConfig)
    translation: TranslationConfig = field(default_factory=TranslationConfig)
    overlay: OverlayConfig = field(default_factory=OverlayConfig)
    glossary: GlossaryConfig = field(default_factory=GlossaryConfig)
    fan: FanConfig = field(default_factory=FanConfig)
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)
    ui: UiConfig = field(default_factory=UiConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    community: CommunityConfig = field(default_factory=CommunityConfig)
    onehand: OneHandConfig = field(default_factory=OneHandConfig)
    gaze: GazeConfig = field(default_factory=GazeConfig)
    config_version: int = 6

    # ------------------------------------------------------------------ io
    @staticmethod
    def path() -> Path:
        return app_data_dir() / "config.json"

    @classmethod
    def load(cls) -> "AppConfig":
        p = cls.path()
        if not p.exists():
            return cls()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            cfg = _from_dict(cls, data)
            if int(data.get("config_version", 1)) < 2:
                # v1 usaba 1920 px para el OCR (más lento sin ganar precisión en juegos)
                if cfg.translation.max_ocr_side == 1920:
                    cfg.translation.max_ocr_side = 1280
            if int(data.get("config_version", 1)) < 3 and not cfg.overlay.hide_from_capture:
                cfg.overlay.show_in_streams = True  # equivalente a la antigua opción del panel
            if int(data.get("config_version", 1)) < 4 and cfg.source.capture_method == "screen":
                cfg.source.capture_method = "auto"  # leer la ventana del juego, nunca el propio overlay
            if int(data.get("config_version", 1)) < 5 and cfg.translation.interval_ms > 600:
                cfg.translation.interval_ms = 500  # con la detección por zonas, leer más a menudo sale barato
            if int(data.get("config_version", 1)) < 6 and cfg.translation.interval_ms in (500, 700):
                cfg.translation.interval_ms = 250  # mirar si cambió algo es barato: el texto aparece antes
            cfg.config_version = 6
            return cfg
        except Exception:  # config corrupta: se guarda copia y se parte de cero
            log.exception("No se pudo leer %s; se usan valores por defecto", p)
            try:
                p.replace(p.with_suffix(".json.bak"))
            except OSError:
                pass
            return cls()

    def save(self) -> None:
        p = self.path()
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)


def _from_dict(cls: type, data: Any):
    """Construye un dataclass ignorando claves desconocidas (compatibilidad hacia delante)."""
    if not isinstance(data, dict):
        return cls()
    kwargs = {}
    for f in fields(cls):
        if f.name not in data:
            continue
        value = data[f.name]
        default = f.default_factory() if callable(f.default_factory) else None  # type: ignore[misc]
        if default is not None and is_dataclass(default):
            kwargs[f.name] = _from_dict(type(default), value)
        else:
            kwargs[f.name] = value
    return cls(**kwargs)
