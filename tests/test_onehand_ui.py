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

    def tune(self, name, value):
        self.tuned = (name, value)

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
    assert section.process.tuned == ("turn_speed", 2200) and section.profile.turn_speed == 2200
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


# ------------------------------------------------------------- sin esfuerzo
from a11y.onehand import person as person_data  # noqa: E402
from a11y.onehand.person import Person  # noqa: E402
from a11y.ui import onehand_setup as setup  # noqa: E402


@pytest.fixture
def clock(monkeypatch):
    t = [100.0]

    def now():
        t[0] += 0.5
        return t[0]
    monkeypatch.setattr(setup.time, "monotonic", now)
    return t


def test_person_wizard_from_start_to_end(app, clock):
    d = setup.PersonWizard()
    assert not d.next_btn.isEnabled()
    for name in ("J", "J", "Esc", "K", "Espacio"):
        press(d, name)
    press(d, "L", repeat=True)
    assert d.keys == [key("J"), key("K"), key("Espacio")]
    d.next_btn.click()
    d.answers["little"].click()
    d.answers["no"].click()
    for _ in range(3):
        press(d, "J")
    assert d.result() == d.DialogCode.Accepted
    assert d.person == Person([key("J"), key("K"), key("Espacio")], "little", "no", 80, 250)


def test_person_wizard_can_end_after_one_key_and_skip_the_taps(app, clock):
    d = setup.PersonWizard()
    press(d, "J")
    d.next_btn.click()
    d.answers["no"].click()
    d.answers["no"].click()
    d.next_btn.click()
    assert d.person == Person([key("J")], "no", "no")


def test_person_wizard_ends_by_itself_with_eight_keys(app, clock):
    d = setup.PersonWizard()
    for c in "ASDFGHJK":
        press(d, c)
    assert d.step == 1


@pytest.fixture(autouse=True)
def no_questions(monkeypatch):
    monkeypatch.setattr(sec.OneHandSection, "_ask_fixed_camera", lambda self: False)
    monkeypatch.setattr(sec.GameKeys, "exec", lambda self: self.DialogCode.Rejected)


def pick_effortless(s):
    s.template_combo.setCurrentIndex(s.template_combo.findData("effortless"))
    s._change_template()


def test_effortless_asks_about_the_person_only_once(section, monkeypatch):
    asked = []

    def ask(self):
        asked.append(1)
        self.person = Person([key(c) for c in "JKLIU"], "no", "no")
        return self.DialogCode.Accepted
    monkeypatch.setattr(sec.PersonWizard, "exec", ask)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    pick_effortless(section)
    p = section.profile
    assert p.template == "effortless" and p.key_for("advance") == key("I") and asked == [1]
    assert not section.camera_combo.isHidden() and section.hand_combo.isHidden() and not section.keys_btn.isHidden()
    p.actions["interact"].chord = [key("Intro num.")]
    section.camera_combo.setCurrentIndex(section.camera_combo.findData(True))
    section._change_template()
    p = section.profile
    assert p.fixed_camera and p.key_for("move_forward") == key("I") and p.actions["interact"].chord == [key("Intro num.")]
    assert asked == [1]
    section._choose_game()
    assert section.profile.fixed_camera and section.camera_combo.currentData() is True


def test_cancelling_the_wizard_changes_nothing(section, monkeypatch):
    monkeypatch.setattr(sec.PersonWizard, "exec", lambda self: self.DialogCode.Rejected)
    pick_effortless(section)
    assert section.profile.template == "reduced" and section.template_combo.currentData() == "reduced"


def test_person_can_be_forgotten(app, tmp_path):
    person_data.save(Person([key("J")]), tmp_path)
    d = setup.PersonWizard(folder=tmp_path)
    d.forget_btn.click()
    assert person_data.load(tmp_path) is None and d.forgotten
    assert setup.PersonWizard(folder=tmp_path).forget_btn.isHidden()


def test_game_keys_one_by_one(app):
    from a11y.onehand import layout
    p = layout.build(Person([key(c) for c in "JKLIUO"]), build("reduced", "x"), True)
    d = setup.GameKeys(p)
    assert d.todo[:3] == ["move_left", "move_back", "move_right"] and "menu_mode" not in d.todo
    press(d, "4 num.")
    press(d, "8 num.")
    d.back_btn.click()
    press(d, "2 num.")
    d.skip_btn.click()
    d.finish_btn.click()
    assert d.p.actions["move_left"].chord == [key("4 num.")] and d.p.actions["move_back"].chord == [key("2 num.")]
    assert d.p.actions["move_right"].chord == [key("D")] and p.actions["move_left"].chord == [key("A")]


def test_free_camera_asks_for_the_walking_key(app):
    from a11y.onehand import layout
    p = layout.build(Person([key(c) for c in "JKLIU"]), build("reduced", "x"), False)
    todo = setup.GameKeys(p).todo
    assert "move_forward" in todo and "game_turn_left" not in todo
    p.turn_method = "keys"
    assert "game_turn_left" in setup.GameKeys(p).todo


def test_panel_says_the_mode_with_words():
    from a11y.onehand import layout
    p = layout.build(Person([key(c) for c in "JKLIU"]), build("reduced", "x"), False)
    html = panel_html(p, Snapshot(menu=True))
    assert "MODO MENÚ" in html and "Ir a la izquierda" in html and "Girar a la izquierda" not in html
    assert "MODO MENÚ" in panel_html(p, Snapshot(menu=True), compact=True)


def test_editor_keeps_the_effortless_list(app):
    from a11y.onehand import layout
    p = layout.build(Person([key("J")]), build("reduced", "x"), False)
    d = dlg.ProfileEditor(p)
    d._save()
    assert d.p.list_items == p.list_items and d.p.scan_ms == p.scan_ms and d.p.tap_only


def test_slider_sets_how_much_each_tap_turns(section, monkeypatch):
    from a11y.onehand import layout
    who = Person([key(c) for c in "JKLIU"], "no", "no")
    section._keep(layout.build(who, section.profile, False))
    assert section.profile.turn_px == 600            # con 200, media vuelta serían más de veinte toques
    remap(section)
    assert "cada toque" in section.speed_label.text() and section.speed.value() == 6
    section.profile.risk_accepted = True
    section.start()
    section.speed.setValue(9)
    assert section.process.tuned == ("turn_px", 900) and section.profile.turn_px == 900
    section.stop()
    assert layout.build(who, section.profile, False).turn_px == 900   # lo ajustado se conserva


def test_first_time_asks_for_the_camera_and_the_keys(section, monkeypatch):
    person_data.save(Person([key(c) for c in "WASDEQ"], "yes", "no"), sec.app_data_dir())
    monkeypatch.setattr(sec.OneHandSection, "_ask_fixed_camera", lambda self: True)
    shown = []
    monkeypatch.setattr(sec.GameKeys, "exec", lambda self: shown.append(self.p.game) or self.DialogCode.Accepted)
    pick_effortless(section)
    p = section.profile
    assert p.fixed_camera and p.key_for("move_forward") == key("W") and shown == ["juego"]


def test_an_action_the_game_lacks_leaves_its_key_to_another(section, monkeypatch):
    who = Person([key(c) for c in "WASDEQZX"], "yes", "no")
    person_data.save(who, sec.app_data_dir())
    from a11y.onehand import layout
    section._keep(layout.build(who, section.profile, True))

    def without_cancel(self):
        self._go(self.todo.index("cancel"))
        self.absent_btn.click()
        return self.DialogCode.Accepted
    monkeypatch.setattr(sec.GameKeys, "exec", without_cancel)
    section._ask_game_keys()
    p = section.profile
    assert p.absent == ["cancel"] and not p.key_for("cancel") and "cancel" not in p.list_items and len(p.bindings) == 8
    assert "cancel" in setup.GameKeys(p).todo        # se puede recuperar


def test_ff7_comes_ready(section, monkeypatch):
    who = Person([key(c) for c in "WASDQEZX"], "no", "no")
    person_data.save(who, sec.app_data_dir())
    monkeypatch.setattr(sec.OneHandSection, "_ask_fixed_camera", lambda self: pytest.fail("ya se sabe"))
    w = WindowInfo(3, "FINAL FANTASY VII Steam Edition", "FFVII.exe", False)
    section._use_window(w)
    pick_effortless(section)
    p = section.profile
    chords = {a: p.actions[a].chord for a in ("move_forward", "interact", "cancel", "menu", "no_encounters")}
    assert chords == {a: [key(k)] for a, k in (("move_forward", "W"), ("interact", "Espacio"), ("cancel", "C"),
                                               ("menu", "X"), ("no_encounters", "F2"))}
    assert p.fixed_camera and p.key_for("move_left") == key("A") and p.pause_key == key("F12")
    assert "no_encounters" in p.list_items and not {"crouch", "run", "jump", "look_up"} & set(p.list_items)


def test_a_profile_made_before_knowing_the_game_is_laid_out_again(section):
    from a11y.onehand import layout
    who = Person([key(c) for c in "AWSDQEZX"], "yes", "no")
    person_data.save(who, sec.app_data_dir())
    old = layout.build(who, build("reduced", "FFVII"), False)
    old.route = "remap"
    section.store.save(old)
    section._use_window(WindowInfo(3, "FINAL FANTASY VII Steam Edition", "FFVII.exe", False))
    p = section.profile
    assert p.key_for("move_forward") == key("W") and p.key_for("move_back") == key("S") and p.route == "remap"


class FakeWatcher:
    made = []

    def __init__(self, source, *a, **k):
        self.source, self.menu, self.fades, self.stopped = source, None, 0, False
        FakeWatcher.made.append(self)

    def stop(self):
        self.stopped = True


def activate_ff7(section, monkeypatch, hold="no", auto=True):
    FakeWatcher.made = []
    monkeypatch.setattr(sec, "MenuWatcher", FakeWatcher)
    person_data.save(Person([key(c) for c in "WASDQE"], hold, "no"), sec.app_data_dir())
    section._use_window(WindowInfo(3, "FINAL FANTASY VII Steam Edition", "FFVII.exe", False))
    pick_effortless(section)
    section.profile.route, section.profile.risk_accepted, section.profile.auto_menu = "remap", True, auto
    section.start()
    return section.process


def test_the_menu_mode_follows_the_game(section, monkeypatch):
    proc = activate_ff7(section, monkeypatch)
    w = FakeWatcher.made[0]
    assert w.source.hwnd == 3
    section._poll()
    assert not hasattr(proc, "tuned")                         # aún no se sabe
    w.menu = True
    section._poll()
    assert proc.tuned == ("menu", True)
    proc.tuned = None
    section._poll()
    assert proc.tuned is None                                 # solo al cambiar: respeta lo que se elija a mano
    w.menu = False
    section._poll()
    assert proc.tuned == ("menu", False)
    w.fades = 1
    section._poll()
    assert proc.tuned == ("halt", True)
    section.stop()
    assert w.stopped


def test_nothing_is_watched_when_it_is_not_needed(section, monkeypatch):
    activate_ff7(section, monkeypatch, hold="yes")
    assert FakeWatcher.made == []
    section.stop()
    activate_ff7(section, monkeypatch, auto=False)
    assert FakeWatcher.made == []
    section.stop()


def test_the_automatic_menu_can_be_turned_off(section, monkeypatch):
    activate_ff7(section, monkeypatch)
    section.stop()
    d = dlg.ProfileEditor(section.profile, section)
    assert d.fields["auto_menu"].isChecked()
    assert "auto_menu" not in dlg.ProfileEditor(build("reduced", "x"), section).fields
