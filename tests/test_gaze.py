"""Capa 4: tablero y selección al mantener la mirada. El juego es simulado; nunca se instalan ganchos."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QPointF, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.config import AppConfig  # noqa: E402
from a11y.gaze import MORE, REST, Board, BoardStore, Dwell, layout  # noqa: E402
from a11y.gaze.board import hit  # noqa: E402
from a11y.onehand import Engine, KeyOut, MoveOut, Profile, build  # noqa: E402
from a11y.onehand.engine import Snapshot  # noqa: E402
from a11y.platform.win32 import WindowInfo  # noqa: E402
from a11y.ui import gaze_section as sec, onehand_section  # noqa: E402
from a11y.ui.gaze_board import GazeBoard  # noqa: E402


def stare(d, target, start, seconds, factor=1.0):
    """Mira `target` ese tiempo, a 30 imágenes por segundo. Devuelve lo elegido."""
    n = round(seconds * 30)
    return [p for i in range(n + 1) if (p := d.update(target, start + i / 30, factor)[0])]


# ------------------------------------------------------------------ mirada
def test_staring_chooses_once_until_looking_away():
    d = Dwell(0.9)
    assert stare(d, "a", 0, 0.8) == []
    assert stare(d, "a", 0.84, 5) == ["a"]
    stare(d, "", 6, 0.5)
    assert stare(d, "a", 7, 1.1) == ["a"]


def test_a_blink_or_a_tremor_does_not_lose_the_button():
    d = Dwell(0.9)
    stare(d, "a", 0, 0.6)
    stare(d, "", 0.63, 0.1)
    stare(d, "b", 0.76, 0.03)
    assert stare(d, "a", 0.8, 0.5) == ["a"]


def test_glancing_or_a_long_pause_choose_nothing():
    d = Dwell(0.9)
    assert not any(stare(d, t, i * 0.6, 0.5) for i, t in enumerate("abcabc"))
    d.reset()
    d.update("a", 10)
    assert d.update("a", 20) == ("", "")                  # la aplicación se paró 10 s


# ----------------------------------------------------------------- tablero
@pytest.mark.parametrize("size", [14, 24, 30])
@pytest.mark.parametrize("screen", [(1920, 1080), (1280, 1024), (3440, 1440)])
def test_buttons_fit_apart_and_leave_the_centre_free(size, screen):
    w, h = screen
    rs = layout(w, h, size)
    assert len(rs) == 8 and hit(rs, w / 2, h / 2) == ""
    boxes = [QRect(*map(int, r)) for r in rs.values()]
    assert all(QRect(0, 0, w, h).contains(b) for b in boxes)
    assert not any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])


def test_the_looked_button_is_a_bit_wider():
    rs = layout(1000, 1000, 20)
    x, y, w, h = rs["left"]
    assert hit(rs, x + w * 1.1, y + h / 2) == "" and hit(rs, x + w * 1.1, y + h / 2, "left") == "left"


def test_board_is_saved_per_game_and_survives_damage(tmp_path):
    p, store = Profile(), BoardStore(tmp_path)
    b = store.load("Mi: juego", p)
    assert b.pages[0][1] == "advance" and not b.risk_accepted
    b.pages, b.risk_accepted = [["map", "", "", "", "", ""]], True
    store.save(b)
    assert store.load("Mi: juego", p) == b
    store.path("Mi: juego").write_text('{"pages": [["no_existe"], 3, ["jump"]], "risk_accepted": 1}', encoding="utf-8")
    again = store.load("Mi: juego", p)
    assert again.pages == [["jump", "", "", "", "", ""]] and not again.risk_accepted
    store.path("Mi: juego").write_text("{", encoding="utf-8")
    assert store.load("Mi: juego", p).pages == Board().clean(p).pages


# ------------------------------------------------------------------- motor
def test_looking_turns_until_looking_away():
    e = Engine(sec.gaze_profile(build("reduced", "J")))
    e.tick(0.0)
    e.hold_turn("turn_right", 0.0)
    moved = sum(o.dx for i in range(1, 11) for o in e.tick(i * 0.05) if isinstance(o, MoveOut))
    assert moved > 0
    e.end_hold(0.5)
    assert e.tick(0.6) == [] and not e.busy


def test_only_turns_can_be_held_and_everything_is_released():
    p = sec.gaze_profile(build("reduced", "J"))
    e = Engine(p)
    assert e.hold_turn("attack", 0.0) == []
    e.perform("advance", 0.0)
    e.perform("run", 0.0)
    assert len(e.held) == 2
    out = e.release()
    assert e.held == [] and len(out) == 2 and all(isinstance(o, KeyOut) and not o.down for o in out)
    assert e.state == "active"


def test_the_keyboard_stays_normal():
    e = Engine(sec.gaze_profile(build("reduced", "J")))
    for k in build("reduced", "J").bindings:
        assert e.on_key(k, True, 0.0) == (False, [])


# ---------------------------------------------------------------- interfaz
@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


class FakeProcess:
    made = []

    def __init__(self, profile, pid):
        self.profile, self.orders, self.news, self.stopped = profile, [], [], False
        FakeProcess.made.append(self)

    def poll(self):
        n, self.news = self.news, []
        return n

    def perform(self, a):
        self.orders.append(a)

    def hold_turn(self, a):
        self.orders.append(("hold", a))

    def end_hold(self):
        self.orders.append("end")

    def release(self):
        self.orders.append("release")

    def stop(self):
        self.stopped = True


@pytest.fixture
def section(app, tmp_path, monkeypatch):
    monkeypatch.setenv("A11Y_DATA_DIR", str(tmp_path))
    FakeProcess.made = []
    monkeypatch.setattr(sec, "RemapProcess", FakeProcess)
    w = onehand_section.win32
    monkeypatch.setattr(w, "list_windows", lambda *_: [WindowInfo(1, "Juego", "juego.exe", False)])
    monkeypatch.setattr(w, "is_window", lambda h: True)
    monkeypatch.setattr(w, "window_pid", lambda h: 42)
    monkeypatch.setattr(w, "client_rect_on_screen", lambda h: (0, 0, 800, 600))
    r = onehand_section.input_remap
    monkeypatch.setattr(r, "process_path", lambda pid: str(tmp_path / "juego" / "juego.exe"))
    monkeypatch.setattr(r, "running_processes", lambda: ["explorer.exe"])
    monkeypatch.setattr(r, "can_send_to", lambda pid: True)
    (tmp_path / "juego").mkdir()
    (tmp_path / "juego" / "juego.exe").write_text("")
    cfg = AppConfig()
    one = onehand_section.OneHandSection(cfg)
    one.game_combo.setCurrentIndex(0)
    one._choose_game()
    s = sec.GazeSection(cfg, one)
    monkeypatch.setattr(s, "_accept_risk", lambda *_: True)
    yield s
    s.close_layer()


class Eyes:
    """Mira los botones de un tablero con un reloj propio."""

    def __init__(self, board):
        self.b, self.now = board, 0.0

    def at(self, button, seconds=2.0):
        for _ in range(round(seconds * 30)):
            r = self.b.rects().get(button)
            self.b.look(QPointF(r[0] + r[2] / 2, r[1] + r[3] / 2) if r else None, self.now)
            self.now += 1 / 30
        return self

    def away(self):
        return self.at("nada", 0.5)


def test_starts_resting_and_nothing_can_be_chosen(app):
    b = GazeBoard(Profile(), Board().clean(Profile()).pages, 0.9, 24, 55)
    b.resize(1000, 800)
    got = []
    b.chosen.connect(got.append)
    eyes = Eyes(b)
    assert list(b.rects()) == [REST] and b.text(REST) == "Empezar"
    eyes.at("top_left")
    assert got == []
    eyes.at(REST).away().at("top_left").away()
    assert got == ["attack"]
    eyes.at(MORE).away().at("top_left").away()
    assert got == ["attack", "menu"]


def test_using_it_in_a_game(section):
    section.start()
    p = FakeProcess.made[0]
    section._timer.stop()
    assert section.board.rects() == {}                     # el juego aún no está delante
    p.news = [("state", Snapshot(), [], (0, 0))]
    assert section._poll()
    eyes = Eyes(section.board).at(REST).away().at("left").away().at("top").away()
    assert p.orders == [("hold", "turn_left"), "end", "advance"]
    p.news = [("state", Snapshot(walking=True), [], (0, 0))]
    section._poll()
    assert section.board.text("top") == "Parar"
    eyes.at(REST)
    assert p.orders[-1] == "release"
    p.news = [("end", "emergency")]
    assert not section._poll()
    assert section.board is None and p.stopped


def test_losing_the_game_while_turning_ends_the_turn(section):
    section.start()
    p = FakeProcess.made[0]
    section._timer.stop()
    section.board.set_state(False, set())
    eyes = Eyes(section.board).at(REST).away().at("right")
    section.board.set_state(True, set())
    eyes.at("right", 0.1)
    assert p.orders == [("hold", "turn_right"), "end"]


def test_the_two_layers_are_not_on_at_once(section):
    section.start()
    section.onehand.start()
    assert "capa 4" in section.onehand.status.text() and section.onehand.process is None
    section.stop()
    section.onehand.process = object()
    section.start()
    assert section.board is None and "capa 3" in section.status.text()
    section.onehand.process = None


def test_an_anticheat_blocks_it(section, monkeypatch):
    monkeypatch.setattr(onehand_section.input_remap, "running_processes", lambda: ["EasyAntiCheat.exe"])
    section.start()
    assert not FakeProcess.made and "antitrampas" in section.status.text() and "guía" not in section.status.text()


def test_practice_sends_nothing(section):
    section.practice()
    section._timer.stop()
    Eyes(section.board).at(REST).away().at("top")
    assert not FakeProcess.made and section.board.text("top") == "Parar"
    section.stop()


def test_editor_keeps_the_chosen_buttons(section):
    p, b = section._load()
    d = sec.BoardEditor(b, p)
    assert d.pages()[:2] == b.pages
    d.combos[0][0].setCurrentIndex(d.combos[0][0].findData("map"))
    assert d.pages()[0][0] == "map"


def test_gaze_with_the_effortless_profile_walks_runs_turns_and_rests():
    from tests.test_onehand_engine import effortless

    source = effortless(template="effortless").e.p
    source.actions["run"].toggle = True
    p = sec.gaze_profile(source)
    e = Engine(p)
    run = p.actions["run"].chord
    e.perform("run", 0.0)
    assert e.held == []                                   # correr espera a que se ande
    e.perform("advance", 0.1)
    walking = set(e.held)
    assert walking >= {*p.actions["move_forward"].chord, *run}
    e.hold_turn("turn_left", 0.2)
    e.tick(0.3)
    e.end_hold(0.4)
    assert set(e.held) == walking                         # mirar a un lado no para
    e.release()
    assert e.held == [] and not e.busy
