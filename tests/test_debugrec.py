"""Grabación de depuración: imagen a imagen, con lo leído, lo descartado y lo que se pone encima."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from a11y.config import TranslationConfig
from a11y.layers import debugrec
from a11y.layers.debugrec import DebugRecorder
from a11y.layers.translation import TranslationPipeline
from a11y.translate import TranslationCache, TranslationService

from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator, line, noise


def test_pipeline_records_what_it_read_dropped_and_drew(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(debugrec, "MIN_GAP", 0.0)
    monkeypatch.setattr(debugrec, "STILL_EVERY", 0.0)
    ocr = FakeOcr([[line("Open the door", 10, 10), line("x", 10, 60)]] * 2)
    p = TranslationPipeline(FakeGrabber([noise(1), noise(2)]), ocr,
                            TranslationService(FakeTranslator(), TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1))
    rec = DebugRecorder(tmp_path / "dbg")
    p.debug = rec
    r1 = p.step()
    assert r1.debug_seq == 1
    # lo que pinta el overlay se pone encima de la imagen "vista"
    ov = np.zeros((20, 40, 4), np.uint8)
    ov[:, :, 0] = 255
    ov[:, :, 3] = 255
    rec.add_overlay(r1.debug_seq, ov, (100, 200, 40, 20))
    p.step()
    folder = rec.close()
    files = {f.name for f in folder.iterdir()}
    assert {"0001_juego.jpg", "0001_visto.jpg", "registro.txt", "resumen_01.jpg"} <= files
    log = (folder / "registro.txt").read_text(encoding="utf-8")
    assert "Open the door" in log and "[es] Open the door" in log
    assert "[corto]" in log   # la "x" suelta: descartada, con el motivo
    import cv2

    seen = cv2.imread(str(folder / "0001_visto.jpg"))
    assert seen[10, 20, 2] > 200 and seen[10, 20, 0] < 60   # el rojo del overlay, en su sitio (origen 100,200)
    # parada: ya no graba más
    assert p.step() is not None and rec.count == 2


def test_recorder_stops_at_its_limit(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(debugrec, "MIN_GAP", 0.0)
    rec = DebugRecorder(tmp_path / "d", max_frames=2)
    img = np.zeros((50, 80, 3), np.uint8)
    assert rec.note(img, (0, 0), changed=True) == 1
    assert rec.note(img, (0, 0), changed=True) == 2
    assert rec.full and rec.note(img, (0, 0), changed=True) is None
