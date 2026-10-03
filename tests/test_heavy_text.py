"""Juegos con mucho texto: texto ya en español, traducción provisional, panel de subtítulos."""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.config import OverlayConfig  # noqa: E402
from a11y.layers.langguess import already_in  # noqa: E402
from a11y.layers.translation import StepResult, TranslatedItem  # noqa: E402
from a11y.ui import overlay as overlay_mod  # noqa: E402

app = QApplication.instance() or QApplication([])


def test_text_already_in_spanish_is_recognised():
    assert already_in("No se han cargado los datos guardados de la versión de demostraci6n.", "es", "en")
    assert already_in("No se oye nada por el teléfono que tengo pegado a la oreja", "es", "auto")
    assert not already_in("Could not load the save data of the demo version.", "es", "en")
    assert not already_in("Speak with Shallow Moor at Old Sharlayan", "es", "en")
    assert not already_in("Sí", "es", "en")   # muy corto: no se sabe


def test_provisional_translation_waits_for_the_good_one(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    ov = overlay_mod.InplaceOverlay(OverlayConfig(mode="inplace"))
    ov.resize(800, 600)
    quick = TranslatedItem("Hello there", "Hello there", "Hola ahí", (10, 10, 200, 30), role="", provisional=True)
    ov.update_result(StepResult(items=[quick]))
    e = ov.entries["Hello there"]
    assert ov._held(e, clock[0])                        # la rápida no se enseña todavía
    clock[0] += 0.4
    good = TranslatedItem("Hello there", "Hello there", "Hola, ¿qué tal?", (10, 10, 200, 30), role="")
    ov.update_result(StepResult(items=[good]))
    assert not ov._held(e, clock[0]) and e.item.translation == "Hola, ¿qué tal?" and e.first_seen == clock[0]
    # si la buena no llega, la rápida se enseña pasado un momento
    ov.update_result(StepResult(items=[TranslatedItem("Bye", "Bye", "Adiós", (10, 60, 100, 30), provisional=True)]))
    clock[0] += overlay_mod.PROVISIONAL_WAIT + 0.01
    assert not ov._held(ov.entries["Bye"], clock[0])


def test_subtitle_panel_keeps_the_last_lines():
    from a11y.ui.subtitles import SubtitleLog

    log = SubtitleLog("right", 15, 3)
    for i in range(5):
        log.feed(StepResult(items=[TranslatedItem(f"line {i}", f"line {i}", f"frase {i}", (0, 0, 10, 10),
                                                  role="dialogue")], source_rect=(0, 0, 1280, 720)))
    log.feed(StepResult(items=[TranslatedItem("menu", "menu", "menú", (0, 0, 10, 10))]))       # menús no
    log.feed(StepResult(items=[TranslatedItem("x y", "x y", "x z", (0, 0, 10, 10), role="dialogue",
                                              provisional=True)]))                               # provisional no
    assert [ln.text for ln in log.lines] == ["frase 2", "frase 3", "frase 4"]
