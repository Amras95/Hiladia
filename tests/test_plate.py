"""Fondo natural: las letras originales se borran y queda el fondo del juego."""
from __future__ import annotations

import numpy as np

from a11y.layers.plate import clean_plate


def _scene(with_text: bool) -> np.ndarray:
    import cv2

    # degradado con rayas verticales (como el cuadro de diálogo semitransparente sobre la sala)
    x = np.linspace(30, 70, 800, dtype=np.float32)
    img = np.repeat(np.repeat(x[None, :, None], 200, axis=0), 3, axis=2)
    img[:, ::40] += 25
    img = img.astype(np.uint8)
    if with_text:
        cv2.putText(img, "Objection! Hold it right there!", (40, 110), cv2.FONT_HERSHEY_SIMPLEX, 1.4,
                    (235, 235, 235), 3, cv2.LINE_AA)
    return img


def test_plate_erases_letters_and_keeps_background():
    clean, text = _scene(False), _scene(True)
    got = clean_plate(text, (35, 75, 640, 50), (235, 235, 235), (50, 50, 50), 50)
    assert got is not None
    plate, (x, y, w, h) = got
    truth = clean[y:y + h, x:x + w].astype(np.float32)
    before = np.abs(text[y:y + h, x:x + w].astype(np.float32) - truth).mean()
    after = np.abs(plate.astype(np.float32) - truth).mean()
    assert after < before * 0.25          # las letras casi han desaparecido
    assert (plate.astype(np.int16).max(axis=2) > 200).mean() < 0.002   # ya no queda tinta blanca
    # fuera de las letras es idéntico al juego (no se nota el borde)
    assert np.array_equal(plate[:3], text[y:y + 3, x:x + w])


def test_pipeline_attaches_plate_to_translated_items():
    from a11y.capture import Frame
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TextStyle, TranslatedItem, TranslationPipeline
    from a11y.translate import TranslationService, Translator

    class T(Translator):
        name = "t"

        def translate_many(self, t, s, g):
            return t

    p = TranslationPipeline(None, None, TranslationService(T(), None, "en", "es"), TranslationConfig())
    img = _scene(True)
    st = TextStyle((50, 50, 50), (235, 235, 235), 50)  # fondo, letras, alto de línea
    items = [TranslatedItem("k", "k", "¡Protesto!", (135, 275, 640, 50), st),
             TranslatedItem("p", "p", None, (0, 0, 10, 10), TextStyle((0, 0, 0), (9, 9, 9), 9))]
    p._attach_plates(items, Frame(img, 100, 200, (100, 200, 800, 200)))
    assert st.plate is not None and st.plate_anchor == (135, 275)
    assert st.plate_rect[0] >= 100 and st.plate_rect[1] >= 200     # en coordenadas del escritorio
    assert items[1].style.plate is None                              # sin traducción: no hace falta
