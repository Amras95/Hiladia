"""Texto que se escribe letra a letra (cinemáticas, diálogos): se lee siempre la frase entera, no el trozo nuevo."""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import pytest  # noqa: E402

from a11y.capture import Frame  # noqa: E402
from a11y.config import TranslationConfig  # noqa: E402
from a11y.layers.translation import TranslationPipeline, _small_gray  # noqa: E402
from a11y.ocr import OcrEngine  # noqa: E402
from a11y.translate import TranslationService, Translator  # noqa: E402

LINE1 = "Sorry, maybe I wasn't clear enough, but a guilty"
LINE2 = "verdict is all that matters to me."
FONT, SIZE, THICK = cv2.FONT_HERSHEY_SIMPLEX, 1.4, 2
X, Y1, Y2, LH = 210, 880, 944, 64


class Echo(Translator):
    name = "echo"

    def translate_many(self, texts, src, tgt):
        return [f"ES {t}" for t in texts]


class RegionOcr(OcrEngine):
    reads_regions = True

    def recognize(self, img):
        return []


def box(letters: int) -> np.ndarray:
    """El cuadro de diálogo con las primeras `letters` letras."""
    img = np.full((1080, 1920, 3), 60, np.uint8)
    cv2.rectangle(img, (0, 820), (1919, 1000), (28, 28, 28), -1)
    cv2.putText(img, LINE1[:letters], (X, Y1), FONT, SIZE, (235, 235, 230), THICK, cv2.LINE_AA)
    if letters > len(LINE1):
        cv2.putText(img, LINE2[:letters - len(LINE1)], (X, Y2), FONT, SIZE, (235, 235, 230), THICK, cv2.LINE_AA)
    return img


def rect_of(letters: int) -> tuple:
    w = cv2.getTextSize(LINE1[:letters].rstrip(), FONT, SIZE, THICK)[0][0]
    return (X, Y1 - 46, w, LH) if letters <= len(LINE1) else (X, Y1 - 46, w, Y2 - Y1 + LH)


@pytest.mark.parametrize("before,after", [(4, 14), (6, 10), (14, 30), (15, 40), (30, len(LINE1)),
                                          (len(LINE1), len(LINE1) + 10), (len(LINE1) + 8, len(LINE1) + 20)])
def test_a_growing_sentence_is_read_whole(before, after):
    prev, cur = box(before), box(after)
    p = TranslationPipeline(None, RegionOcr(), TranslationService(Echo(), None, "en", "es"), TranslationConfig())
    p._last_gray = cv2.cvtColor(prev, cv2.COLOR_BGR2GRAY)
    old = ("lo de antes", rect_of(before), None)
    plan = p._plan_read(_small_gray(prev), _small_gray(cur), Frame(cur, 0, 0, (0, 0, 1920, 1080)),
                        cv2.cvtColor(cur, cv2.COLOR_BGR2GRAY), [old])
    if plan is None:
        return   # la pantalla entera: también vale
    _kept, regions = plan
    x, y, w, h = rect_of(after)
    assert any(rx <= x and ry <= y and rx + rw >= x + w and ry + rh >= y + h for rx, ry, rw, rh in regions), regions
