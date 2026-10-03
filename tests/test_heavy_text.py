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


def test_scenery_signs_are_not_translated_unless_asked():
    from types import SimpleNamespace

    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.ocr import OcrLine

    p = TranslationPipeline.__new__(TranslationPipeline)
    p.cfg = TranslationConfig(source_lang="en")
    p._dialog_boxes = [(200, 830, 1400, 130)]

    def par(text, conf=0.9, skew=0.0, persp=0.0, lines=1):
        ln = OcrLine(text, 0, 0, 10, 10, conf)
        ln.skew, ln.persp = skew, persp
        return SimpleNamespace(lines=[ln] * lines, confidence=conf)

    sign = (100, 100, 400, 40)
    assert p._is_scenery("ゲーム DVD 買取", par("ゲーム DVD 買取"), sign, None)          # japonés en un juego en inglés
    assert p._is_scenery("NEWALTTE", par("NEWALTTE", 0.7), sign, None)                   # lectura sin sentido
    assert p._is_scenery("New ATM corner", par("New ATM corner", skew=4.0, persp=0.15), sign, None)  # en perspectiva
    assert not p._is_scenery("Title Selection", par("Title Selection"), (1480, 650, 220, 30), None)  # menú
    assert not p._is_scenery("Okabe", par("Okabe"), (200, 760, 150, 40), None)          # nombre encima del diálogo
    assert not p._is_scenery("I can't hear anything from the phone.", par("x", lines=2), sign, None)  # diálogo
    assert not p._is_scenery("Kurisu", par("Kurisu"), (1500, 1020, 80, 30), (1460, 1020, 30, 30))  # botón con tecla
