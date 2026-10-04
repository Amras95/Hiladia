"""Desaparición inmediata, movimiento suave, transiciones y fuente parecida a la del juego."""
from __future__ import annotations

import os
import tempfile

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.config import OverlayConfig  # noqa: E402
from a11y.layers.tracker import TextTracker  # noqa: E402
from a11y.layers.translation import StepResult, TranslatedItem  # noqa: E402
from a11y.ui import overlay as overlay_mod  # noqa: E402

app = QApplication.instance() or QApplication([])


def _overlay(monkeypatch, clock):
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    ov = overlay_mod.InplaceOverlay(OverlayConfig())
    ov.resize(1920, 1080)
    return ov


def _item(key, tr, rect=(100, 900, 600, 40), live=False, role="dialogue"):
    return TranslatedItem(key, key, tr, rect, live=live, role=role)


def test_tracker_reports_text_that_vanished():
    from PIL import Image, ImageDraw

    img = Image.new("L", (800, 200), 30)
    ImageDraw.Draw(img).text((100, 80), "Objection! Hold it right there!", fill=240)
    with_text = np.array(img)
    empty = np.full_like(with_text, 30)
    tr = TextTracker()
    tr.set_targets([("k", (90, 70, 320, 40))])
    tr.update(with_text, (0, 0))          # foto del texto
    tr.update(with_text, (0, 0))
    assert tr.present == ["k"] and not tr.gone
    for _ in range(3):
        tr.update(empty, (0, 0))          # el diálogo se cerró
    assert tr.gone == [] or tr.gone == ["k"]
    gone_total = tr.gone
    tr.update(empty, (0, 0))
    assert gone_total == ["k"] and tr.gone == []   # se avisa una sola vez


def test_gone_removes_translation_at_once_and_ignores_stale_ocr(monkeypatch):
    clock = [100.0]
    ov = _overlay(monkeypatch, clock)
    ov.update_result(StepResult(items=[_item("Hello there", "Hola")]))
    assert "Hello there" in ov.entries
    clock[0] += 0.1
    ov.apply_gone(["Hello there"])
    assert not ov.entries                                     # al momento (con un fundido de 0,1 s)
    ov.update_result(StepResult(items=[_item("Hello there", "Hola")], changed=False))
    assert not ov.entries                                     # una lectura antigua no la vuelve a poner


def test_ocr_miss_removes_tracked_text_quickly(monkeypatch):
    clock = [100.0]
    ov = _overlay(monkeypatch, clock)
    ov.update_result(StepResult(items=[_item("Hello there", "Hola")]))
    ov.apply_seen(["Hello there"])
    clock[0] += 0.6                                           # el rastreador ya no lo ve
    ov.update_result(StepResult(items=[], changed=True))      # y la lectura nueva tampoco
    assert not ov.entries


def test_motion_is_smooth(monkeypatch):
    clock = [100.0]
    ov = _overlay(monkeypatch, clock)
    ov.update_result(StepResult(items=[_item("Hello there", "Hola", (100, 500, 300, 40))]))
    clock[0] += 0.04
    ov.apply_moves({"Hello there": (140, 500, 300, 40)})
    ov._last_tick = clock[0]   # el temporizador va a 60 fps
    xs = []
    for _ in range(6):
        clock[0] += 0.016
        ov._tick()
        xs.append(ov.entries["Hello there"].shown[0])
    assert xs[0] < 140 and all(b >= a for a, b in zip(xs, xs[1:]))   # se desliza, no salta
    assert xs[-1] > 135


def test_translation_types_in_and_fades(monkeypatch):
    clock = [100.0]
    ov = _overlay(monkeypatch, clock)
    monkeypatch.setattr(overlay_mod, "INSTANT", [False])   # (con "de golpe" no se escribe poco a poco)
    long_tr = "Combinado con su confesión, el pobre hombre estaba más que acabado."
    ov.update_result(StepResult(items=[_item("Combined with his confession", long_tr)]))
    e = ov.entries["Combined with his confession"]
    assert e.visible_chars(clock[0]) == 0
    clock[0] += 0.2
    assert 0 < e.visible_chars(clock[0]) < len(long_tr)
    clock[0] += 1.0
    assert e.visible_chars(clock[0]) == len(long_tr)


def test_smooth_off_shows_everything_at_once(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    ov = overlay_mod.InplaceOverlay(OverlayConfig(smooth=False))
    ov.update_result(StepResult(items=[_item("Hello there", "Hola")]))
    assert ov.entries["Hello there"].visible_chars(clock[0]) == 4
    overlay_mod.SMOOTH[0] = True


def test_font_matching_finds_the_game_font():
    import cv2
    from PIL import Image, ImageDraw, ImageFont

    from a11y.ui.fontmatch import best_match, candidate_families, ink_sample

    path = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
    if not os.path.exists(path):
        pytest.skip("sin DejaVu Serif")
    fams = candidate_families()
    if "DejaVu Serif" not in fams:
        pytest.skip("Qt no ve DejaVu Serif")
    text = "Combined with his confession, the poor guy's goose"
    img = Image.new("RGB", (1500, 80), (40, 40, 40))
    ImageDraw.Draw(img).text((10, 10), text, font=ImageFont.truetype(path, 44), fill=(235, 235, 235))
    bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    sample, ink_h = ink_sample(bgr, (0, 0, 1500, 80), (235, 235, 235), (40, 40, 40))
    cands = [(f, b) for f in fams if f.startswith(("DejaVu", "Liberation", "Free")) for b in (False, True)]
    m = best_match(sample, ink_h, 60, text, cands)
    assert m is not None and m.family == "DejaVu Serif" and not m.bold
    assert 0.6 < m.px_per_line < 0.9 and 85 <= m.spacing <= 120


def test_font_matcher_runs_in_background_and_reuses_similar_styles():
    import time

    import cv2
    from PIL import Image, ImageDraw, ImageFont

    from a11y.ui.fontmatch import FontMatcher, ink_sample

    path = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
    if not os.path.exists(path):
        pytest.skip("sin DejaVu Serif")
    text = "Combined with his confession, the poor guy's goose"
    img = Image.new("RGB", (1500, 80), (40, 40, 40))
    ImageDraw.Draw(img).text((10, 10), text, font=ImageFont.truetype(path, 44), fill=(235, 235, 235))
    sample, ink_h = ink_sample(cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR), (0, 0, 1500, 80),
                               (235, 235, 235), (40, 40, 40))
    m = FontMatcher("test", None)
    got = []
    m.matched.connect(lambda sig, res: got.append(res))
    t0 = time.perf_counter()
    m.offer("h10-fgfff-bgd", sample, ink_h, 60, text)
    while not got and time.perf_counter() - t0 < 15:
        app.processEvents()
        time.sleep(0.005)
    m.close()
    assert got and got[0] is not None and "Serif" in got[0].family
    assert time.perf_counter() - t0 < 5
    assert m.get("h11-fgfff-bgd") is got[0]      # estilo parecido (mismo color): al instante
    assert m.get("h11-fg000-bgl") is got[0]       # otro color: mientras se busca, la letra del juego


def test_menu_labels_appear_at_once(monkeypatch):
    clock = [100.0]
    ov = _overlay(monkeypatch, clock)
    ov.update_result(StepResult(items=[_item("Options", "Opciones", (100, 100, 120, 30), role="")]))
    assert ov.entries["Options"].visible_chars(clock[0]) == len("Opciones")


def test_newer_ocr_reading_brings_back_text_the_tracker_lost(monkeypatch):
    """Menú animado: el botón se ilumina, el rastreador ya no reconoce su foto y lo da por perdido, pero el OCR
    lo vuelve a leer en una imagen capturada DESPUÉS: la traducción vuelve (no se queda en inglés)."""
    clock = [100.0]
    ov = _overlay(monkeypatch, clock)
    ov.update_result(StepResult(items=[_item("LOAD GAME", "CARGAR PARTIDA", role="")], grab_t=99.9))
    clock[0] += 0.1
    ov.apply_gone(["LOAD GAME"])
    assert not ov.entries
    ov.update_result(StepResult(items=[_item("LOAD GAME", "CARGAR PARTIDA", role="")], grab_t=99.95))
    assert not ov.entries                     # imagen de antes del aviso: no vale
    clock[0] += 0.2
    ov.update_result(StepResult(items=[_item("LOAD GAME", "CARGAR PARTIDA", role="")], grab_t=clock[0] - 0.05))
    assert "LOAD GAME" in ov.entries          # imagen nueva: sigue ahí


def test_tracker_neither_moves_nor_drops_text_on_a_noisy_background():
    from PIL import Image, ImageDraw

    rng = np.random.default_rng(1)
    img = Image.new("L", (800, 200), 200)
    ImageDraw.Draw(img).text((100, 80), "A Strange Tale", fill=20)
    base = np.array(img)
    tr = TextTracker()
    tr.set_targets([("k", (90, 70, 200, 40))])
    tr.update(base, (0, 0))
    lost = []
    for _ in range(12):     # fondo lleno de líneas que cambian en cada fotograma
        noisy = base.astype(np.int16) + rng.integers(-90, 90, base.shape)
        moved = tr.update(np.clip(noisy, 0, 255).astype(np.uint8), (0, 0))
        lost += tr.gone
        assert "k" not in moved or abs(moved["k"][0] - 90) <= 4
    assert not lost


def test_tracker_stops_dropping_text_the_ocr_keeps_seeing():
    from PIL import Image, ImageDraw

    img = Image.new("L", (800, 200), 30)
    ImageDraw.Draw(img).text((100, 80), "LOAD GAME", fill=240)
    lit, dark = np.array(img), np.full((200, 800), 30, np.uint8)
    tr = TextTracker()
    tr.set_targets([("k", (90, 70, 200, 40))])
    tr.update(lit, (0, 0))
    for _ in range(3):
        tr.update(dark, (0, 0))
    assert tr.gone == ["k"]
    tr.set_targets([("k", (90, 70, 200, 40))])   # pero el OCR lo vuelve a leer enseguida
    tr.update(lit, (0, 0))
    for _ in range(4):
        tr.update(dark, (0, 0))
        assert tr.gone == []                      # a partir de ahora lo decide el OCR


def test_text_colour_is_readable_on_the_natural_background():
    from PySide6.QtGui import QColor

    from a11y.layers.translation import TextStyle

    st = TextStyle((200, 200, 220), (20, 20, 20), 30)      # fondo medido claro, letras negras
    st.plate = np.full((30, 200, 3), (90, 40, 20), np.uint8)  # pero el fondo de verdad es azul oscuro (BGR)
    assert overlay_mod._readable_on_plate(QColor(20, 20, 20), st).lightnessF() > 0.9


def test_rotated_title_size():
    import math

    from a11y.layers.translation import rotated_size

    a = math.radians(30)
    w, h = 300 * math.cos(a) + 30 * math.sin(a), 300 * math.sin(a) + 30 * math.cos(a)
    length, thick = rotated_size(w, h, -30)
    assert abs(length - 300) < 1 and abs(thick - 30) < 1


def test_next_line_starting_to_type_removes_the_old_translation_at_once(monkeypatch):
    clock = [100.0]
    ov = _overlay(monkeypatch, clock)
    ov.update_result(StepResult(items=[_item("You see that button on the table, right?", "¿Ves ese botón?")]))
    clock[0] += 0.5
    ov.update_result(StepResult(items=[_item("Push it and you", None)]))   # la frase siguiente, escribiéndose
    assert not ov.entries
    # ... pero una lectura algo distinta de la misma frase no la quita
    ov.update_result(StepResult(items=[_item("Where am I right now?", "¿Dónde estoy?")]))
    clock[0] += 0.5
    ov.update_result(StepResult(items=[_item("Where am l right now?", None)]))
    assert "Where am I right now?" in ov.entries


def test_same_sentence_keeps_its_size_colour_and_place_between_readings(monkeypatch):
    from a11y.layers.translation import TextStyle

    clock = [100.0]
    ov = _overlay(monkeypatch, clock)
    a = TranslatedItem("Hello there", "Hello there", "Hola", (100, 900, 600, 40),
                       TextStyle((40, 40, 40), (230, 230, 230), 36, sig="h6"))
    ov.update_result(StepResult(items=[a]))
    clock[0] += 0.5
    b = TranslatedItem("Hello there", "Hello there", "Hola", (102, 899, 603, 41),
                       TextStyle((40, 40, 40), (200, 60, 60), 31, sig="h5"))
    ov.update_result(StepResult(items=[b]))
    e = ov.entries["Hello there"]
    assert e.item.rect == (100, 900, 600, 40) and e.item.style.line_h == 36 and e.item.style.fg == (230, 230, 230)


def test_pink_text_on_grey_keeps_its_colour():
    from PySide6.QtGui import QColor

    from a11y.layers.translation import TextStyle

    assert overlay_mod._legible(QColor(85, 66, 82), QColor(220, 40, 140))
    assert not overlay_mod._legible(QColor(85, 66, 82), QColor(110, 100, 110))
    assert not TextStyle((85, 66, 82), (220, 40, 140), 30).dimmed()   # el rosa no es texto atenuado
    assert TextStyle((85, 66, 82), (115, 105, 112), 30).dimmed()
