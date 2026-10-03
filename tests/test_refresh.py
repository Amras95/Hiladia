"""El texto nuevo debe aparecer aunque el cambio en la imagen sea pequeño o lento, y la app relee cada X ms."""
from __future__ import annotations

import os
import tempfile
import time

import numpy as np

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())

import cv2  # noqa: E402

from a11y.capture import Frame  # noqa: E402
from a11y.config import TranslationConfig  # noqa: E402
from a11y.layers.translation import TranslationPipeline, _small_gray, changed_amount  # noqa: E402
from a11y.ocr import OcrEngine, OcrLine, group_lines  # noqa: E402
from a11y.translate import TranslationService, Translator  # noqa: E402


class Echo(Translator):
    name = "echo"

    def translate_many(self, texts, src, tgt):
        return [f"<{t}>" for t in texts]


class Counting(OcrEngine):
    def __init__(self, text="Hello there"):
        self.text = text
        self.calls = 0

    def recognize(self, img):
        self.calls += 1
        return [OcrLine(self.text, 100, 900, 600, 30, 0.95)]


class Seq:
    def __init__(self, frames):
        self.frames = list(frames)

    def grab(self):
        img = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        return Frame(img, 0, 0, (0, 0, img.shape[1], img.shape[0]))

    def close(self):
        pass


def dialogue(text: str, brightness: int = 40) -> np.ndarray:
    """Pantalla de 1920x1080 con un cuadro de diálogo abajo y una línea de texto."""
    img = np.full((1080, 1920, 3), brightness, np.uint8)
    cv2.rectangle(img, (60, 820), (1860, 1040), (90, 50, 20), -1)
    cv2.putText(img, text, (100, 920), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (255, 255, 255), 2, cv2.LINE_AA)
    return img


def test_small_text_change_is_detected():
    a = _small_gray(dialogue("Well, we lost. Von Karma did a real number on us."))
    b = _small_gray(dialogue("Yes. Von Karma got what he had been pushing for."))
    global_mean = float(np.abs(a - b).mean())
    assert global_mean < 1.5            # con la media de toda la pantalla pasaba desapercibido
    assert changed_amount(a, b) >= 1.5  # mirando por zonas, sí se detecta


def test_noise_is_not_a_change():
    a = dialogue("Hello there")
    rng = np.random.default_rng(1)
    b = np.clip(a.astype(np.int16) + rng.integers(-3, 4, a.shape), 0, 255).astype(np.uint8)
    assert changed_amount(_small_gray(a), _small_gray(b)) < 1.5


def _pipeline(frames, ocr, **cfg):
    cfg = TranslationConfig(ignore_dimmed=False, stability_passes=1, **cfg)
    return TranslationPipeline(Seq(frames), ocr, TranslationService(Echo(), None, "en", "es"), cfg)


def test_slow_change_accumulates_against_last_reading():
    """Un fundido lento: cada paso cambia poco respecto al anterior, pero mucho respecto a lo que se leyó."""
    frames = [dialogue("Hello there", 40 + 2 * i) for i in range(12)]
    ocr = Counting()
    p = _pipeline(frames, ocr, refresh_ms=0)
    for _ in range(12):
        p.step()
    assert ocr.calls >= 2  # se volvió a leer en algún momento del fundido


def test_forced_refresh_rereads_static_screen():
    img = dialogue("Hello there")
    ocr = Counting()
    p = _pipeline([img], ocr, refresh_ms=50)
    p.step()
    p.step()
    assert ocr.calls == 1           # imagen idéntica: sin OCR
    time.sleep(0.07)
    p.step()
    assert ocr.calls == 2           # pasó el tiempo de relectura: se lee aunque no cambie
    ocr2 = Counting()
    p2 = _pipeline([img], ocr2, refresh_ms=0)
    p2.step()
    time.sleep(0.07)
    p2.step()
    assert ocr2.calls == 1          # 0 = solo al detectar cambios


def test_untranslatable_text_is_not_pending():
    class Empty(Translator):
        name = "empty"

        def translate_many(self, texts, src, tgt):
            return ["" for _ in texts]

    img = dialogue("Latter:")
    ocr = Counting("Latter:")
    cfg = TranslationConfig(ignore_dimmed=False, stability_passes=1, refresh_ms=0)
    p = TranslationPipeline(Seq([img]), ocr, TranslationService(Empty(), None, "en", "es"), cfg)
    r = p.step()
    assert r.items[0].translation is None and r.items[0].stuck
    r = p.step()
    assert ocr.calls == 1 and r.changed is False  # no se queda releyendo esperando una traducción


def _l(text, x, y, w=200, h=30):
    return OcrLine(text, x, y, w, h, 0.95)


def test_menu_items_are_not_merged():
    pars = group_lines([_l("Load", 860, 400, 90), _l("Title Selection", 820, 440, 200)])
    assert sorted(p.text for p in pars) == ["Load", "Title Selection"]
    pars = group_lines([_l("AAI2: Prosecutor's Gambit", 100, 100, 380), _l("Episode 3", 100, 138, 140)])
    assert len(pars) == 2


def test_dialogue_still_merged():
    pars = group_lines([_l("I saw Miles", 100, 900, 200), _l("Edgeworth there.", 100, 938, 260)])
    assert [p.text for p in pars] == ["I saw Miles Edgeworth there."]
    pars = group_lines([_l("Well, we lost. Von Karma did a real", 100, 900, 600),
                        _l("number on us.", 100, 938, 220)])
    assert len(pars) == 1


def test_row_of_buttons_is_not_one_phrase():
    pars = group_lines([_l("History", 957, 680, 67, 26), _l("Autoplay", 1042, 680, 100, 27),
                        _l("Options", 1158, 680, 94, 26)])
    assert sorted(p.text for p in pars) == ["Autoplay", "History", "Options"]
    # una frase que el OCR partió en dos trozos sí se une
    pars = group_lines([_l("Well, I don't know how things", 100, 500, 420), _l("went down.", 540, 500, 150)])
    assert [p.text for p in pars] == ["Well, I don't know how things went down."]


def test_rapidocr_reads_every_line_of_long_dialogue():
    """El clasificador de orientación de RapidOCR "giraba" la 2.ª línea y desaparecía."""
    import pytest

    from a11y.ocr.engines import RapidOcrEngine
    if not RapidOcrEngine.available():
        pytest.skip("RapidOCR no instalado")
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("LiberationSerif-Regular.ttf", 39)
    except OSError:
        pytest.skip("sin fuente serif")
    img = Image.new("RGB", (1280, 300), (40, 40, 40))
    d = ImageDraw.Draw(img)
    d.text((140, 60), "Von Karma had gotten Samson to falsely testify against", font=font, fill=(240, 240, 240))
    d.text((140, 102), "himself to being an accessory to murder in court.", font=font, fill=(240, 240, 240))
    eng = RapidOcrEngine()
    eng.warmup()
    assert eng._engine.use_angle_cls is False
    texts = [l.text for l in eng.recognize(cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR))]
    assert any("accessory" in t for t in texts)
