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


def test_game_title_is_not_translated():
    from a11y.capture import Frame
    from a11y.config import TranslationConfig
    from a11y.layers.translation import GameTitle, TranslationPipeline
    from a11y.ocr import OcrEngine, OcrLine
    from a11y.translate import TranslationService, Translator

    title = GameTitle(["Ace Attorney Investigations Collection"])
    assert title.matches("Ace") and title.matches("INVESTIGATIONS") and title.matches("Ace Attorney")
    assert not title.matches("Continue") and not title.matches("Title Selection")
    assert not title.matches("Collection of evidence")
    assert "Ace Attorney Investigations" in title.phrases

    class Logo(OcrEngine):
        def recognize(self, img):
            return [OcrLine("Ace", 1240, 190, 120, 80, 0.9), OcrLine("INVESTIGATIONS", 1380, 340, 300, 40, 0.9),
                    OcrLine("Continue", 1520, 540, 130, 34, 0.9)]

    class T(Translator):
        name = "t"

        def __init__(self):
            self.sent = []

        def translate_many(self, t, s, g):
            self.sent += t
            return [f"ES:{x}" for x in t]

    class G:
        def grab(self):
            img = np.full((1080, 1920, 3), 40, np.uint8)
            img[190:270, 1240:1360] = 230; img[340:380, 1380:1680] = 230; img[540:574, 1520:1650] = 230
            img[200:260, 1250:1350] = 40; img[350:370, 1390:1670] = 40; img[548:566, 1530:1640] = 40
            return Frame(img, 0, 0, (0, 0, 1920, 1080))

        def close(self):
            pass

    tr = T()
    p = TranslationPipeline(G(), Logo(), TranslationService(tr, None, "en", "es"),
                            TranslationConfig(stability_passes=1, ignore_dimmed=False))
    p.game_title = title
    res = p.step()
    by_key = {it.key: it.translation for it in res.items}
    assert by_key["Ace"] == "Ace" and by_key["INVESTIGATIONS"] == "INVESTIGATIONS"  # se dejan tal cual
    assert by_key["Continue"] == "ES:Continue"
    assert tr.sent == ["Continue"]


def test_plate_is_recopied_when_the_button_changes():
    """Un botón que se resalta al seleccionarlo: el fondo copiado antes ya no vale."""
    from a11y.capture import Frame
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TextStyle, TranslatedItem, TranslationPipeline
    from a11y.translate import TranslationService, Translator

    class T(Translator):
        name = "t"

        def translate_many(self, t, s, g):
            return t

    p = TranslationPipeline(None, None, TranslationService(T(), None, "en", "es"), TranslationConfig())
    st = TextStyle((50, 50, 50), (235, 235, 235), 50)
    item = lambda: TranslatedItem("k", "k", "¡Protesto!", (135, 275, 640, 50), TextStyle(st.bg, st.fg, 50))  # noqa: E731
    img = _scene(True)
    a = item()
    p._attach_plates([a], Frame(img, 100, 200, (100, 200, 800, 200)))
    b = item()
    p._attach_plates([b], Frame(img, 100, 200, (100, 200, 800, 200)))
    assert b.style.plate is a.style.plate                    # mismo fondo: se reutiliza
    lit = img.copy()
    lit[:, :, 2] = np.clip(lit[:, :, 2].astype(int) + 90, 0, 255)   # el botón se pone rojo (seleccionado)
    c = item()
    p._attach_plates([c], Frame(lit, 100, 200, (100, 200, 800, 200)))
    assert c.style.plate is not a.style.plate and c.style.plate[..., 2].mean() > a.style.plate[..., 2].mean() + 50


def test_settled_screen_translates_on_the_first_reading():
    from a11y.capture import Frame
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.ocr import OcrEngine, OcrLine
    from a11y.translate import TranslationService, Translator

    class T(Translator):
        name = "t"

        def translate_many(self, t, s, g):
            return [f"ES:{x}" for x in t]

    class O(OcrEngine):
        def __init__(self):
            self.n = 0

        def recognize(self, img):
            self.n += 1
            return [OcrLine("Load game", 100, 100, 200, 40, 0.95)] if self.n > 1 else []

    frames = [_scene(False), _scene(True), _scene(True)]

    class G:
        def grab(self):
            img = frames.pop(0) if len(frames) > 1 else frames[0]
            return Frame(img, 0, 0, (0, 0, 800, 200))

        def close(self):
            pass

    p = TranslationPipeline(G(), O(), TranslationService(T(), None, "en", "es"),
                            TranslationConfig(stability_passes=2, ignore_dimmed=False, refresh_ms=1))
    p.step()                      # pantalla sin texto
    r = p.step()                  # aparece el menú (aún cambiando): espera
    assert r.items[0].translation is None
    import time
    time.sleep(0.01)
    r = p.step()                  # la pantalla ya está quieta: se traduce en esta misma lectura
    assert r.items[0].translation == "ES:Load game"


def test_pulsing_button_background_follows_the_animation():
    """El botón «Continuar» se ilumina y se apaga: el fondo bajo la traducción tiene que hacer lo mismo."""
    import cv2

    from a11y.layers.plate import animate_plate, clean_plate

    def button(level: float, text: bool):
        img = np.zeros((120, 500, 3), np.uint8)
        x = np.linspace(0, 1, 460, dtype=np.float32)
        base = np.stack([60 + 40 * x, 40 + 20 * x, 150 + 60 * x], axis=1)        # degradado rojo (BGR)
        img[20:100, 20:480] = np.clip(base * level, 0, 255).astype(np.uint8)[None]
        img[20:100, 20:480:24] = np.clip(img[20:100, 20:480:24].astype(int) + 25, 0, 255)  # cuadros del botón
        if text:
            cv2.putText(img, "Continue", (150, 75), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (240, 240, 240), 3, cv2.LINE_AA)
        return img

    rect = (145, 40, 200, 45)
    plate, (x, y, w, h), alpha = clean_plate(button(1.0, True), rect, (240, 240, 240), (90, 50, 180), 45,
                                             with_alpha=True)
    for level in (1.0, 1.25, 1.5):                           # el brillo va subiendo
        now = button(level, True)[y:y + h, x:x + w]
        truth = button(level, False)[y:y + h, x:x + w].astype(np.float32)
        live = animate_plate(plate, alpha, now)
        if level == 1.0:
            assert live is None                              # sin cambios: vale el fondo guardado
            continue
        static_err = np.abs(plate.astype(np.float32) - truth).mean()
        live_err = np.abs(live.astype(np.float32) - truth).mean()
        assert live_err < static_err * 0.35                  # sigue la animación
        letters = alpha > 128
        assert np.abs(live.astype(np.float32) - truth)[letters].mean() < 15   # sin dejar ver el texto original


def test_overlay_draws_the_animated_background():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from a11y.config import OverlayConfig
    from a11y.layers.translation import StepResult, TextStyle, TranslatedItem
    from a11y.ui.overlay import InplaceOverlay

    QApplication.instance() or QApplication([])
    ov = InplaceOverlay(OverlayConfig(mode="inplace"))
    st = TextStyle((90, 50, 180), (240, 240, 240), 45)
    st.plate = np.zeros((60, 200, 3), np.uint8)
    st.plate_rect, st.plate_anchor, st.plate_alpha = (100, 100, 200, 60), (110, 110), np.zeros((60, 200), np.uint8)
    item = TranslatedItem("Continue", "Continue", "Continuar", (110, 110, 180, 40), st)
    ov.update_result(StepResult(items=[item]))
    static_img = ov._plate_for(item)[0]
    ov.apply_plates({"Continue": np.full((60, 200, 3), 200, np.uint8)})
    live_img = ov._plate_for(item)[0]
    assert live_img is not static_img and live_img.pixelColor(5, 5).red() == 200
    ov.apply_plates({"Continue": None})                       # deja de animarse: vuelve el guardado
    assert ov._plate_for(item)[0].pixelColor(5, 5).red() == 0
