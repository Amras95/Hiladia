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
