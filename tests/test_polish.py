"""Detalles de pulido: nombres en el historial, logotipos, sombras de las letras y botones con icono."""
from __future__ import annotations

import os
import tempfile

import numpy as np

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402

from a11y.layers.plate import clean_plate  # noqa: E402
from a11y.layers.translation import GameTitle, looks_like_logo  # noqa: E402
from a11y.ocr import OcrLine, group_lines  # noqa: E402


def _l(text, x, y, w, h=34, fg=(240, 240, 240)):
    return OcrLine(text, x, y, w, h, 0.95, (40, 30, 30), fg)


def test_history_name_is_not_glued_to_the_sentence():
    gold, white = (200, 170, 90), (240, 240, 240)
    pars = group_lines([_l("Edgeworth", 240, 360, 170, fg=gold), _l("No... You had every right to", 470, 360, 520),
                        _l("hate me.", 470, 400, 150)])
    texts = sorted(p.text for p in pars)
    assert texts == ["Edgeworth", "No... You had every right to hate me."]
    # el nombre encima de la frase, en otro color, tampoco se une
    pars = group_lines([_l("Edgeworth", 240, 820, 170, fg=gold), _l("According to those files, Mr.", 240, 860, 600)])
    assert len(pars) == 2
    # una frase normal de dos líneas del mismo color sí
    assert len(group_lines([_l("Well... we lost. Von Karma did a real", 100, 900, 600, fg=white),
                            _l("number on us.", 100, 938, 220, fg=white)])) == 1


def test_logos_are_not_translated():
    assert looks_like_logo("PROSECUTOR'S GAMBIT -", 45, 34)
    assert looks_like_logo("Ace Miles Edgeworth", 121, 36)
    assert not looks_like_logo("New Game", 34, 34)
    assert not looks_like_logo("CONTINUE", 34, 34)          # botón en mayúsculas, del tamaño normal
    assert not looks_like_logo("Options", 60, 34)            # título de pantalla normal: se traduce
    t = GameTitle(["Ace Attorney Investigations Collection", "Ace Attorney Investigations 2: Prosecutor's Gambit"])
    assert t.matches("NESTTGATIONS")                         # letras adornadas que el OCR lee mal
    assert t.matches("PROSECUTOR'S GAMBIT")
    assert not t.matches("Episode Select")


def test_letter_shadow_and_outline_are_erased_too():
    def scene(text):
        img = np.full((120, 700, 3), (120, 110, 100), np.uint8)
        cv2.rectangle(img, (300, 0), (420, 120), (60, 140, 200), -1)
        if text:
            cv2.putText(img, "March 14, 2:05 AM", (44, 79), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (20, 20, 20), 5, cv2.LINE_AA)
            cv2.putText(img, "March 14, 2:05 AM", (40, 75), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (80, 230, 80), 3,
                        cv2.LINE_AA)
        return img
    a, b = scene(True), scene(False)
    plate, (x, y, w, h) = clean_plate(a, (36, 40, 460, 50), (80, 230, 80), (120, 110, 100), 50)
    assert np.abs(plate.astype(float) - b[y:y + h, x:x + w]).mean() < 2.0


def test_icon_buttons_are_moved_left_when_the_translation_is_longer():
    from PySide6.QtWidgets import QApplication

    from a11y.config import OverlayConfig
    from a11y.layers.translation import StepResult, TextStyle, TranslatedItem
    from a11y.ui.overlay import InplaceOverlay

    QApplication.instance() or QApplication([])
    ov = InplaceOverlay(OverlayConfig(mode="inplace"))
    ov.resize(1920, 1080)
    ov._source_rect = (0, 0, 1920, 1080)

    def button(key, tr, x):
        st = TextStyle((50, 50, 50), (235, 235, 235), 34)
        st.icon_rect, st.icon_img = (x - 36, 1020, 30, 34), np.full((34, 30, 3), 230, np.uint8)
        st.plate = np.full((46, 160, 3), 50, np.uint8)
        st.plate_alpha = np.zeros((46, 160), np.uint8)
        st.plate_rect, st.plate_anchor = (x - 40, 1014, 160, 46), (x, 1020)
        return TranslatedItem(key, key, tr, (x, 1020, 100, 34), st)

    items = [button("History", "Historial", 1450), button("Autoplay", "Reproducción automática", 1610)]
    ov.update_result(StepResult(items=items))
    for e in ov.entries.values():
        e.first_seen -= 1
    drawn = []
    real = ov._paint_icon_rows

    def spy(p, its, dpr, others=None):
        drawn.extend(d[0].key for d in its)
        return real(p, its, dpr, others)

    ov._paint_icon_rows = spy
    img = ov.grab().toImage()
    assert sorted(drawn) == ["Autoplay", "History"]
    # la fila acaba donde acababa el original: nada se sale por la derecha
    row = img.copy(1300, 1015, 620, 45)
    right_ink = max((x for x in range(row.width()) for y in range(0, row.height(), 3)
                     if row.pixelColor(x, y).lightness() > 200), default=0)
    assert 1300 + right_ink <= 1712
