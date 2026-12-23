"""Capa 3: interfaz. Las teclas y el juego son simulados; nunca se instalan ganchos."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from a11y.config import AppConfig  # noqa: E402
from a11y.onehand import build  # noqa: E402
from a11y.onehand.engine import Snapshot  # noqa: E402
from a11y.onehand.keys import key, scan_of  # noqa: E402
from a11y.platform.win32 import WindowInfo  # noqa: E402
from a11y.ui import onehand_dialogs as dlg, onehand_section as sec  # noqa: E402
from a11y.ui.onehand_panel import OneHandPanel, panel_html  # noqa: E402


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def press(w, name, repeat=False):
    for t, f in ((QEvent.KeyPress, w.keyPressEvent), (QEvent.KeyRelease, w.keyReleaseEvent)):
        f(QKeyEvent(t, 0, Qt.NoModifier, scan_of(key(name)), 0, 0, "", repeat))


class FakeProcess:
    made = []

    def __init__(self, profile, pid):
        self.news, self.stopped = [], False
        FakeProcess.made.append(self)

    def set_turn_speed(self, speed):
        self.speed = speed

    def poll(self):
        n, self.news = self.news, []
        return n

    def stop(self):
        self.stopped = True


@pytest.fixture
def section(app, tmp_path, monkeypatch):
    monkeypatch.setenv("A11Y_DATA_DIR", str(tmp_path))
    FakeProcess.made = []
    monkeypatch.setattr(sec, "RemapProcess", FakeProcess)
    monkeypatch.setattr(sec.win32, "list_windows", lambda: [WindowInfo(1, "Juego", "juego.exe", False)])
    monkeypatch.setattr(sec.win32, "is_window", lambda h: True)
    monkeypatch.setattr(sec.win32, "window_pid", lambda h: 42)
    monkeypatch.setattr(sec.input_remap, "process_path", lambda pid: str(tmp_path / "juego" / "juego.exe"))
    monkeypatch.setattr(sec.input_remap, "running_processes", lambda: ["explorer.exe"])
    monkeypatch.setattr(sec.input_remap, "can_send_to", lambda pid: True)
    (tmp_path / "juego").mkdir()
    (tmp_path / "juego" / "juego.exe").touch()
    cfg = AppConfig()
    cfg.onehand.game = "juego"
    s = sec.OneHandSection(cfg)
    yield s
    s.close_layer()


def remap(s):
    s.route_combo.setCurrentIndex(s.route_combo.findData("remap"))
    s._quick()


def test_games_are_shown_by_title_and_found_when_opening_the_list(section, monkeypatch):
    c = section.game_combo
    monkeypatch.setattr(sec.win32, "list_windows", lambda: [WindowInfo(1, "Juego", "juego.exe", False),
                                                            WindowInfo(2, "Mi aventura", "nx64.exe", False),
                                                            WindowInfo(3, "Protegido", "", False)])
    c.opening.emit()                                 # se abrió después que Hiladia
    assert [c.itemText(i) for i in range(c.count())] == ["Juego", "Mi aventura (nx64)", "Protegido"]
    assert section.profile.game == "juego"
    c.setCurrentIndex(1)
    section._choose_game()
    assert section.profile.game == section.cfg.onehand.game == "nx64"
    monkeypatch.setattr(sec.win32, "list_windows", lambda: [])
    c.opening.emit()
    assert c.currentText() == "nx64 (no está abierto)" and section.profile.game == "nx64"


def test_picking_a_window_the_list_does_not_show(section, monkeypatch, tmp_path):
    section._use_window(WindowInfo(9, "Raro", "raro.exe", False))
    assert section.profile.game == "raro" and section.game_combo.currentText() == "Raro"
    section.game_combo.opening.emit()                # sigue ahí al desplegar la lista
    assert section.profile.game == "raro" and section.game_combo.currentData().hwnd == 9
    # otra ventana del mismo programa: manda la elegida
    section._use_window(WindowInfo(8, "Partida", "juego.exe", False))
    assert section.game_combo.currentData().hwnd == 8 and "antitrampas" not in section.status.text()
    (tmp_path / "juego" / "EasyAntiCheat").mkdir()
    section._use_window(WindowInfo(8, "Partida", "juego.exe", False))
    assert "Easy Anti-Cheat" in section.status.text() and "guía" in section.status.text()
    monkeypatch.setattr(sec.win32, "is_window", lambda h: False)
    section.game_combo.opening.emit()
    assert section.game_combo.currentData().hwnd == 1


def test_picker_can_show_every_window(app, monkeypatch):
    from a11y.capture import CaptureSource
    from a11y.ui import source_picker as sp
    asked = []
    monkeypatch.setattr(sp, "list_windows", lambda everything=False: asked.append(everything) or [
        CaptureSource("window", "Juego", hwnd=5, process="j.exe", minimized=True)])
    monkeypatch.setattr(sp, "list_monitors", lambda: [])
    d = sp.SourcePicker(game_only=True)
    d.all_check.setChecked(True)
    d._accept()
    assert asked == [False, True] and d.chosen.hwnd == 5


def test_says_what_is_going_on(section, monkeypatch):
    assert "no cambia ninguna tecla" in section.status.text()
    remap(section)
    assert "no para mando" in section.status.text()
    section.profile.risk_accepted = True
    section.start()
    section.process.news = [("state", Snapshot("waiting"), [], (0, 0))]
    monkeypatch.setattr(sec.input_remap, "foreground_pid", lambda: 77)
    monkeypatch.setattr(sec.win32, "process_name", lambda pid: "otro_juego.exe")
    for _ in range(10):
        section._poll()
    assert "otro_juego.exe" in section.status.text()
    section.process.news = [("state", Snapshot("active"), [], (5, 4))]
    section._poll()
    assert "recibidas: 5, enviadas al juego: 4" in section.status.text()


def test_known_game_gets_its_keys(section, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    section._use_window(WindowInfo(3, "FINAL FANTASY VII REBIRTH", "ff7rebirth_.exe", False))
    assert section.profile.actions["interact"].chord == [key("F")]
    section.template_combo.setCurrentIndex(section.template_combo.findData("general"))
    section._change_template()
    p = section.store.load("ff7rebirth_")
    assert p.turn_method == "keys" and p.actions["map"].chord == [key("Tab")] and "reload" in p.list_items


def test_starts_in_guide_mode_and_never_active(section, monkeypatch):
    assert section.profile.route == "guide" and section.process is None
    shown = []
    monkeypatch.setattr(section, "show_guide", lambda: shown.append(1))
    section.toggle()
    assert shown and not FakeProcess.made


def test_risk_must_be_accepted_once_per_game(section, monkeypatch):
    remap(section)
    answers, asked = [False, True], []
    monkeypatch.setattr(section, "_accept_risk", lambda c: asked.append(1) or answers.pop(0))
    section.toggle()
    assert section.process is None and not section.profile.risk_accepted
    section.toggle()
    assert section.process is not None
    section.toggle()
    assert FakeProcess.made[0].stopped and section.process is None
    section.toggle()
    assert len(asked) == 2 and section.store.load("juego").risk_accepted


@pytest.mark.parametrize("what", ["folder", "running", "unknown", "admin"])
def test_blocked_without_a_way_around(section, monkeypatch, tmp_path, what):
    remap(section)
    section.profile.risk_accepted = True
    if what == "folder":
        (tmp_path / "juego" / "EasyAntiCheat").mkdir()
    elif what == "running":
        monkeypatch.setattr(sec.input_remap, "running_processes", lambda: ["BEService.exe"])
    elif what == "unknown":
        monkeypatch.setattr(sec.input_remap, "process_path", lambda pid: "")
    else:
        monkeypatch.setattr(sec.input_remap, "can_send_to", lambda pid: False)
    section.toggle()
    assert not FakeProcess.made and "guía" in section.status.text()


def test_stops_by_itself(section, monkeypatch):
    remap(section)
    section.profile.risk_accepted = True
    section.start()
    section.process.news = [("state", Snapshot("active"), []), ("end", "emergency")]
    section._poll()
    assert section.process is None and "emergencia" in section.status.text()
    section.start()
    monkeypatch.setattr(sec.input_remap, "running_processes", lambda: ["EasyAntiCheat_EOS.exe"])
    for _ in range(50):
        if section.process:
            section._poll()
    assert section.process is None and "antitrampas" in section.status.text()


def test_changing_template_keeps_game_keys(section, monkeypatch):
    section.profile.actions["jump"].chord = [key("J")]
    section.store.save(section.profile)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    section.template_combo.setCurrentIndex(section.template_combo.findData("general"))
    section._change_template()
    assert section.profile.template == "general" and section.profile.actions["jump"].chord == [key("J")]


def test_turn_speed_changes_while_playing(section):
    remap(section)
    section.profile.risk_accepted = True
    section.start()
    section.speed.setValue(22)
    assert section.process.speed == 2200 and section.profile.turn_speed == 2200
    section._choose_game()
    assert section.store.load("juego").turn_speed == 2200


def test_choosing_the_right_hand(section, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    assert not section.hand_combo.isHidden()
    section.hand_combo.setCurrentIndex(section.hand_combo.findData("right"))
    section._change_template()
    assert section.store.load("juego").key_for("advance") == key("I")


def test_back_to_the_template(section, monkeypatch):
    section.profile.assign(key("P"), "advance")
    section.profile.turn_px = 999
    section.store.save(section.profile)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    section.reset_btn.click()
    assert section.profile.key_for("advance") == key("W") and section.profile.turn_px == 200


def test_wizard_confirms_by_pressing_twice(app, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(dlg.time, "monotonic", lambda: now[0])
    w = dlg.KeyWizard(build("reduced", "x"))

    def tap(name, wait=1.0, **kw):
        now[0] += wait
        press(w, name, **kw)

    tap("Esc")
    assert "reservada" in w.info.text()
    tap("K")
    tap("K", wait=0.1)                               # rebote: no cuenta como confirmación
    assert w.step == 0
    tap("K", repeat=True)
    assert w.step == 0
    tap("K")
    assert w.step == 1
    tap("K")
    assert "ya la has usado" in w.info.text()
    tap("L")
    assert "pegada" in w.info.text()
    tap("L")
    for _ in range(6):
        w.skip()
    assert w.p.bindings == {key("K"): ["advance", ""], key("L"): ["turn_left", ""]}
    assert {"look_up", "look_down"} <= set(w.p.list_items)


def test_editor_saves_a_valid_profile(app, monkeypatch):
    e = dlg.ProfileEditor(build("general", "x"))
    got = [[key("Ctrl"), key("3")], [key("P")]]
    monkeypatch.setattr(dlg, "capture", lambda *a: got.pop(0))
    monkeypatch.setattr(dlg.QInputDialog, "getText", lambda *a, **k: ("Curar", True))
    e._add_custom()
    e._add_key()
    e._set_action(key("P"), 0, "custom1")
    e._set_action(key("Q"), 0, "")
    e.fields["step_ms"].setValue(900)
    e._save()
    assert e.p.bindings[key("P")] == ["custom1", ""] and e.p.bindings[key("Q")] == ["", "aim"]
    assert e.p.actions["custom1"].chord == [key("Ctrl"), key("3")] and e.p.step_ms == 900
    e.game.selectRow(e.game.rowCount() - 1)
    e._remove_custom()
    assert "custom1" not in e.p.actions


def test_groups_can_be_edited_and_seen(app, monkeypatch):
    e = dlg.ProfileEditor(build("mmo", "x"))
    monkeypatch.setattr(dlg.QInputDialog, "getText", lambda *a, **k: ("Bola de fuego", True))
    e.game.selectRow(list(e.p.actions).index("skill1"))
    e._rename()
    e._rename_group(0, "Daño")
    c = e.group_items[0][1]
    c.setCurrentIndex(c.findData("jump"))
    c.activated.emit(c.currentIndex())
    e.fields["group_keep_open"].setChecked(True)
    e._save()
    assert e.p.groups[0] == {"name": "Daño", "items": ["skill1", "jump", "skill3", "skill4"]} and e.p.group_keep_open
    html = panel_html(e.p, Snapshot(group=1), compact=True)
    assert "Daño" in html and "Bola de fuego" in html and "Saltar" in html


def test_switching_to_mmo_and_back(section, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    for t in ("mmo", "general", "mmo"):
        section.template_combo.setCurrentIndex(section.template_combo.findData(t))
        section._change_template()
        assert section.profile.template == t and section.store.load("juego") == section.profile
    assert section.profile.groups[3]["items"][3] == "skill16"


def test_guide_and_panel_texts(app):
    p = build("general", "x")
    g = dlg.GuideDialog(p)
    g.list.item(0).setCheckState(Qt.Checked)
    assert len(g.done_actions()) == 1
    assert "EN PAUSA" in panel_html(p, Snapshot("paused"))
    p.actions["jump"].name = "<b>Saltar"
    p.list_items = ["jump"]
    html = panel_html(p, Snapshot(list_open=True))
    assert "&lt;b&gt;Saltar" in html and "Cerrar la lista" in html
    w = OneHandPanel(p, [99999, 99999])
    assert any(s.geometry().contains(w.pos()) for s in app.screens())
