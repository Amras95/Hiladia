"""Traducciones visibles en streams: captura de la ventana del juego con WGC (simulado)."""
from __future__ import annotations

import json
import sys
import types

import numpy as np

import a11y.capture.grabber as grabber_mod
import a11y.capture.wgc as wgc
from a11y.capture import CaptureSource, Grabber


class FakeFrame:
    def __init__(self, img):
        self.frame_buffer = img


class FakeControl:
    stopped = False

    def stop(self):
        FakeControl.stopped = True


def install_fake_windows_capture(monkeypatch, frame_bgra):
    calls = {}

    class WindowsCapture:
        def __init__(self, **kw):
            calls.update(kw)
            self.handlers = {}

        def event(self, fn):
            self.handlers[fn.__name__] = fn
            return fn

        def start_free_threaded(self):
            self.handlers["on_frame_arrived"](FakeFrame(frame_bgra), None)
            return FakeControl()

    mod = types.ModuleType("windows_capture")
    mod.WindowsCapture = WindowsCapture
    monkeypatch.setitem(sys.modules, "windows_capture", mod)
    return calls


def test_wgc_crops_client_area_and_region(monkeypatch):
    # Ventana con barra de título de 30 px y bordes de 8 px: el fotograma de WGC la incluye
    frame = np.zeros((30 + 600 + 8, 8 + 800 + 8, 4), dtype=np.uint8)
    frame[30:630, 8:808, :3] = 200          # área cliente gris
    frame[30 + 500:30 + 600, 8:808, :3] = 50  # "cuadro de diálogo" abajo
    calls = install_fake_windows_capture(monkeypatch, frame)
    monkeypatch.setattr(grabber_mod, "IS_WINDOWS", True)
    monkeypatch.setattr(wgc.win32, "client_rect_on_screen", lambda h: (108, 230, 800, 600))
    monkeypatch.setattr(wgc.win32, "extended_frame_bounds", lambda h: (100, 200, 816, 638))
    monkeypatch.setattr(grabber_mod, "source_rect", lambda s: (108, 230, 800, 600))
    g = Grabber(CaptureSource("window", "Juego", hwnd=1234), "wgc", [0.0, 5 / 6, 1.0, 1 / 6])
    f = g.grab()
    assert g.using == "wgc"
    assert calls["window_hwnd"] == 1234 and calls["draw_border"] is False and calls["cursor_capture"] is False
    assert f.image.shape[:2] == (100, 800) and (f.left, f.top) == (108, 230 + 500)
    assert int(f.image.mean()) == 50          # solo el cuadro de diálogo, sin barra de título
    g.close()
    assert FakeControl.stopped


def test_wgc_failure_falls_back_to_screen(monkeypatch):
    class Broken(types.ModuleType):
        def __getattr__(self, name):
            class WindowsCapture:
                def __init__(self, **kw):
                    raise OSError("WGC no soportado")
            return WindowsCapture

    monkeypatch.setitem(sys.modules, "windows_capture", Broken("windows_capture"))
    monkeypatch.setattr(grabber_mod, "IS_WINDOWS", True)
    monkeypatch.setattr(grabber_mod, "source_rect", lambda s: (0, 0, 64, 48))

    class FakeMss:
        monitors = []

        def grab(self, box):
            return np.full((box["height"], box["width"], 4), 77, dtype=np.uint8)

        def close(self):
            pass

    monkeypatch.setattr(grabber_mod, "new_mss", lambda: FakeMss())
    g = Grabber(CaptureSource("window", "Juego", hwnd=1), "wgc")
    f = g.grab()
    assert g.using == "screen" and f.image.shape[:2] == (48, 64)


def test_old_panel_capture_option_migrates(tmp_path, monkeypatch):
    monkeypatch.setenv("A11Y_DATA_DIR", str(tmp_path))
    from a11y.config import AppConfig

    (tmp_path / "config.json").write_text(json.dumps({"config_version": 2, "overlay": {"hide_from_capture": False}}),
                                          encoding="utf-8")
    assert AppConfig.load().overlay.show_in_streams is True
