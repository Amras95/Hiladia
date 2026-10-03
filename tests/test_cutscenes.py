"""Cinemáticas: frases que pasan solas, recordadas y puestas al instante la próxima vez; teclas en las frases,
palabras resaltadas y restos de letras."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from a11y.capture import Frame  # noqa: E402
from a11y.config import TranslationConfig  # noqa: E402
from a11y.layers.cutscene import SCALE, CutsceneMemory  # noqa: E402
from a11y.layers.translation import (TextStyle, TranslatedItem, TranslationPipeline, _plate_still_valid,  # noqa: E402
                                     attach_edge_icons, mark_highlights)
from a11y.ocr import OcrLine  # noqa: E402
from a11y.ocr.base import OcrEngine  # noqa: E402
from a11y.translate import TranslationService, Translator  # noqa: E402

W, H = 960, 540
LINES = {"A": "The night of the murder was cold.", "B": "Nobody heard the shot that night.",
         "C": "Then the lights went out."}


def _font(size=30):
    for name in ("DejaVuSans.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def scene(text: str = "", upto: float = 1.0) -> np.ndarray:
    img = Image.new("RGB", (W, H), (30, 32, 40))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 400, W, 540), fill=(20, 20, 24))
    if text:
        shown = text[: max(1, int(round(len(text) * upto)))]
        d.text((60, 430), shown, font=_font(), fill=(235, 235, 235))
    return np.ascontiguousarray(np.array(img)[:, :, ::-1])


def small(bgr):
    g = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)


class Watch:
    available = True

    def __init__(self):
        self.last_press = 0.0

    def pressed_since(self, t):
        return self.last_press > t


def item(key, started):
    st = TextStyle((20, 20, 24), (235, 235, 235), 34)
    return TranslatedItem(key, key, "ES " + key, (56, 426, 560, 44), st, role="dialogue", started=started)


def test_lines_that_change_by_themselves_are_remembered_and_recognised(tmp_path):
    mem = CutsceneMemory(tmp_path, "Ace Attorney")
    watch = Watch()
    fr = (0, 0, W, H)
    t = 100.0
    mem.observe([item(LINES["A"], t)], small(scene(LINES["A"])), fr, t + 0.8, watch)
    mem.observe([item(LINES["B"], t + 2)], small(scene(LINES["B"])), fr, t + 3.0, watch)    # sola: sin pulsar
    watch.last_press = t + 4                                                                # el jugador pulsa
    mem.observe([item(LINES["C"], t + 4.2)], small(scene(LINES["C"])), fr, t + 5.0, watch)
    mem.close()
    assert len(mem.runs) == 1 and len(mem.runs[0]) == 2
    assert len(list(Path(tmp_path).rglob("*.png"))) == 2

    again = CutsceneMemory(tmp_path, "Ace Attorney")      # otra partida: se lee de disco
    hits = again.watch(small(scene(LINES["B"], 0.45)), fr, 200.0)
    assert [h.key for h in hits] == [LINES["B"]] and hits[0].progress is not None   # empezando a salir
    hits = again.watch(small(scene(LINES["B"])), fr, 200.6)
    assert hits[0].progress is None                                                  # ya entera
    assert again.watch(small(scene("")), fr, 201.0) == []
    assert again.watch(small(scene(LINES["C"])), fr, 202.0) == []                    # esa no pasó sola


def test_without_knowing_the_buttons_nothing_is_recorded(tmp_path):
    mem = CutsceneMemory(tmp_path, "x")
    mem.observe([item(LINES["A"], 1.0)], small(scene(LINES["A"])), (0, 0, W, H), 2.0, None)
    mem.observe([item(LINES["B"], 3.0)], small(scene(LINES["B"])), (0, 0, W, H), 4.0, None)
    mem.close()
    assert mem.runs == []


def test_pipeline_shows_a_remembered_line_before_the_ocr(tmp_path):
    mem = CutsceneMemory(tmp_path, "g")
    watch = Watch()
    mem.observe([item(LINES["A"], 1.0)], small(scene(LINES["A"])), (0, 0, W, H), 1.5, watch)
    mem.observe([item(LINES["B"], 3.0)], small(scene(LINES["B"])), (0, 0, W, H), 4.0, watch)
    mem.close()

    calls = []

    class Ocr(OcrEngine):
        def recognize(self, img):
            calls.append(1)
            return []

    class Grab:
        def grab(self):
            return Frame(scene(LINES["B"], 0.5), 0, 0, (0, 0, W, H))

        def close(self):
            pass

    class Tr(Translator):
        name = "t"

        def translate_many(self, texts, s, t):
            return ["ES " + x for x in texts]

    p = TranslationPipeline(Grab(), Ocr(), TranslationService(Tr(), None, "en", "es"), TranslationConfig())
    p.cutscenes = CutsceneMemory(tmp_path, "g")
    p._translations[LINES["B"]] = "Nadie oyó el disparo aquella noche."
    res = p.step()
    assert calls == []                                   # sin esperar al OCR
    assert [(it.key, it.translation) for it in res.items] == [(LINES["B"], "Nadie oyó el disparo aquella noche.")]
    assert res.items[0].progress is not None             # se va escribiendo al ritmo del juego


# ------------------------------------------------------------------- teclas, colores, restos de letras
def _dialog_with_keys():
    img = Image.new("RGB", (1300, 160), (35, 35, 40))
    d = ImageDraw.Draw(img)
    f = _font(34)
    d.text((20, 20), "First, I recall the", font=f, fill=(235, 235, 235))
    x = 20 + d.textlength("First, I recall the ", font=f)
    d.text((x, 20), "information", font=f, fill=(230, 110, 30))
    x += d.textlength("information ", font=f)
    d.text((x, 20), "we've gathered with", font=f, fill=(235, 235, 235))
    x += d.textlength("we've gathered with ", font=f)
    d.rounded_rectangle((x, 18, x + 38, 56), 5, fill=(240, 240, 240))
    d.text((x + 4, 18), "Q", font=_font(16), fill=(20, 20, 20))
    d.text((x + 44, 20), ",", font=f, fill=(235, 235, 235))
    return np.ascontiguousarray(np.array(img)[:, :, ::-1]), x


def test_key_at_the_end_of_a_line_and_coloured_words():
    img, kx = _dialog_with_keys()
    line = OcrLine("First, I recall the information we've gathered with", 20, 22, kx - 26, 38, 0.95)
    out = attach_edge_icons(img, [line])
    assert len(out) == 1 and out[0].text.startswith("First, I recall the information we've gathered with [")
    assert out[0].text.endswith("],") and len(out[0].icons) == 1
    marked = mark_highlights(img, out[0])
    assert "{information}" in marked.text and len(marked.highlights) == 1
    r, g, b = marked.highlights[0]
    assert r > 180 and 60 < g < 160 and b < 90


def test_highlight_marks_travel_through_deepl_and_are_dropped_for_other_engines():
    from a11y.glossary.protect import TermProtector

    prep = TermProtector({}).prepare("I recall the {information} with [Q].", xml=True)
    assert "<hl>information</hl>" in prep.text and "<keep>[Q]</keep>" in prep.text
    assert prep.restore("Recuerdo la <hl>información</hl> con <keep>[Q]</keep>.") == "Recuerdo la {información} con [Q]."

    sent = []

    class Plain(Translator):
        name = "plain"

        def translate_many(self, texts, s, t):
            sent.extend(texts)
            return ["ES " + x for x in texts]

    TranslationService(Plain(), None, "en", "es").translate(["I recall the {information}."])
    assert sent == ["I recall the information."]


def test_plate_is_redone_when_letters_appear_outside_what_was_erased():
    from a11y.layers.plate import clean_plate

    def frame(n):
        img = Image.new("RGB", (400, 80), (40, 40, 40))
        ImageDraw.Draw(img).text((10, 20), "March 14"[:n], font=_font(30), fill=(60, 200, 40))
        return np.ascontiguousarray(np.array(img)[:, :, ::-1])

    half = frame(4)
    plate, prect, alpha = clean_plate(half, (8, 18, 200, 40), (60, 200, 40), (40, 40, 40), 34, with_alpha=True)
    assert _plate_still_valid(plate, prect, Frame(half, 0, 0, (0, 0, 400, 80)), alpha)
    full = frame(8)   # el resto de las letras ya ha salido: con el fondo de antes quedarían sin borrar
    assert not _plate_still_valid(plate, prect, Frame(full, 0, 0, (0, 0, 400, 80)), alpha)


def _pipeline():
    class Ocr(OcrEngine):
        def recognize(self, img):
            return []

    class Tr(Translator):
        name = "t"

        def translate_many(self, texts, s, t):
            return ["ES " + x for x in texts]

    return TranslationPipeline(None, Ocr(), TranslationService(Tr(), None, "en", "es"), TranslationConfig())


def test_same_sentence_keeps_one_key_even_if_colours_or_key_letter_flicker():
    p = _pipeline()
    st = lambda: TextStyle((0, 0, 0), (255, 255, 255), 30)  # noqa: E731
    first = st()
    first.highlights = [(230, 110, 30)]
    reads = ["I recall the {information} with [Q].", "I recall the information with [*].",
             "I recall the information with [Q].", "I recall the {information} with [*]."]
    got = []
    for k in reads:
        s = first if "{" in k else st()
        got.append(p._stable_marks([k], [(k, (0, 0, 10, 10), s)])[0])
        if "{" not in k:
            assert s.highlights == [(230, 110, 30)]   # sigue pintándose del mismo color
    assert set(got) == {"I recall the {information} with [Q]."}


def test_ocr_wins_when_it_reads_another_sentence_where_a_cutscene_line_was_expected(tmp_path):
    from a11y.layers.cutscene import Hit

    p = _pipeline()
    p.cutscenes = CutsceneMemory(tmp_path, "g")
    k = LINES["B"]
    p._cine_hits = {k: Hit(k, (56, 426, 560, 44), 0.5, {})}
    keys = ["Nobody heard"]                       # el principio de esa frase: es ella
    assert p._cine_keys(keys, [(keys[0], (56, 426, 300, 44), None)]) == {k: 0.5} and keys == [k]
    keys = ["Then the lights"]                    # otra frase: manda el OCR y se deja de reconocer un rato
    assert p._cine_keys(keys, [(keys[0], (56, 426, 300, 44), None)]) == {} and keys == ["Then the lights"]
    from a11y.layers.cutscene import shot_id
    assert shot_id(k) in p.cutscenes._reject
