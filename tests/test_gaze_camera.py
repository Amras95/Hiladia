"""Capa 4 con cámara: caras dibujadas (de nadie) y una cámara de mentira. Nunca se enciende una de verdad."""
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from tests.drawn_face import face  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.gaze import MORE, REST, layout  # noqa: E402
from a11y.gaze.board import nearest  # noqa: E402
from a11y.gaze.calibration import Smoother, fit, load  # noqa: E402
from a11y.gaze.camera import FAILED, OFF, ON, Camera  # noqa: E402
from a11y.gaze.face import Face, FaceReader  # noqa: E402
from a11y.ui import gaze_section as sec  # noqa: E402
from a11y.ui.gaze_calibration import CalibrationWindow  # noqa: E402
from tests.test_gaze import FakeProcess, app, section  # noqa: E402,F401

SPOTS = [(0.5, 0.5)] + [(x + w / 2, y + h / 2) for x, y, w, h in layout(1, 1, 24).values()]


def looking(spot, dx=0.0, dy=0.0):
    return face((spot[0] - 0.5) * 1.6, (spot[1] - 0.5) * 1.6, dx, dy)


# -------------------------------------------------------------------- cara
def test_finds_the_eyes_in_a_drawn_face():
    f = FaceReader().read(face())
    assert f is not None
    assert np.allclose(f.irises, [[287, 226], [353, 226]], atol=4)
    assert FaceReader().read(np.zeros((480, 640, 3), np.uint8)) is None


def test_the_numbers_follow_the_eyes():
    r = FaceReader()
    x = [r.read(face(g, 0)).features[[0, 3]].mean() for g in (-1, -0.5, 0, 0.5, 1)]
    assert x == sorted(x) and x[-1] - x[0] > 0.15


def test_loses_and_finds_the_face_again():
    r = FaceReader()
    assert r.read(face()) and r.read(np.zeros((480, 640, 3), np.uint8)) is None and r.read(face(dx=80))


# ------------------------------------------------------------- calibración
@pytest.fixture(scope="module")
def calibrated():
    r, rng = FaceReader(), np.random.default_rng(1)
    reads = [(s, [r.read(looking(s, *rng.normal(0, 1.5, 2))) for _ in range(20)]) for s in SPOTS]
    return fit([(s, [(f.features, f.openness) for f in fs]) for s, fs in reads], (0, 0, 800, 600)), r


def test_calibrated_eyes_land_on_the_right_zone(calibrated):
    c, r = calibrated
    every = layout(1, 1, 24)
    names = ["", *every]
    got = [nearest(every, *c.point(r.read(looking(s, 4, 3)).features), 1, 1) for s in SPOTS]
    assert sum(a == b for a, b in zip(got, names)) >= 8
    assert c.total == 9 and c.quality in ("good", "fair")


def test_a_bad_calibration_is_not_called_good():
    rng = np.random.default_rng(2)
    blind = [(s, [(rng.normal(0, 0.05, 11), 0.4) for _ in range(30)]) for s in SPOTS]      # los ojos no dicen nada
    assert fit(blind, (0, 0, 1, 1)).quality == "poor"


def test_calibration_is_kept_and_damage_is_ignored(calibrated, tmp_path):
    c, r = calibrated
    p = tmp_path / "a" / "c.json"
    assert load(p) is None
    c.save(p)
    f = r.read(looking((0.2, 0.2))).features
    assert load(p).point(f) == pytest.approx(c.point(f)) and load(p).screen == (0, 0, 800, 600)
    p.write_text('{"mean": [1]}', encoding="utf-8")
    assert load(p) is None


def test_looking_well_outside_and_blinking_are_not_a_point(calibrated):
    c, r = calibrated
    f = r.read(looking((0.5, 0.5)))
    far = f.features.copy()
    far[[0, 3]] += 1.5
    assert c.point(far) is None and c.blinking(f.openness * 0.3) and not c.blinking(f.openness)


def test_smoothing_ignores_a_jump_and_follows_the_gaze():
    s = Smoother()
    for i in range(10):
        s.add((0.1, 0.1), i / 30)
    assert s.add((0.9, 0.9), 10 / 30) == (0.1, 0.1)
    for i in range(11, 26):
        out = s.add((0.9, 0.9), i / 30)
    assert out == (0.9, 0.9)


# ------------------------------------------------------------------ cámara
class FakeCapture:
    def __init__(self, images=1, opened=True):
        self.opened, self.released = opened, False

    def isOpened(self):
        return self.opened

    def read(self):
        return True, np.zeros((48, 64, 3), np.uint8)

    def release(self):
        self.released = True


class FakeReader:
    def read(self, _img):
        return "cara"


def until(ok, seconds=3.0):
    end = time.time() + seconds
    while not ok() and time.time() < end:
        time.sleep(0.01)
    return ok()


def test_the_camera_is_released_when_stopped():
    cap = FakeCapture()
    c = Camera(0, lambda i: cap, FakeReader)
    assert until(lambda: c.state == ON) and c.latest[2] == "cara"
    c.stop()
    assert cap.released and c.state == OFF


def test_a_camera_that_does_not_open_is_reported():
    c = Camera(0, lambda i: FakeCapture(opened=False), FakeReader)
    assert until(lambda: c.state == FAILED)
    c.stop()


# ---------------------------------------------------------------- interfaz
class StillCamera:
    """Cámara de mentira: enseña la lectura que se le ponga."""
    made = []

    def __init__(self, index=0):
        self.state, self.latest, self.stopped = ON, (0, 0.0, None), False
        StillCamera.made.append(self)

    def see(self, f, when=None):
        self.latest = (self.latest[0] + 1, time.perf_counter() if when is None else when, f)

    def stop(self):
        self.stopped = True


def fake_face(spot):
    f = np.zeros(11)
    f[[0, 3]], f[[1, 4]] = (spot[0] - 0.5) * 0.3, (spot[1] - 0.5) * 0.15
    return Face(None, None, f, 0.4)


@pytest.fixture
def eyes(section, monkeypatch):  # noqa: F811
    StillCamera.made = []
    monkeypatch.setattr(sec, "Camera", StillCamera)
    section.cfg.gaze.camera_ok = True
    section.source_combo.setCurrentIndex(1)
    section._choose_source()
    return section


def test_calibration_window_goes_through_the_nine_points(app):  # noqa: F811
    cam, now, got = StillCamera(), [0.0], []
    w = CalibrationWindow(cam, app.primaryScreen(), 24, clock=lambda: now[0])
    w._timer.stop()
    w.done.connect(got.append)
    while not got and now[0] < 60:
        cam.see(fake_face(w.spots[min(len(w.samples), 8)]))
        w.step()
        now[0] += 1 / 30
    assert got[0].hits == 9 and got[0].quality == "good" and now[0] < 30
    w.close()
    assert len(got) == 1


def test_calibration_gives_up_without_a_face(app):  # noqa: F811
    cam, now, got, said = StillCamera(), [0.0], [], []
    w = CalibrationWindow(cam, app.primaryScreen(), 24, clock=lambda: now[0])
    w._timer.stop()
    w.done.connect(got.append)
    w.message.connect(said.append)
    while not got and now[0] < 60:
        cam.see(None)
        w.step()
        now[0] += 0.1
    assert got == [None] and "cara" in said[0]


def test_the_camera_stays_off_until_asked_and_needs_permission(section, monkeypatch):  # noqa: F811
    StillCamera.made = []
    monkeypatch.setattr(sec, "Camera", StillCamera)
    monkeypatch.setattr(sec.QMessageBox, "exec", lambda self: 0)       # cierra la pregunta sin aceptar
    section.source_combo.setCurrentIndex(1)
    section._choose_source()
    section.calibrate()
    section.practice()
    section.start()
    assert StillCamera.made == [] and section.board is None and not FakeProcess.made


def test_without_calibration_it_asks_for_it(eyes):
    eyes.practice()
    assert eyes.board is None and "calibrar" in eyes.status.text() and StillCamera.made == []


def test_looking_chooses_and_losing_the_face_rests(eyes, monkeypatch):
    geo = QApplication.primaryScreen().geometry().getRect()
    eyes.calibration = fit([(s, [(fake_face(s).features, 0.4)] * 12) for s in SPOTS], geo)
    now = [100.0]
    monkeypatch.setattr(sec.time, "perf_counter", lambda: now[0])
    eyes.practice()
    eyes._timer.stop()
    cam = StillCamera.made[0]
    assert eyes.board.geometry() == QRect(*geo)

    def look(name, seconds):
        rs = layout(1, 1, 24)
        x, y, w, h = rs.get(name, (0.5, 0.5, 0, 0))
        for _ in range(round(seconds * 30)):
            cam.see(fake_face((x + w / 2, y + h / 2)) if name is not None else None, now[0])
            eyes._tick()
            now[0] += 1 / 30
    look("", 1)
    look(REST, 2)
    assert not eyes.board.resting
    look("", 0.6)
    look("top", 1.6)
    assert eyes.board.on == {"advance"}
    look(None, 1.5)
    assert "cara" in eyes.board.notice and not eyes.board.resting
    look(None, 2)
    assert eyes.board.resting and eyes.board.on == set()
    eyes.stop()
    assert cam.stopped and eyes.camera is None


def test_the_nearest_button_wins_but_not_the_centre():
    rs = layout(1000, 800, 24)
    assert nearest(rs, 500, 400, 1000, 800) == ""
    assert nearest(rs, 500, 820, 1000, 800) == MORE
    assert nearest(rs, -100, 380, 1000, 800) == "left"
