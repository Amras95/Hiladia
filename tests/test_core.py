"""Tests del núcleo (sin interfaz). Ejecutar con:  python -m pytest -q"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())

from a11y.capture import Frame
from a11y.capture.grabber import apply_region
from a11y.config import AppConfig, TranslationConfig
from a11y.layers.translation import TranslationPipeline
from a11y.ocr import OcrEngine, OcrLine, group_lines, keep_paragraph
from a11y.platform.win32 import parse_hotkey
from a11y.translate import TranslationCache, TranslationService, Translator


# ----------------------------------------------------------------- fakes
class FakeTranslator(Translator):
    name = "fake"

    def __init__(self):
        self.calls: list[list[str]] = []

    def translate_many(self, texts, src, tgt):
        self.calls.append(list(texts))
        return [f"[{tgt}] {t}" for t in texts]


class FakeOcr(OcrEngine):
    name = "fake"

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def recognize(self, image_bgr):
        self.calls += 1
        return self.script.pop(0) if len(self.script) > 1 else self.script[0]


class FakeGrabber:
    def __init__(self, frames):
        self.frames = list(frames)

    def grab(self):
        img = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        return Frame(img, 100, 200, (0, 0, 1920, 1080))

    def close(self):
        pass


def line(text, x, y, w=400, h=28, conf=0.95):
    return OcrLine(text, x, y, w, h, conf)


def noise(seed):
    return np.random.default_rng(seed).integers(0, 255, (360, 640, 3), dtype=np.uint8)


# ------------------------------------------------------------------ tests
def test_grouping_joins_dialogue_lines_and_separates_hud():
    lines = [
        line("Welcome, traveler. The ancient gate has been", 100, 500, 700),
        line("sealed for a thousand years.", 100, 538, 420),
        line("HP 120/120", 1000, 30, 140),
        line("Press E to interact", 60, 200, 260),
    ]
    pars = group_lines(lines)
    texts = sorted(p.text for p in pars)
    assert "Welcome, traveler. The ancient gate has been sealed for a thousand years." in texts
    assert len(pars) == 3


def test_grouping_hyphen_and_cjk():
    pars = group_lines([line("extraordi-", 0, 0), line("nary power", 0, 32)])
    assert pars[0].text == "extraordinary power"
    pars = group_lines([line("こんにちは", 0, 0), line("世界", 0, 32)], cjk=True)
    assert pars[0].text == "こんにちは世界"


def test_filters_numeric_hud():
    assert not keep_paragraph("HP 120/120", 2, True)
    assert not keep_paragraph("x3", 2, True)
    assert keep_paragraph("Press E to interact", 2, True)
    assert keep_paragraph("HP 120/120", 2, False)


def test_cache_roundtrip(tmp_path: Path):
    cache = TranslationCache(tmp_path / "c.sqlite")
    cache.put_many("g", "en", "es", {"Hello": "Hola"})
    assert cache.get_many("g", "en", "es", ["Hello", "Bye"]) == {"Hello": "Hola"}
    assert cache.count() == 1


def test_service_uses_cache_second_time(tmp_path: Path):
    tr = FakeTranslator()
    svc = TranslationService(tr, TranslationCache(tmp_path / "c.sqlite"), "en", "es")
    assert svc.translate(["Hello", "World"]) == {"Hello": "[es] Hello", "World": "[es] World"}
    assert svc.translate(["Hello"]) == {"Hello": "[es] Hello"}
    assert len(tr.calls) == 1
    assert svc.stats.cache_hits == 1


def test_pipeline_waits_for_stable_text_typewriter(tmp_path: Path):
    """Texto que se escribe letra a letra: solo se traduce la versión final."""
    ocr = FakeOcr([[line("Hel", 10, 10)], [line("Hello wor", 10, 10)],
                   [line("Hello world", 10, 10)], [line("Hello world", 10, 10)]])
    grabber = FakeGrabber([noise(1), noise(2), noise(3), noise(4)])
    tr = FakeTranslator()
    cfg = TranslationConfig(ignore_dimmed=False, stability_passes=2)
    p = TranslationPipeline(grabber, ocr, TranslationService(tr, TranslationCache(tmp_path / "c.sqlite"), "en", "es"), cfg)

    r1, r2, r3, r4 = (p.step() for _ in range(4))
    assert r1.items[0].translation is None
    assert r2.items[0].translation is None
    assert r3.items[0].translation is None
    assert r4.items[0].translation == "[es] Hello world"
    assert tr.calls == [["Hello world"]]
    # coordenadas pasadas a escritorio (offset del fotograma 100,200)
    assert r4.items[0].rect[:2] == (110, 210)


def test_pipeline_unchanged_frame_skips_ocr_and_confirms(tmp_path: Path):
    img = noise(7)
    ocr = FakeOcr([[line("Open the door", 10, 10)]])
    tr = FakeTranslator()
    p = TranslationPipeline(FakeGrabber([img]), ocr,
                            TranslationService(tr, TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=2))
    r1 = p.step()
    assert r1.items[0].translation is None
    r2 = p.step()  # misma imagen: sin OCR, pero el texto se da por estable
    assert ocr.calls == 1
    assert r2.items[0].translation == "[es] Open the door"
    r3 = p.step()  # nada nuevo: sin OCR, pero se reenvía lo que hay para que el overlay no lo borre
    assert r3.changed is False and r3.items[0].translation == "[es] Open the door"
    assert ocr.calls == 1


def test_pipeline_cache_hit_is_instant(tmp_path: Path):
    cache = TranslationCache(tmp_path / "c.sqlite")
    cache.put_many("fake", "en", "es", {"Save game": "Guardar partida"})
    p = TranslationPipeline(FakeGrabber([noise(1)]), FakeOcr([[line("Save game", 0, 0)]]),
                            TranslationService(FakeTranslator(), cache, "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=3))
    assert p.step().items[0].translation == "Guardar partida"


def test_region_and_hotkeys_and_config(tmp_path: Path):
    assert apply_region((0, 0, 1920, 1080), [0, 2 / 3, 1, 1 / 3]) == (0, 720, 1920, 360)
    assert apply_region((100, 0, 800, 600), None) == (100, 0, 800, 600)
    assert parse_hotkey("Ctrl+Alt+T") == (0x2 | 0x1, ord("T"))
    assert parse_hotkey("Shift+F9") == (0x4, 0x78)
    assert parse_hotkey("Ctrl+Alt") is None
    cfg = AppConfig()
    cfg.overlay.font_size = 30
    cfg.save()
    assert AppConfig.load().overlay.font_size == 30


@pytest.mark.skipif(not __import__("importlib").util.find_spec("rapidocr_onnxruntime"), reason="sin RapidOCR")
def test_real_ocr_on_synthetic_scene(tmp_path: Path):
    from PIL import Image, ImageDraw, ImageFont
    from a11y.ocr import create_ocr

    img = Image.new("RGB", (1280, 720), (30, 40, 60))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 28)
    except OSError:
        font = ImageFont.load_default(size=28)
    d.text((100, 500), "Welcome, traveler. The ancient gate has been", font=font, fill="white")
    d.text((100, 540), "sealed for a thousand years.", font=font, fill="white")
    d.text((1000, 30), "HP 120/120", font=font, fill=(255, 80, 80))
    bgr = np.ascontiguousarray(np.array(img)[:, :, ::-1])
    tr = FakeTranslator()
    p = TranslationPipeline(FakeGrabber([bgr]), create_ocr("auto", "en"),
                            TranslationService(tr, TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1))
    res = p.step()
    texts = [it.key for it in res.items]
    assert len(texts) == 1, texts  # el HUD numérico se descarta
    assert texts[0].lower().startswith("welcome, traveler")
    assert "thousand years" in texts[0]


def test_grouping_nameplate_and_split_rows():
    """Casos reales (Ace Attorney): placa del nombre, línea partida en dos trozos y títulos apilados."""
    red, dark = (128, 32, 47), (41, 34, 34)
    lines = [
        OcrLine("Fender", 228, 749, 152, 49, 0.86, red),
        OcrLine("...And that's pretty much how things", 213, 837, 976, 70, 0.9, dark),
        OcrLine(" went down.", 1169, 849, 324, 46, 0.86, dark),
        OcrLine("Those are the facts of IS-7 as far as I'm concerned.", 214, 909, 1342, 54, 0.92, dark),
    ]
    texts = [p.text for p in group_lines(lines)]
    assert texts == ["Fender", "...And that's pretty much how things went down. "
                               "Those are the facts of IS-7 as far as I'm concerned."]
    titles = [OcrLine("Episode 3", 337, 316, 143, 35, 0.86, dark), OcrLine("Turnabout Legacy", 337, 351, 354, 54, 0.87, dark),
              OcrLine("Latter: The Identity of the Body", 332, 427, 495, 43, 0.9, dark)]
    assert [p.text for p in group_lines(titles)] == ["Episode 3", "Turnabout Legacy", "Latter: The Identity of the Body"]


def test_sample_style_reads_box_and_letter_colors():
    from a11y.layers.translation import sample_style

    img = np.zeros((100, 300, 3), dtype=np.uint8)
    img[:] = (34, 34, 41)            # fondo oscuro (BGR)
    img[40:60, 50:250:4] = (235, 243, 243)  # "letras" claras
    st = sample_style(img, 40, 35, 220, 30, 1)
    assert st.bg == (41, 34, 34) and st.fg == (243, 243, 235)
    assert round(st.line_h) == 30
