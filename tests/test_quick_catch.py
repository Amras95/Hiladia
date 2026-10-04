"""Frases que pasan demasiado rápido: se quedan a un lado el tiempo de leerlas (más palabras, más tiempo)."""
from __future__ import annotations

import os
import tempfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.layers.translation import StepResult, TranslatedItem  # noqa: E402
from a11y.ui import subtitles as sub  # noqa: E402

app = QApplication.instance() or QApplication([])
GAME = (0, 0, 1920, 1080)


def _dlg(key, tr, rect=(400, 880, 1000, 80)):
    return TranslatedItem(key, key, tr, rect, role="dialogue")


def test_reading_time_grows_with_words():
    assert sub.reading_seconds("Sí.") == sub.READ_MIN
    assert abs(sub.reading_seconds("uno dos tres cuatro cinco seis siete ocho nueve diez") - 4.0) < 1e-6
    assert sub.reading_seconds("palabra " * 200) == sub.READ_MAX


def test_fast_line_stays_aside_only_for_the_time_still_needed(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(sub.time, "monotonic", lambda: clock[0])
    log = sub.SubtitleLog("auto")
    long_es = "Han pasado seis años desde que Tearer se dio a conocer, pero aún no sabemos quién es."
    log.feed(StepResult(items=[_dlg("Six years have passed...", long_es)], source_rect=GAME))
    clock[0] += 0.6                                    # el juego la quitó enseguida
    log.feed(StepResult(items=[_dlg("Their identity is unknown.", "Nadie sabe quién es.")], source_rect=GAME))
    assert [ln.text for ln in log.lines] == [long_es]
    assert abs(log.lines[0].until - (clock[0] + sub.reading_seconds(long_es) - 0.6)) < 1e-6
    # una frase que estuvo en pantalla el tiempo de leerla no se queda
    clock[0] += 5.0
    log.feed(StepResult(items=[_dlg("Why?", "¿Por qué?")], source_rect=GAME))
    assert "Nadie sabe quién es." not in [ln.text for ln in log.lines]
    # la franja libre de arriba (el diálogo está abajo)
    assert log._free_band(GAME)[1] < 300


def test_line_translated_after_it_left_is_shown_whole(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(sub.time, "monotonic", lambda: clock[0])
    log = sub.SubtitleLog("auto")
    log.feed(StepResult(items=[], source_rect=GAME, late=[("Get the lights!", "¡Las luces!", "Boss")]))
    assert log.lines[0].text == "¡Las luces!" and log.lines[0].speaker == "Boss"


def test_pipeline_translates_a_line_that_left_before_being_translated(tmp_path):
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.translate import TranslationCache, TranslationService
    from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator, line, noise

    fast = "What are you standing around for? Get the lights!"
    ocr = FakeOcr([[line(fast, 10, 10)], [line(fast, 10, 10)], [line("Yeah, I'm on it!", 10, 10)]])
    p = TranslationPipeline(FakeGrabber([noise(i) for i in range(3)]), ocr,
                            TranslationService(FakeTranslator(), TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=3))
    r = [p.step() for _ in range(3)]
    assert r[1].items[0].translation is None            # aún no se había traducido...
    assert r[2].late and r[2].late[0][:2] == (fast, "[es] " + fast)   # ... y se fue: se traduce igual


def test_options_and_lines_still_on_screen_are_not_repeated_aside():
    """Las opciones de un menú (cortas, sin punto) y lo que sigue en pantalla con otra lectura del OCR no se dejan
    a un lado: solo las frases que de verdad se fueron demasiado rápido."""
    from a11y.layers.translation import StepResult, TranslatedItem
    from a11y.ui.subtitles import SubtitleLog

    log = SubtitleLog("auto", 15, 4)

    def it(key, tr):
        return TranslatedItem(key, key, tr, (0, 0, 10, 10), role="dialogue")

    opts = [it("Talk to Iris", "Hablar con Iris"), it("Where are you going now?", "¿Adónde vas ahora?")]
    log.feed(StepResult(items=opts, source_rect=(0, 0, 1280, 720)))
    # la siguiente lectura: la opción ya no está, y la frase sigue con una letra distinta en la clave
    log.feed(StepResult(items=[it("Where are you goinq now?", "¿Adónde vas ahora?")],
                        source_rect=(0, 0, 1280, 720)))
    assert log.lines == []
    log.feed(StepResult(items=[], source_rect=(0, 0, 1280, 720)))   # ahora sí se fue (rápido): a un lado, una vez
    assert [ln.text for ln in log.lines] == ["¿Adónde vas ahora?"]
