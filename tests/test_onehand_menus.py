"""Capa 3: reconocer en pantalla los menús del juego para cambiar de modo sin que haya que pedirlo."""
import time

import numpy as np

from a11y.onehand import build, games, layout, menus
from a11y.onehand.engine import WAITING
from a11y.onehand.keys import key
from a11y.onehand.person import Person
from tests.test_onehand_engine import DOWN, MENU, S_, UP, effortless


def field():
    im = np.zeros((1080, 1920, 3), np.uint8)
    im[30:1050, 240:1680] = (60, 70, 50)                 # verdoso, como la estación
    im[500:800, 800:900] = (120, 60, 80)                 # la ropa morada de Cloud
    return im


def window(im, x, y, w, h):
    """Un cuadro como los del juego: degradado azul, borde claro y letras blancas."""
    shade = np.linspace(170, 60, h).astype(np.uint8)
    im[y:y + h, x:x + w] = (200, 200, 200)
    im[y + 6:y + h - 6, x + 6:x + w - 6] = 0
    im[y + 6:y + h - 6, x + 6:x + w - 6, 0] = shade[6:h - 6, None]
    im[y + h // 3:y + h // 3 + 20, x + 40:x + w // 2:12] = 255
    return im


def test_walking_has_no_menu():
    assert menus.visible(field()) is False


def test_battle_and_dialogue_windows_are_menus():
    assert menus.visible(window(field(), 240, 800, 600, 240)) is True          # combate
    assert menus.visible(window(field(), 500, 100, 500, 130)) is True          # un diálogo pequeño


def test_blue_that_is_not_a_window():
    sea = field()
    sea[600:1050, 240:1680] = (150, 90, 30)                                    # el mar no es azul puro
    speckled = field()
    speckled[::9, ::9] = (200, 0, 0)
    small = field()
    small[500:560, 500:560] = (200, 0, 0)
    assert [menus.visible(i) for i in (sea, speckled, small)] == [False] * 3


def test_a_black_screen_says_nothing():
    assert menus.visible(np.zeros((1080, 1920, 3), np.uint8)) is None


def test_a_single_odd_frame_does_not_change_the_mode():
    s = menus.Steady()
    assert [s.feed(v) for v in (False, True, False, True, True)] == [False, False, False, False, True]
    assert [s.feed(v) for v in (False, False, None, True)] == [True] * 4       # un destello o un fundido
    assert [s.feed(False) for _ in range(menus.OFF_READS)][-1] is False


def test_the_menu_stops_walking_and_each_tap_moves_once():
    s = effortless()
    s.tap(UP)
    s._apply(s.e.set_menu(True))
    assert s.game == set() and s.e.snapshot().menu and not s.e.snapshot().walking
    s.log.clear()
    s.down(DOWN)
    s.run(2)
    s.up(DOWN)
    assert len(s.log) == 2 and s.game == set()
    s._apply(s.e.set_menu(False))
    s.tap(DOWN)
    assert s.game == {S_}


def test_same_answer_again_does_not_undo_what_was_chosen_by_hand():
    s = effortless()
    s.tap(UP)
    s._apply(s.e.set_menu(False))
    assert s.game                                                             # sigue andando
    s.tap(MENU)
    assert s.e.snapshot().menu


def test_it_can_change_while_the_game_is_behind():
    s = effortless()
    s._apply(s.e.set_focus(False))
    assert s.e.state == WAITING and s.e.set_menu(True) == [] and s.e.snapshot().menu


def ff7(n, hold="no"):
    p = build("reduced", "FFVII")
    games.apply(p, games.find("FINAL FANTASY VII Steam Edition"))
    return layout.build(Person([key(c) for c in "IJKLUOPH"][:n], hold, "no"), p, True)


def test_ff7_needs_no_key_for_the_mode():
    p = ff7(8)
    assert p.auto_menu and games.has_menus(p)
    assert [bool(p.key_for(a)) for a in ("cancel", "menu", "menu_mode")] == [True, True, False]
    p = ff7(6)
    assert p.list_items[:2] == ["cancel", "menu"] and p.list_items[-1] == "menu_mode"     # por si falla


def test_who_can_hold_has_no_menu_mode():
    assert "menu_mode" not in ff7(6, "yes").list_items


class FakeGrabber:
    using, frames, closed = "wgc", [], False

    def __init__(self, *a, **k): pass

    def grab(self, use_region=True):
        from types import SimpleNamespace
        return SimpleNamespace(image=self.frames[0])

    def close(self): FakeGrabber.closed = True


def wait(cond):
    end = time.monotonic() + 3
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()


def test_the_watcher_follows_the_screen_and_closes_the_capture(monkeypatch):
    monkeypatch.setattr(menus, "READ_S", 0.01)
    FakeGrabber.frames = [window(field(), 240, 800, 600, 240)]
    w = menus.MenuWatcher(object(), FakeGrabber)
    assert wait(lambda: w.menu is True)
    FakeGrabber.frames = [field()]
    assert wait(lambda: w.menu is False)
    w.stop()
    assert FakeGrabber.closed


def test_other_windows_on_top_are_not_read_as_the_game(monkeypatch):
    monkeypatch.setattr(menus, "READ_S", 0.01)
    monkeypatch.setattr(FakeGrabber, "using", "screen")
    FakeGrabber.frames = [window(field(), 240, 800, 600, 240)]
    w = menus.MenuWatcher(object(), FakeGrabber, in_front=lambda: False)
    time.sleep(0.2)
    w.stop()
    assert w.menu is None


def test_changing_screen_stops_walking_once(monkeypatch):
    """Si no, al salir de una sala se sigue andando y se vuelve a entrar por la misma puerta."""
    monkeypatch.setattr(menus, "READ_S", 0.01)
    FakeGrabber.frames = [field()]
    w = menus.MenuWatcher(object(), FakeGrabber)
    assert wait(lambda: w.menu is False) or w.menu is False
    FakeGrabber.frames = [np.zeros((100, 100, 3), np.uint8)]
    assert wait(lambda: w.fades == 1)
    time.sleep(0.1)
    assert w.fades == 1
    w.stop()
    s = effortless()
    s.tap(UP)
    s._apply(s.e.halt())
    assert s.game == set() and not s.e.snapshot().menu
    s.tap(UP)
    assert s.game                                                             # el siguiente toque vuelve a andar


# ------------------------------------------------------------ correr y huir a toques
SHIFT, CTRL, RUN, FLEE = key("Mayús"), key("Ctrl"), key("R"), key("F")


def runner(**kw):
    s = effortless(template="effortless", **kw)
    s.e.p.actions["run"].chord, s.e.p.actions["run"].toggle = [SHIFT], True
    s.e.p.bindings[RUN] = ["run", ""]
    return s


def test_running_only_holds_the_key_while_walking():
    """Quieto no se mantiene: en los menús de muchos juegos es la misma tecla que cancelar."""
    s = runner()
    s.tap(RUN)
    assert s.game == set() and "run" in s.e.snapshot().toggled
    s.tap(UP)
    assert SHIFT in s.game and len(s.game) == 2
    s.tap(UP)
    assert s.game == set()
    s.tap(DOWN)
    assert s.game == {S_, SHIFT}                                              # se acuerda
    s.tap(RUN)
    assert s.game == {S_}                                                     # deja de correr, sigue andando


def test_starting_to_run_does_not_stop_walking():
    s = runner()
    s.tap(DOWN)
    s.tap(RUN)
    assert s.game == {S_, SHIFT}


def test_running_is_let_go_before_acting_and_in_menus():
    from a11y.onehand.engine import KeyOut
    from tests.test_onehand_engine import MAIN
    s = runner()
    s.tap(RUN)
    s.tap(UP)
    s.log.clear()
    s.tap(MAIN)
    ups = [i for i, o in enumerate(s.log) if o == KeyOut(SHIFT, False)]
    assert ups and ups[0] < next(i for i, o in enumerate(s.log) if o.down)
    s.tap(UP)
    s._apply(s.e.set_menu(True))
    assert s.game == set()
    s.log.clear()
    s.tap(DOWN)
    assert KeyOut(SHIFT, True) not in s.log
    s._apply(s.e.set_menu(False))
    s.tap(DOWN)
    assert s.game == {S_, SHIFT}


def test_who_can_hold_also_runs_only_while_walking():
    s = runner(directions=False, tap_only=False)
    s.tap(RUN)
    s.down(DOWN)
    assert s.game == {S_, SHIFT}
    s._apply(s.e.set_menu(True))
    assert s.game == {S_} and not s.e.snapshot().menu                         # sigue manteniendo como siempre
    s._apply(s.e.set_menu(False))
    s.up(DOWN)
    assert s.game == set()


def test_pausing_lets_go_of_running():
    s = runner()
    s.tap(RUN)
    s.tap(UP)
    s._apply(s.e.set_focus(False))
    assert s.game == set()


def test_fleeing_ends_with_the_battle():
    for end in (lambda e: e.set_menu(False), lambda e: e.halt()):
        s = runner()
        s.e.p.actions["flee"] = type(s.e.p.actions["run"])("Huir", [CTRL, key("E")], True)
        s.e.p.bindings[FLEE] = ["flee", ""]
        s.tap(RUN)
        s._apply(s.e.set_menu(True))
        s.tap(FLEE)
        s.run(3)
        assert s.game == {CTRL, key("E")}
        s._apply(end(s.e))
        assert s.game == set() and s.e.snapshot().toggled == ["run"]


def test_ff7_can_run_and_flee():
    p = ff7(6)
    assert p.actions["run"].toggle and p.actions["flee"].toggle and "run" not in p.absent
    assert p.list_items[:4] == ["cancel", "menu", "run", "flee"]


def test_a_profile_from_before_gets_the_new_actions_and_keeps_the_rest():
    game = games.find("FINAL FANTASY VII Steam Edition")
    p = ff7(6)
    del p.actions["flee"]
    p.actions["run"].chord, p.known_rev = [], 1
    p.absent.append("run")
    p.list_items = ["cancel", "menu", "speed"]                                # quitó cosas a mano
    keys = dict(p.bindings)
    games.apply(p, game)
    assert p.list_items == ["cancel", "menu", "run", "flee", "speed"] and p.bindings == keys
    assert p.actions["run"].chord == [SHIFT] and "run" not in p.absent
    p.list_items.remove("flee")
    games.apply(p, game)
    assert "flee" not in p.list_items                                         # solo se añade una vez
