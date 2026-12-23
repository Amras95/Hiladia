"""Recordar lo ya leído: con el mundo del juego en movimiento, el mismo texto no se vuelve a reconocer; uno distinto
(aunque solo cambie una cifra), sí. Y el chat que sube no pierde líneas."""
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
from a11y.ocr.memory import ReadMemory  # noqa: E402
from a11y.translate import TranslationService, Translator  # noqa: E402

W, H = 640, 200


def world(seed: int, w: int = W, h: int = H) -> np.ndarray:
    """Fondo de juego: manchas suaves de color, distintas en cada imagen."""
    rng = np.random.default_rng(seed)
    n = rng.random((h // 40 + 2, w // 40 + 2, 3)).astype(np.float32) * 110
    return cv2.resize(n, (w, h), interpolation=cv2.INTER_CUBIC).clip(0, 255)


def shot(text: str, seed: int, x: int = 60, y: int = 100):
    """Texto en un panel semitransparente sobre el juego; devuelve (gris, caja)."""
    img = (world(seed) * 0.25 + 12).astype(np.uint8)
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
    cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (225, 230, 235), 1, cv2.LINE_AA)
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (x, y - th, tw, th + base)


def test_same_text_over_another_background_is_remembered():
    mem = ReadMemory()
    g, box = shot("Defeat grey wolves: 3/12", 1)
    mem.add(g, box, "Defeat grey wolves: 3/12", 0.98, now=0.0)
    g2, (x, y, w, h) = shot("Defeat grey wolves: 3/12", 2, x=63, y=98)
    hit = mem.find(g2, (x - 2, y + 1, w + 3, h - 1), now=1.0)   # la caja del detector baila un poco
    assert hit is not None and hit.text == "Defeat grey wolves: 3/12"
    assert hit.box == (x, y, w, h)   # y la posición sale exacta, sin el baile


@pytest.mark.parametrize("other", ["Defeat grey wolves: 4/12", "Defeat grey wolves: 8/12", "Defeat grey wolves: 3/13",
                                   "Defeat grey walves: 3/12", "Defeat grey wolves: 3/12."])
def test_one_different_character_is_read_again(other):
    mem = ReadMemory()
    g, box = shot("Defeat grey wolves: 3/12", 1)
    mem.add(g, box, "Defeat grey wolves: 3/12", 0.98, now=0.0)
    g2, box2 = shot(other, 2)
    assert mem.find(g2, box2, now=1.0) is None


def test_doubtful_readings_need_to_repeat():
    mem = ReadMemory()
    g, box = shot("Quest", 1)
    mem.add(g, box, "Ouest", 0.6, now=0.0)
    assert mem.find(g, box, now=1.0) is None
    mem.add(g, box, "Quest", 0.8, now=1.0)    # otra cosa: sigue en duda
    assert mem.find(g, box, now=2.0) is None
    mem.add(g, box, "Quest", 0.8, now=2.0)    # igual que la anterior: vale
    assert mem.find(g, box, now=3.0).text == "Quest"


def test_old_readings_are_checked_again():
    mem = ReadMemory()
    g, box = shot("Quest", 1)
    mem.add(g, box, "Quest", 0.97, now=0.0)
    assert mem.find(g, box, now=1.0) is not None
    assert mem.find(g, box, now=ReadMemory.MAX_AGE * 2 + 1) is None


def test_engine_only_recognises_what_is_new():
    from a11y.ocr.engines import RapidOcrEngine

    if not RapidOcrEngine.available():
        pytest.skip("RapidOCR no instalado")

    def screen(seed, count):
        img = (world(seed, 1280, 736) * 0.25 + 12).astype(np.uint8)
        for i, t in enumerate(["Speak with the old captain", "The Silent Mines", f"Defeat grey wolves: {count}/12"]):
            cv2.putText(img, t, (100, 150 + i * 120), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (225, 230, 235), 2, cv2.LINE_AA)
        return img

    eng = RapidOcrEngine()
    first = [ln.text for ln in eng.recognize(screen(1, 3))]
    eng.recognize(screen(1, 3))   # (las dudosas valen a la segunda)
    rec, sent = eng._engine.text_recognizer, []
    eng._engine.text_recognizer = lambda crops: (sent.append(len(crops)), rec(crops))[1]
    same = [ln.text for ln in eng.recognize(screen(2, 3))]
    assert same == first and sum(sent) == 0
    after = [ln.text for ln in eng.recognize(screen(3, 4))]
    assert sum(sent) == 1 and any("4/12" in t for t in after)


# ------------------------------------------------------------------ chat que sube
MSGS = ["has anyone seen the blacksmith", "need two more for the crypt", "selling iron ore", "where is the wolf den",
        "thanks for the help", "the merchant moved north", "the event starts soon", "I lost my horse again",
        "meet us at the harbor", "who wants a silver ring", "repair your armor", "good luck everyone"]
ROW = 25


def chat(off: int):
    """Chat semitransparente sobre un paisaje quieto: al llegar una línea, las demás suben."""
    img = world(7, 1280, 720)
    img[300:510, 20:560] = img[300:510, 20:560] * 0.25 + 12
    img = img.astype(np.uint8)
    lines = []
    for i in range(8):
        t, y = MSGS[i + off], 326 + i * ROW
        cv2.putText(img, t, (32, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (225, 230, 235), 1, cv2.LINE_AA)
        (tw, th), base = cv2.getTextSize(t, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
        lines.append((t, (32, y - th, tw, th + base), None))
    return img, lines


class _NoOcr(OcrEngine):
    reads_regions = True

    def recognize(self, img):
        return []


class _Echo(Translator):
    name = "echo"

    def translate_many(self, texts, src, tgt):
        return texts


def test_scrolling_chat_neither_loses_nor_invents_lines():
    p = TranslationPipeline(None, _NoOcr(), TranslationService(_Echo(), None, "en", "es"), TranslationConfig())
    prev, read = chat(0)
    for off in range(1, 5):
        cur, real = chat(off)
        p._last_gray = cv2.cvtColor(prev, cv2.COLOR_BGR2GRAY)
        plan = p._plan_read(_small_gray(prev), _small_gray(cur), Frame(cur, 0, 0, (0, 0, 1280, 720)),
                            cv2.cvtColor(cur, cv2.COLOR_BGR2GRAY), read)
        if plan is not None:   # (None = se lee la pantalla entera: tampoco se pierde nada)
            kept, regions = plan
            for text, (_, y, _, _), _ in kept:
                assert any(text == t and abs(y - r[1]) <= 1 for t, r, _ in real), f"fantasma: {text}"
            for text, (x, y, w, h), _ in real:
                covered = any(rx <= x + 2 and ry <= y + 2 and rx + rw >= x + w - 2 and ry + rh >= y + h - 2
                              for rx, ry, rw, rh in regions)
                assert covered or any(text == k[0] for k in kept), f"perdida: {text}"
        prev, read = cur, real


def test_line_next_to_the_reread_area_is_not_lost():
    """La zona que se relee pisa un poco la línea de encima: esa línea se queda como estaba (dentro de la zona solo se
    ve un trozo suyo)."""
    p = TranslationPipeline(None, _NoOcr(), TranslationService(_Echo(), None, "en", "es"), TranslationConfig())
    img, real = chat(0)
    p._last_read = list(real)
    p._read_shape, p._last_full = (0, 0, 720, 1280), 1e18
    p._last_small = p._pending_small = _small_gray(img)
    p._last_gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    (_, (x, y, w, h), _), last = real[-2], real[-1]
    top = y + h - 5   # la zona empieza 5 px antes de que acabe la penúltima línea
    p._plan_read = lambda *a: (list(real), [(x - 8, top, 500, 60)])
    p._ocr = lambda sub, scale_hint=None: [("wno wonts o silvor", (x, top, w, 5), None), last]
    assert sorted(d[0] for d in p._read(Frame(img, 0, 0, (0, 0, 1280, 720)))) == sorted(t for t, _, _ in real)


def test_equal_readings_can_be_forgotten_one_by_one():
    mem = ReadMemory()
    g, box = shot("Quest", 1)
    mem.add(g, box, "Quest", 0.97, now=0.0)   # el mismo texto puede salir varias veces en pantalla
    mem.add(g, box, "Quest", 0.97, now=0.0)
    mem._items.remove(mem._items[1])
    assert len(mem._items) == 1


def test_screen_full_of_small_text_is_read_only_once():
    """Se nota que hay mucho texto pequeño sin leerla antes a tamaño reducido."""
    class Eng(_NoOcr):
        sizes: list = []

        def text_heights(self, img):
            return [12.0] * 30

        def recognize(self, img):
            self.sizes.append(img.shape[:2])
            return []

    eng = Eng()
    p = TranslationPipeline(None, eng, TranslationService(_Echo(), None, "en", "es"), TranslationConfig())
    p._read(Frame(np.zeros((1080, 1920, 3), np.uint8), 0, 0, (0, 0, 1920, 1080)))
    assert eng.sizes == [(1080, 1920)]
