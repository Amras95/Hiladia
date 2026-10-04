"""Iconos de tecla (en filas de botones y dentro de frases) y texto que se mueve sin volver a traducirse."""
from __future__ import annotations

import os
import tempfile
import types

import numpy as np
import pytest

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.config import OverlayConfig  # noqa: E402
from a11y.layers import translation as tr_mod  # noqa: E402
from a11y.layers.translation import (StepResult, TextStyle, TranslatedItem, TranslationPipeline,  # noqa: E402
                                     _is_keycap, join_inline_icons)
from a11y.ocr import OcrLine  # noqa: E402
from a11y.ui import overlay as overlay_mod  # noqa: E402

app = QApplication.instance() or QApplication([])


def _bar(w=700, h=60, bg=40):
    return np.full((h, w, 3), bg, np.uint8)


def _keycap(img, x, y=13, size=34):
    img[y:y + size, x:x + size - 2] = 230
    img[y + 8:y + size - 8, x + 12:x + 18] = 40  # la letra de la tecla


# ------------------------------------------------------------------ iconos de tecla
def test_keycap_is_an_island_but_a_menu_chevron_is_not():
    img = _bar()
    _keycap(img, 20)
    assert _is_keycap(img, 20, 52, 13, 34)
    # botón claro de menú: lo de su izquierda (fuera del botón, oscuro) no es una tecla
    menu = np.full((60, 500, 3), 20, np.uint8)
    menu[5:55, 100:450] = 200
    menu[13:47, 104:108] = 120   # la flecha «<» pegada al borde del botón
    assert not _is_keycap(menu, 60, 100, 13, 34)
    assert not _is_keycap(menu, 100, 110, 13, 34)


def test_sentence_split_by_a_key_icon_is_joined_with_a_marker():
    img = _bar()
    _keycap(img, 230)
    a = OcrLine("(Now, to use", 10, 13, 200, 34, 0.95)
    b = OcrLine("and recall the facts.)", 280, 13, 300, 34, 0.95)
    q = OcrLine("Q", 240, 13, 14, 34, 0.6)
    out = join_inline_icons(img, [a, q, b])
    assert len(out) == 1
    assert out[0].text == "(Now, to use [Q] and recall the facts.)"
    (ix, iy, iw, ih), = out[0].icons
    assert 226 <= ix <= 232 and 28 <= iw <= 36
    # sin la letra leída por el OCR, el marcador es genérico
    out = join_inline_icons(img, [OcrLine("(Now, to use", 10, 13, 200, 34, 0.95),
                                  OcrLine("and recall the facts.)", 280, 13, 300, 34, 0.95)])
    assert out[0].text == "(Now, to use [*] and recall the facts.)"


def test_button_row_with_icons_is_not_joined_into_a_sentence():
    img = _bar()
    _keycap(img, 230)
    out = join_inline_icons(img, [OcrLine("Auto Play", 60, 13, 160, 34, 0.95),
                                  OcrLine("History", 280, 13, 120, 34, 0.95)])
    assert sorted(o.text for o in out) == ["Auto Play", "History"]


def test_key_markers_survive_deepl_and_are_spoken_without_brackets():
    from a11y.glossary.protect import TermProtector
    from a11y.voice.narrator import speakable

    prep = TermProtector({}).prepare("Use [Q] to recall the facts.", xml=True)
    assert "<keep>[Q]</keep>" in prep.text
    assert prep.restore("Usa <keep>[Q]</keep> para recordar.") == "Usa [Q] para recordar."
    assert speakable("Usa [Q] para recordar.") == "Usa Q para recordar."
    assert speakable("Pulsa [*] y sigue.") == "Pulsa y sigue."


def test_inline_icon_tokens_and_drawing():
    tokens = overlay_mod.InplaceOverlay._inline_tokens("usar [Q] y seguir", 1)
    assert tokens[:3] == [("t", "usar ", -1), ("i", 0, -1), ("t", " ", -1)]
    # el traductor perdió el marcador: el icono va al final, pero no se pierde
    assert overlay_mod.InplaceOverlay._inline_tokens("usar y seguir", 1)[-1] == ("i", 0, -1)
    # palabras resaltadas: cada tramo con su número
    tk = overlay_mod.InplaceOverlay._inline_tokens("la {información} y {Conecto},", 0)
    assert ("t", "información", 0) in tk and ("t", "Conecto", 1) in tk and ("t", ",", -1) in tk

    ov = overlay_mod.InplaceOverlay(OverlayConfig(mode="inplace"))
    ov.resize(1280, 200)
    ov._source_rect = (0, 0, 1280, 200)
    st = TextStyle((40, 40, 40), (235, 235, 235), 34)
    st.inline_rects = [(330, 80, 32, 34)]
    st.inline_imgs = [np.full((34, 32, 3), 230, np.uint8)]
    st.inline_imgs[0][10:24, 12:18] = 40
    it = TranslatedItem("k", "(Now, to use [Q] and recall the facts.)", "(Ahora, para usar [Q] y recordar los hechos.)",
                        (100, 80, 600, 34), st, role="")
    ov.update_result(StepResult(items=[it]))
    for e in ov.entries.values():
        e.first_seen -= 1
    img = ov.grab().toImage()
    row = img.copy(100, 80, 900, 36)
    # el icono (cuadrado claro con su letra oscura) está dibujado dentro de la frase
    bright = sum(1 for x in range(row.width()) for y in range(row.height())
                 if row.pixelColor(x, y).red() >= 225 and row.pixelColor(x, y).green() >= 225
                 and abs(row.pixelColor(x, y).red() - row.pixelColor(x, y).blue()) < 4)
    assert bright > 200


def test_icon_row_also_places_buttons_without_icon():
    ov = overlay_mod.InplaceOverlay(OverlayConfig(mode="inplace"))
    ov.resize(1920, 1080)
    ov._source_rect = (0, 0, 1920, 1080)

    def button(key, tr, x, icon=True):
        st = TextStyle((50, 50, 50), (235, 235, 235), 34)
        if icon:
            st.icon_rect, st.icon_img = (x - 36, 1020, 30, 34), np.full((34, 30, 3), 230, np.uint8)
        st.plate = np.full((46, 160, 3), 50, np.uint8)
        st.plate_alpha = np.zeros((46, 160), np.uint8)
        st.plate_rect, st.plate_anchor = (x - 40, 1014, 160, 46), (x, 1020)
        return TranslatedItem(key, key, tr, (x, 1020, 100, 34), st)

    # en esta lectura no se distinguió el icono de "Auto Play": aun así va en la fila y no se pisan
    items = [button("Auto Play", "Reproducción automática", 1290, icon=False), button("History", "Historial", 1450),
             button("Options", "Opciones", 1610)]
    ov.update_result(StepResult(items=items))
    for e in ov.entries.values():
        e.first_seen -= 1
    drawn = []
    real = ov._paint_icon_rows

    def spy(p, its, dpr, others=None):
        drawn.extend(d[0].key for d in its)
        return real(p, its, dpr, others)

    ov._paint_icon_rows = spy
    ov.grab()
    assert sorted(drawn) == ["Auto Play", "History", "Options"]


# --------------------------------------------------------------- texto que se mueve
def test_moved_text_keeps_its_patch_instead_of_a_new_one(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    ov = overlay_mod.InplaceOverlay(OverlayConfig(mode="inplace"))
    ov.resize(1920, 1080)
    ov.update_result(StepResult(items=[TranslatedItem("Gameplay", "Gameplay", "Jugabilidad", (100, 200, 150, 34),
                                                      role="")]))
    first = ov.entries["Gameplay"].first_seen
    clock[0] += 0.3
    # el menú entra deslizándose: el OCR lo lee 80 px más a la derecha y con una letra mal
    ov.update_result(StepResult(items=[TranslatedItem("Gamep1ay", "Gamep1ay", "Jugabilidad", (180, 200, 150, 34),
                                                      role="")], changed=True))
    assert list(ov.entries) == ["Gamep1ay"]
    e = ov.entries["Gamep1ay"]
    assert e.first_seen == first                 # no aparece de nuevo (sin fundido ni "escribirse")
    assert e.shown[0] == pytest.approx(100.0)    # se desliza desde donde estaba, no salta
    assert not ov._fading
    for _ in range(10):
        clock[0] += 0.016
        ov._step_motion(e, clock[0], 0.016)
    assert e.shown[0] == pytest.approx(180.0, abs=2)


def test_pipeline_reuses_the_translation_of_text_that_moved():
    from a11y.config import TranslationConfig
    fake = types.SimpleNamespace(_recent={}, _translations={"Gameplay": "Jugabilidad"}, cfg=TranslationConfig())
    fake._moved_from = types.MethodType(TranslationPipeline._moved_from, fake)
    now = tr_mod.time.monotonic()
    fake._recent["Gameplay"] = ((100, 200, 150, 34), 1, now)
    st = TextStyle((200, 200, 200), (30, 30, 30), 34)
    keys = TranslationPipeline._reuse_moved(fake, ["Gamep1ay", "Audio"], [("Gamep1ay", (170, 200, 152, 34), st),
                                                                        ("Audio", (100, 270, 90, 34), st)])
    assert keys == ["Gamep1ay".replace("Gamep1ay", "Gameplay"), "Audio"]
    # en el mismo sitio, una lectura casi igual (el OCR cambió una letra) es la misma frase
    keys = TranslationPipeline._reuse_moved(fake, ["Gamep1ay"], [("Gamep1ay", (100, 200, 150, 34), st)])
    assert keys == ["Gameplay"]
    # ... pero un texto que se está escribiendo (empieza igual y crece) es texto nuevo
    fake._recent["Well, we lost the"] = ((100, 300, 300, 34), 1, now)
    fake._translations["Well, we lost the"] = "Bueno, perdimos el"
    keys = TranslationPipeline._reuse_moved(fake, ["Well, we lost the case"], [("Well, we lost the case",
                                                                               (100, 300, 310, 34), st)])
    assert keys == ["Well, we lost the case"]
    # si el original sigue en pantalla, el parecido es otro botón
    keys = TranslationPipeline._reuse_moved(fake, ["Gameplay", "Gamep1ay"],
                                            [("Gameplay", (100, 200, 150, 34), st), ("Gamep1ay", (170, 300, 150, 34), st)])
    assert keys == ["Gameplay", "Gamep1ay"]


def test_tracker_uses_the_photo_from_the_ocr_frame():
    from tests.test_tracking import scene

    from a11y.layers.tracker import TRACK_SCALE, TextTracker

    import cv2

    origin = (0, 0)
    x, y = 200, 300
    ocr_frame = scene(x, y, 0)
    rect = (x - 8, y - 6, 340, 48)
    small = cv2.resize(ocr_frame, None, fx=TRACK_SCALE, fy=TRACK_SCALE, interpolation=cv2.INTER_AREA)
    s = TRACK_SCALE
    tpl = small[int(rect[1] * s):int(rect[1] * s) + int(rect[3] * s), int(rect[0] * s):int(rect[0] * s) + int(rect[2] * s)]
    tr = TextTracker()
    tr.set_targets([("k", rect, tpl.copy())])
    # cuando el rastreador mira, el texto ya se ha desplazado (menú que entra): lo encuentra igualmente
    moved = tr.update(scene(x + 60, y, 1), origin)
    assert "k" in moved and abs(moved["k"][0] - (x + 60 - 8)) <= 3
    # sigue a buen ritmo, adelantándose con la velocidad
    for step in range(2, 6):
        moved = tr.update(scene(x + 60 * step, y, step), origin)
        assert "k" in moved and abs(moved["k"][0] - (x + 60 * step - 8)) <= 3, step
    # foto nueva del OCR (atrasada): busca también donde la vio el OCR, sin perder el sitio actual
    tr.set_targets([("k", rect, tpl.copy())])
    assert tr.update(scene(x + 300, y, 9), origin) == {}
    assert abs(tr.targets["k"].rect[0] - (x + 300 - 8)) <= 3


def test_keycap_next_to_game_art_is_found_but_menu_chevrons_are_not():
    from a11y.layers.translation import _locate_keycap, _strip_chevrons

    img = _bar(900, 80, 30)
    img[10:70, 100:160] = (80, 60, 170)          # dibujo del juego justo a la izquierda de la tecla
    img[18:58, 160:200] = 240                     # la tecla
    img[22:34, 164:170] = 20
    img[24:52, 212:330:6] = 235                   # el texto: trazos finos sobre el fondo
    got = _locate_keycap(img, 212, 22, 118, 34)
    assert got is not None and abs(got[0] - 160) <= 2 and abs(got[1] - 200) <= 2
    # botón de menú claro con su flecha «<» y lo oscuro de fuera: nada que recolocar
    menu = np.full((80, 600, 3), 25, np.uint8)
    menu[10:70, 128:565] = 205
    for i in range(23):
        menu[12 + i, 150 - int(i * 0.7)] = 70
        menu[57 - i, 150 - int(i * 0.7)] = 70
    menu[25:55, 162:300] = 205
    menu[28:52, 162:300:5] = 40
    assert _locate_keycap(menu, 162, 22, 140, 34) is None
    # la flecha que el OCR lee como «<» (o como un espacio) no es texto ni se tapa
    line = _strip_chevrons(OcrLine("< Gameplay", 133, 22, 185, 34, 0.9), menu)
    assert line.text == "Gameplay" and 155 <= line.x <= 163
    assert _strip_chevrons(OcrLine("History", 10, 0, 100, 30, 0.9)).text == "History"


def test_text_cut_by_the_screen_edge_while_sliding_is_not_translated_yet():
    from a11y.capture import Frame
    from a11y.config import TranslationConfig
    from a11y.ocr.base import OcrEngine
    from a11y.translate import TranslationService, Translator

    class Seq(OcrEngine):
        reads = [[("Hello there friend", 50)], [("meplay", 0)], [("Gameplay", 40)]]
        i = -1

        def recognize(self, img):
            self.i += 1
            return [OcrLine(t, x, 20, 120, 30, 0.99) for t, x in self.reads[min(self.i, 2)]]

    class Moving:
        i = 0

        def grab(self):
            self.i += 1
            return Frame(np.random.default_rng(self.i).integers(0, 255, (80, 400, 3), dtype=np.uint8), 0, 0,
                         (0, 0, 400, 80))

        def close(self):
            pass

    sent = []

    class Rec(Translator):
        name = "rec"

        def translate_many(self, texts, src, tgt):
            sent.extend(texts)
            return ["ES " + t for t in texts]

    p = TranslationPipeline(Moving(), Seq(), TranslationService(Rec(), None, "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1, live_typing=False))
    for _ in range(3):
        p.step()
    assert "meplay" not in sent and "Gameplay" in sent
