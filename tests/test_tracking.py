"""Seguimiento del texto que se mueve y elección automática del método de captura."""
from __future__ import annotations

import os
import tempfile

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.layers.tracker import TextTracker  # noqa: E402
from a11y.layers.translation import StepResult, TranslatedItem  # noqa: E402

app = QApplication.instance() or QApplication([])


def scene(x, y, seed=0):
    rng = np.random.default_rng(seed)
    bg = (rng.random((540, 960)) * 40 + 30).astype(np.uint8)  # fondo con algo de ruido que cambia
    img = Image.fromarray(bg)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 26)
    except OSError:
        font = ImageFont.load_default(size=26)
    d.rectangle((x - 8, y - 6, x + 330, y + 40), fill=15)
    d.text((x, y), "Objection! Hold it!", font=font, fill=235)
    return np.array(img)


def test_tracker_follows_moving_text():
    tr = TextTracker()
    origin = (100, 50)
    x, y = 200, 300
    tr.set_targets([("k", (origin[0] + x - 8, origin[1] + y - 6, 340, 48))])
    assert tr.update(scene(x, y, 0), origin) == {}          # primera vez: toma la "foto"
    for step in range(1, 8):                                 # se desplaza 14 px a la derecha y 6 arriba por paso
        x, y = x + 14, y - 6
        moved = tr.update(scene(x, y, step), origin)
        assert "k" in moved, step
        mx, my, _, _ = moved["k"]
        assert abs(mx - (origin[0] + x - 8)) <= 3 and abs(my - (origin[1] + y - 6)) <= 3


def test_tracker_ignores_static_and_lost_text():
    tr = TextTracker()
    tr.set_targets([("k", (192, 294, 340, 48))])
    tr.update(scene(200, 300), (0, 0))
    assert tr.update(scene(200, 300, 1), (0, 0)) == {}      # quieto: no hay movimiento
    blank = np.full((540, 960), 30, dtype=np.uint8)
    for _ in range(5):
        assert tr.update(blank, (0, 0)) == {}               # desaparece: no se inventa posiciones
    assert tr.targets["k"].lost >= 4
    tr.set_targets([("k", (400, 100, 340, 48))])            # el OCR lo vuelve a ver en otro sitio
    assert tr.targets["k"].rect == (400, 100, 340, 48) and tr.targets["k"].template is None


def test_overlay_moves_patch_and_ignores_stale_ocr():
    from a11y.config import OverlayConfig
    from a11y.ui.overlay import InplaceOverlay

    ov = InplaceOverlay(OverlayConfig())
    ov.resize(1920, 1080)
    item = TranslatedItem("k", "k", "¡Protesto!", (100, 100, 300, 40))
    ov.update_result(StepResult(items=[item]))
    ov.apply_moves({"k": (180, 90, 300, 40)})
    assert ov.entries["k"].item.rect == (180, 90, 300, 40)
    ov.update_result(StepResult(items=[item]))              # lectura antigua del OCR (posición vieja)
    assert ov.entries["k"].item.rect == (180, 90, 300, 40)  # no vuelve atrás


def test_auto_capture_uses_window_content(monkeypatch):
    import a11y.ui.main_window as mw
    from a11y.capture import CaptureSource
    from a11y.config import AppConfig

    monkeypatch.setattr(mw, "wgc_available", lambda: True)
    win = mw.MainWindow(AppConfig())
    win.source = CaptureSource("window", "Juego", hwnd=1, process="game.exe")
    assert win._plan_stream_visibility("auto") == "wgc"
    win.source = CaptureSource("monitor", "Pantalla 1", monitor_index=1)
    assert win._plan_stream_visibility("auto") == "screen"
    win.quit()
