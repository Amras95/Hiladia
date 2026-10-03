"""La traducción debe mantenerse mientras el texto siga en pantalla (imagen quieta o lecturas con ruido)."""
from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.capture import Frame  # noqa: E402
from a11y.config import OverlayConfig, TranslationConfig  # noqa: E402
from a11y.layers.translation import TranslationPipeline  # noqa: E402
from a11y.ocr import OcrEngine, OcrLine  # noqa: E402
from a11y.translate import TranslationService, Translator  # noqa: E402
from a11y.ui import overlay as overlay_mod  # noqa: E402

app = QApplication.instance() or QApplication([])


class Script(OcrEngine):
    def __init__(self, texts):
        self.texts = list(texts)
        self.calls = 0

    def recognize(self, img):
        t = self.texts[min(self.calls, len(self.texts) - 1)]
        self.calls += 1
        return [OcrLine(t, 560, 570, 690, 33, 0.9)] if t else []


class Frames:
    """Imagen quieta salvo cuando el guion pide un cambio."""

    def __init__(self, change_at):
        self.i = 0
        self.change_at = set(change_at)
        self.img = np.full((1080, 1920, 3), 40, dtype=np.uint8)

    def grab(self):
        if self.i in self.change_at:
            self.img = self.img.copy()
            self.img[0:10, 0:10] = (self.i * 37) % 255  # cambio pequeño pero detectable
            self.img[500:520, :] = (self.i * 53) % 255
        self.i += 1
        return Frame(self.img, 0, 0, (0, 0, 1920, 1080))

    def close(self):
        pass


class Tr(Translator):
    name = "tr"

    def translate_many(self, texts, src, tgt):
        return ["¿Quieres continuar desde esta partida guardada?" for _ in texts]


def run(steps, ocr_texts, change_at, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    ov = overlay_mod.InplaceOverlay(OverlayConfig())
    ov.resize(1920, 1080)
    p = TranslationPipeline(Frames(change_at), Script(ocr_texts), TranslationService(Tr(), None, "en", "es"),
                            TranslationConfig(stability_passes=2, ignore_dimmed=False, change_threshold=0.01))
    visible = []
    for _ in range(steps):
        res = p.step()
        if res is not None:
            ov.update_result(res)
        clock[0] += 0.7
        ov._expire_entries()
        visible.append(any(e.item.translation for e in ov.entries.values()))
    return visible


def test_static_screen_keeps_translation(monkeypatch):
    # Antes: la imagen quieta dejaba al overlay sin datos y la traducción desaparecía a los 0,6 s
    visible = run(12, ["Resume playing from this saved game data?"], change_at=[0], monkeypatch=monkeypatch)
    first = visible.index(True)
    assert all(visible[first:]), visible


def test_ocr_jitter_keeps_translation(monkeypatch):
    a = "Resume playing from this saved game data?"
    b = "Resume playing from this saved game data ?"
    c = "Resume playlng from this saved game data?"
    texts = [a, a, b, c, a, b, "", a, c, b]  # incluye una lectura en la que el OCR no ve nada
    visible = run(len(texts), texts, change_at=range(len(texts)), monkeypatch=monkeypatch)
    first = visible.index(True)
    assert all(visible[first:]), visible


def test_old_translation_does_not_stick_while_new_text_is_pending(monkeypatch):
    """Una traducción vieja no se queda indefinidamente encima de un texto nuevo que aún no se ha traducido."""
    from a11y.layers.translation import StepResult, TranslatedItem

    clock = [1000.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    ov = overlay_mod.InplaceOverlay(OverlayConfig())
    ov.resize(1920, 1080)
    rect = (100, 900, 600, 40)
    ov.update_result(StepResult(items=[TranslatedItem("Well, we lost", "Well, we lost", "Bueno, perdimos", rect)]))
    for _ in range(10):  # el texto de debajo sigue cambiando (se escribe) y aún no tiene traducción
        clock[0] += 0.5
        ov.update_result(StepResult(items=[TranslatedItem("Well, we lost.", "Well, we lost.", None, rect)]))
        ov._expire_entries()
    assert not ov.entries


def test_stuck_items_do_not_keep_old_translation(monkeypatch):
    from a11y.layers.translation import StepResult, TranslatedItem

    clock = [1000.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    ov = overlay_mod.InplaceOverlay(OverlayConfig())
    ov.resize(1920, 1080)
    rect = (100, 900, 600, 40)
    ov.update_result(StepResult(items=[TranslatedItem("Letter", "Letter", "Carta", rect)]))
    clock[0] += 0.5
    ov.update_result(StepResult(items=[TranslatedItem("Letters", "Letters", None, rect, stuck=True)]))
    assert ov.entries["Letter"].last_seen == 1000.0
