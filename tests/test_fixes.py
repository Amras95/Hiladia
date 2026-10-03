"""Regresiones: peticiones a Google, enmascarado de la propia ventana y espera tras errores."""
from __future__ import annotations

import numpy as np

from a11y.capture import Frame
from a11y.config import TranslationConfig
from a11y.layers.translation import TranslationPipeline
from a11y.ocr import OcrEngine, OcrLine
from a11y.translate import TranslationError, TranslationService, Translator
from a11y.translate.engines import GoogleTranslator, parse_gtx


def test_parse_gtx_keeps_newlines():
    data = [[["Continuar\n", "Continue\n", None, None, 10], ["Cargar", "Load", None, None, 10]], None, "en"]
    assert parse_gtx(data).split("\n") == ["Continuar", "Cargar"]


class FakeGoogle(GoogleTranslator):
    MIN_INTERVAL = 0

    def __init__(self, merge=False):
        super().__init__()
        self.calls: list[str] = []
        self.merge = merge

    def _request(self, text, src, tgt):
        self.calls.append(text)
        out = "\n".join("ES:" + t for t in text.split("\n"))
        return out.replace("\n", " ", 1) if self.merge and "\n" in out else out


def test_google_sends_one_request_per_batch():
    g = FakeGoogle()
    texts = [f"text {i}" for i in range(35)]
    assert g.translate_many(texts, "en", "es") == [f"ES:text {i}" for i in range(35)]
    assert len(g.calls) == 1


def test_google_mismatch_never_floods():
    g = FakeGoogle(merge=True)
    out = g.translate_many([f"text {i}" for i in range(35)], "en", "es")
    assert len(g.calls) == 1 + GoogleTranslator.MAX_SINGLE   # antes: 1 + 35 -> HTTP 429
    assert sum(1 for o in out if o) == GoogleTranslator.MAX_SINGLE  # el resto, en el siguiente paso


class OneLineOcr(OcrEngine):
    def __init__(self):
        self.seen_black = None

    def recognize(self, img):
        self.seen_black = bool((img[0:50, 0:50] == 0).all())
        return [OcrLine("Continue", 100, 100, 120, 30, 0.99)]


class Grab:
    def __init__(self):
        self.i = 0

    def grab(self):
        self.i += 1
        img = np.full((300, 400, 3), 200, dtype=np.uint8)
        img[-1, -1] = self.i % 255  # fuerza "imagen cambiada"
        img[:, :, 0] = (np.arange(400) * self.i) % 255
        return Frame(img, 1000, 500, (1000, 500, 400, 300))

    def close(self):
        pass


class Failing(Translator):
    name = "failing"

    def __init__(self):
        self.calls = 0

    def translate_many(self, texts, src, tgt):
        self.calls += 1
        raise TranslationError("Google ha limitado las peticiones", rate_limited=True)


def test_own_window_is_masked_and_errors_back_off():
    ocr_engine = OneLineOcr()
    tr = Failing()
    p = TranslationPipeline(Grab(), ocr_engine, TranslationService(tr, None, "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1, change_threshold=0))
    p.mask_provider = lambda: [(990, 490, 70, 70)]  # tapa la esquina superior izquierda del fotograma
    results = [p.step() for _ in range(6)]
    assert ocr_engine.seen_black
    assert tr.calls == 1                       # no reintenta en cada fotograma
    assert "reintento en" in results[-1].error  # el estado dice la verdad, no "esperando"
