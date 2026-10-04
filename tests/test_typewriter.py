"""Texto que se escribe letra a letra y cambio de ventana."""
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
FULL = "Well... we lost. Von Karma did a real number on us."


class Local(Translator):
    name = "local"
    online = False

    def __init__(self):
        self.sent = []

    def translate_many(self, texts, src, tgt):
        self.sent += texts
        return ["ES[" + t + "]" for t in texts]


class Script(OcrEngine):
    def __init__(self, texts):
        self.texts, self.i = list(texts), 0

    def recognize(self, img):
        t = self.texts[min(self.i, len(self.texts) - 1)]
        self.i += 1
        width = 14 * len(t)  # la caja crece con el texto
        return [OcrLine(t, 200, 850, width, 60, 0.95)]


class Changing:
    def __init__(self):
        self.i = 0

    def grab(self):
        self.i += 1
        img = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        img[0:40, 0:40] = (self.i * 41) % 255
        return Frame(img, 0, 0, (0, 0, 1920, 1080))

    def close(self):
        pass


def run(texts, monkeypatch, translator=None):
    clock = [100.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    tr = translator or Local()
    p = TranslationPipeline(Changing(), Script(texts), TranslationService(tr, None, "en", "es"),
                            TranslationConfig(stability_passes=2, ignore_dimmed=False, change_threshold=0.01))
    ov = overlay_mod.InplaceOverlay(OverlayConfig(instant_text=False))
    ov.resize(1920, 1080)
    shown = []
    for _ in texts:
        res = p.step()
        ov.update_result(res)
        clock[0] += 0.2
        ov._tick()
        ov._expire_entries()
        shown.append([e.item.translation for e in ov.entries.values()])
    return shown, tr


def test_translates_while_typing_and_ends_with_the_full_sentence(monkeypatch):
    texts = ["Well...", "Well... we", "Well... we lost.", "Well... we lost. Von Karma did",
             FULL, FULL, FULL, FULL, FULL]
    shown, tr = run(texts, monkeypatch)
    # mientras se escribe ya hay traducción (no espera a terminar) y nunca se queda vacío
    assert shown[0] == ["ES[Well...]"]
    assert all(len(s) == 1 for s in shown)
    # pero sin cambiarla a cada letra: como mucho una vez cada LIVE_INTERVAL (pasos de 0,2 s)
    final = [f"ES[{FULL}]"]
    changes = [i for i in range(1, len(shown)) if shown[i] != shown[i - 1] and shown[i] != final]
    assert all(b - a >= 3 for a, b in zip(changes, changes[1:]))     # provisionales: con calma
    done = next(i for i, s_ in enumerate(shown) if s_ == final)
    assert done <= 5                                                  # la definitiva, enseguida
    assert shown[3] != shown[0]  # va avanzando con el texto
    # al final: UNA sola traducción, la de la frase completa (no se queda el trozo del principio)
    assert shown[-1] == [f"ES[{FULL}]"]


def test_pause_mid_sentence_does_not_freeze_the_beginning(monkeypatch):
    partial = "Well... we lost. Von Karma did a real number on"  # a 4 letras del final
    texts = ["Well... we lost.", "Well... we lost.", "Well... we lost.",   # pausa: se da por estable
             partial, partial, FULL, FULL, FULL]
    shown, tr = run(texts, monkeypatch)
    assert shown[-1] == [f"ES[{FULL}]"]                 # antes se reutilizaba la del trozo inicial
    assert FULL in tr.sent


def test_switching_window_pauses_and_hides(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    focused = [True]
    p = TranslationPipeline(Changing(), Script([FULL]), TranslationService(Local(), None, "en", "es"),
                            TranslationConfig(stability_passes=1, ignore_dimmed=False, change_threshold=0.01))
    p.active_provider = lambda: focused[0]
    ov = overlay_mod.InplaceOverlay(OverlayConfig())
    ov.resize(1920, 1080)
    ov.update_result(p.step())
    assert ov.entries
    focused[0] = False                                   # el jugador cambia a otra ventana
    res = p.step()
    assert res.paused and not res.items
    ov.update_result(res)
    assert not ov.entries                                # se oculta al instante
    focused[0] = True
    ov.update_result(p.step())
    assert [e.item.translation for e in ov.entries.values()] == [f"ES[{FULL}]"]
