"""Dos velocidades: la traducción local aparece al instante y la buena la sustituye en segundo plano."""
from __future__ import annotations

import threading
import time

import numpy as np

from a11y.capture import Frame
from a11y.config import TranslationConfig
from a11y.layers.translation import TranslationPipeline
from a11y.ocr import OcrEngine, OcrLine
from a11y.translate import TranslationCache, TranslationError, TranslationService, Translator


class Fast(Translator):
    name = "local"
    online = False

    def translate_many(self, texts, src, tgt):
        return ["LITERAL " + t for t in texts]


class Best(Translator):
    name = "llm"

    def __init__(self, delay=0.2, fail_first=False):
        self.delay = delay
        self.fail_first = fail_first
        self.calls = 0
        self.gate = threading.Event()
        self.gate.set()

    def translate_many(self, texts, src, tgt):
        self.calls += 1
        if self.fail_first and self.calls == 1:
            raise TranslationError("saturado", rate_limited=True)
        self.gate.wait(5)
        time.sleep(self.delay)
        return ["BUENA " + t for t in texts]


def wait_for(fn, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.02)
    return None


def test_fast_first_then_best_and_cached(tmp_path):
    cache = TranslationCache(tmp_path / "c.sqlite")
    best = Best()
    svc = TranslationService(best, cache, "en", "es", fast=Fast())
    assert svc.translate(["Von Karma did a real number on us."]) == {
        "Von Karma did a real number on us.": "LITERAL Von Karma did a real number on us."}
    up = wait_for(svc.pop_upgrades)
    assert up == {"Von Karma did a real number on us.": "BUENA Von Karma did a real number on us."}
    svc.close()
    # siguiente sesión: sale directamente la buena de la caché, sin traducir nada
    svc2 = TranslationService(Best(), cache, "en", "es", fast=Fast())
    assert svc2.cached(["Von Karma did a real number on us."]) == up
    assert svc2.pending_upgrades == 0
    svc2.close()


def test_upgrade_waits_when_best_is_blocked(tmp_path):

    best = Best(fail_first=True)
    svc = TranslationService(best, None, "en", "es", fast=Fast())
    svc.translate(["Hello there, traveler."])
    wait_for(lambda: best.calls >= 1)
    assert svc.pop_upgrades() == {} and svc.pending_upgrades == 1  # se queda en cola, no se pierde
    svc._upgrade_blocked_until = 0  # fin de la pausa
    with svc._cond:
        svc._cond.notify()
    assert wait_for(svc.pop_upgrades) == {"Hello there, traveler.": "BUENA Hello there, traveler."}
    svc.close()


class OneText(OcrEngine):
    def recognize(self, img):
        return [OcrLine("Well... we lost.", 10, 10, 300, 30, 0.95)]


class Still:
    img = np.full((100, 400, 3), 30, dtype=np.uint8)

    def grab(self):
        return Frame(self.img, 0, 0, (0, 0, 400, 100))

    def close(self):
        pass


def test_pipeline_swaps_in_better_translation_on_static_screen():
    best = Best(delay=0.3)
    p = TranslationPipeline(Still(), OneText(), TranslationService(best, None, "en", "es", fast=Fast()),
                            TranslationConfig(stability_passes=1, ignore_dimmed=False))
    r1 = p.step()
    assert r1.items[0].translation == "LITERAL Well... we lost."
    assert wait_for(lambda: p.step().items[0].translation == "BUENA Well... we lost.")
    p.close()
