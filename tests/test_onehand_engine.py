"""Capa 3: motor. El tiempo se da a mano, así que no hace falta ni teclado ni Windows."""
import pytest

from a11y.onehand import Engine, KeyOut, MoveOut, build
from a11y.onehand.actions import Action
from a11y.onehand.keys import key

W, E_, SPACE, ESC, LMB = key("W"), key("E"), key("Espacio"), key("Esc"), "mouse:left"


class Sim:
    """Juego simulado: guarda qué teclas ve pulsadas y cuánto se ha movido la cámara."""

    def __init__(self, profile, **kw):
        self.e, self.t = Engine(profile, **kw), 0.0
        self.game, self.log, self.cam = set(), [], [0, 0]

    def _apply(self, outs):
        for o in outs:
            if isinstance(o, MoveOut):
                self.cam[0] += o.dx
                self.cam[1] += o.dy
            else:
                assert (o.key in self.game) != o.down, f"envío repetido o suelto de más: {o}"
                (self.game.add if o.down else self.game.discard)(o.key)
                self.log.append(o)

    def down(self, k):
        block, outs = self.e.on_key(k, True, self.t)
        self._apply(outs)
        return block

    def up(self, k):
        block, outs = self.e.on_key(k, False, self.t)
        self._apply(outs)
        return block

    def run(self, secs, step=0.005):
        for _ in range(round(secs / step)):
            self.t += step
            self._apply(self.e.tick(self.t))

    def tap(self, k, secs=0.1, after=0.4):
        self.down(k)
        self.run(secs)
        self.up(k)
        self.run(after)


def reduced(single=True, **kw):
    p = build("reduced", "x")
    p.bindings = {key(k): [a, ""] for k, a in zip("ADGJL", ["turn_left", "advance", "turn_right", "interact", "list"])}
    p.single_player, p.turn_px, p.hold_extends, p.repeat_ms = single, 300, False, 300
    for k, v in kw.items():
        setattr(p, k, v)
    return Sim(p)


LEFT, FWD, RIGHT, MAIN, LIST = (key(c) for c in "ADGJL")


# ------------------------------------------------------- movilidad reducida
def test_step_walks_a_bit_and_stops_by_itself():
    s = reduced()
    s.tap(FWD, after=0)
    assert s.game == {W} and s.e.snapshot().walking
    s.run(0.7)
    assert s.game == set() and s.log == [KeyOut(W, True), KeyOut(W, False)]


def test_holding_the_key_does_not_repeat_the_step():
    s = reduced()
    for _ in range(60):                              # repetición automática del teclado
        assert s.down(FWD)
        s.run(0.05)
    assert s.log == [KeyOut(W, True), KeyOut(W, False)]


def test_online_walks_until_another_press():
    s = reduced(single=False)
    s.tap(FWD)
    s.run(5)
    assert s.game == {W}
    s.tap(FWD)
    assert s.game == set()


@pytest.mark.parametrize("k", [LEFT, RIGHT, MAIN, LIST])
def test_any_of_the_five_keys_stops(k):
    s = reduced(single=False)
    s.tap(FWD)
    s.tap(k)
    assert W not in s.game and not s.e.snapshot().walking


def test_turn_without_stopping_is_optional():
    s = reduced(single=False, turn_without_stop=True)
    s.tap(FWD)
    s.tap(RIGHT)
    assert s.game == {W} and s.cam == [300, 0]


def test_turn_is_always_the_same_size():
    s = reduced()
    s.tap(LEFT, secs=0.1)
    assert s.cam == [-300, 0]
    s.tap(LEFT, secs=2)
    assert s.cam == [-600, 0]


def test_brush_and_repeated_touches_are_ignored():
    s = reduced()
    assert s.down(RIGHT)
    s.run(0.04)
    assert s.up(RIGHT)
    s.run(0.5)
    assert s.cam == [0, 0]                           # roce de menos de 80 ms
    s.tap(RIGHT, after=0.1)
    s.tap(RIGHT)                                     # otra vez a los 100 ms: temblor
    assert s.cam == [300, 0]
    s.tap(RIGHT)
    assert s.cam == [600, 0]


def test_list_is_used_with_the_same_keys():
    s = reduced()
    s.e.p.list_items = ["jump", "map", "attack"]
    s.tap(LIST)
    s.tap(RIGHT)
    assert s.e.snapshot().list_index == 1 and s.cam == [0, 0]
    s.tap(LEFT)
    s.tap(LEFT)
    assert s.e.list_items[s.e.list_index] == "close"
    s.tap(RIGHT)
    s.tap(RIGHT)
    s.tap(FWD)
    assert s.log == [KeyOut(key("M"), True), KeyOut(key("M"), False)]
    assert not s.e.list_open
    s.tap(LIST)
    s.tap(MAIN)
    assert not s.e.list_open and len(s.log) == 2


def test_neighbor_keys_can_be_ignored_but_not_the_safe_ones():
    s = reduced(ignore_neighbors=True)
    assert s.down(key("S")) and s.up(key("S"))
    for k in (ESC, key("Windows"), key("Alt")):
        assert not s.down(k)
        assert not s.up(k)
    s.down(key("Alt"))
    assert not s.down(key("Tab"))                    # Alt+Tab
    assert reduced().down(key("S")) is False


# ------------------------------------------------- mantener para seguir (de partida)
def together(single=True, **kw):
    p = build("reduced", "x")
    p.single_player = single
    for k, v in kw.items():
        setattr(p, k, v)
    return Sim(p)


@pytest.mark.parametrize("k,axis,sign", [("A", 0, -1), ("D", 0, 1), ("R", 1, -1), ("F", 1, 1)])
def test_camera_turns_while_held_and_stops_on_release(k, axis, sign):
    s = together()
    s.tap(key(k))
    assert s.cam[axis] == sign * 200 and s.cam[1 - axis] == 0      # un toque: un paso
    s.down(key(k))
    s.run(1.0)
    s.up(key(k))
    there = s.cam[axis]
    assert abs(there) > 1000
    s.run(1)
    assert s.cam[axis] == there and not s.e.busy                   # al soltar no se mueve ni un píxel más


@pytest.mark.parametrize("single", [True, False])
def test_walking_while_held_and_turning_at_the_same_time(single):
    s = together(single)
    s.down(W)
    s.run(2)
    s.tap(key("D"), secs=0.5)
    assert s.game == {W} and s.cam[0] > 200                        # girar no lo para si se mantiene
    s.up(W)
    assert s.game == set()
    s.run(1)
    assert s.log == [KeyOut(W, True), KeyOut(W, False)]


def test_tapping_forward_again_makes_the_step_longer():
    s = together()
    s.tap(W, after=0.2)
    s.tap(W, after=0.2)
    s.run(0.25)
    assert s.game == {W} and len(s.log) == 1
    s.run(0.5)
    assert s.game == set()


def test_short_tap_online_still_walks_until_another_press():
    s = together(single=False)
    s.tap(W)
    s.run(3)
    assert s.game == {W}
    s.tap(W)
    assert s.game == set()


@pytest.mark.parametrize("how", ["focus", "pause", "emergency"])
def test_interrupting_what_is_being_held(how):
    s = together()
    s.down(W)
    s.down(key("D"))
    s.run(1)
    if how == "focus":
        s._apply(s.e.set_focus(False))
    elif how == "pause":
        s.tap(key("F1"))
    else:
        s._apply(s.e.stop())
    cam = list(s.cam)
    s.run(1)
    assert s.game == set() and s.cam == cam
    s.up(W)
    s.up(key("D"))
    assert s.game == set()


def test_back_is_held_and_list_moves_with_forward_and_back():
    s = together()
    s.down(key("S"))
    s.run(1)
    assert s.game == {key("S")}
    s.up(key("S"))
    s.e.p.list_items = ["jump", "map"]
    s.tap(key("Q"))
    s.tap(key("S"))
    assert s.e.list_index == 1
    s.tap(W)
    assert s.e.list_index == 0 and s.game == set()
    s.tap(E_)
    assert s.log[-2:] == [KeyOut(SPACE, True), KeyOut(SPACE, False)] and not s.e.list_open


# ----------------------------------------------------------------- general
def general(**kw):
    p = build("general", "x", kw.pop("hand", "left"), kw.pop("mode", "keyboard"))
    for k, v in kw.items():
        setattr(p, k, v)
    return Sim(p)


def test_moving_mirrors_the_key_and_running_toggles():
    s = general()
    s.down(W)
    s.run(1)
    assert s.game == {W}
    s.tap(key("F"))
    assert s.game == {W, key("Mayús")}
    s.up(W)
    assert s.game == {key("Mayús")}
    s.tap(key("F"))
    assert s.game == set()


def test_second_layer_returns_after_one_action_but_stays_for_the_camera():
    s = general()
    s.tap(SPACE)
    assert s.e.layer == 1
    s.tap(E_)
    assert s.log[0] == KeyOut(key("I"), True) and s.e.layer == 0
    s.tap(SPACE)
    s.tap(key("D"), secs=1)
    assert s.cam[0] == pytest.approx(1275, abs=20) and s.e.layer == 1
    s.tap(key("A"), secs=1)
    assert s.cam[0] == pytest.approx(0, abs=20)
    s.tap(SPACE)
    assert s.e.layer == 0


@pytest.mark.parametrize("how", ["held", "toggled"])
def test_steering_while_walking_forward(how):
    s = general()
    s.down(W) if how == "held" else s.tap(key("G"))
    s.down(key("D"))
    s.run(1)
    assert s.game == {W} and s.cam[0] > 1000 and s.e.layer == 0    # anda y gira a la vez, sin cambiar de capa
    s.up(key("D"))
    there = s.cam[0]
    s.run(0.5)
    assert s.cam[0] == there and s.game == {W}
    s.up(W) if how == "held" else s.tap(key("G"))
    s.down(key("D"))
    s.run(0.2)
    assert s.game == {key("D")} and s.cam[0] == there              # quieto: de lado, como siempre
    s.up(key("D"))
    assert s.game == set()


def test_steering_can_be_turned_off():
    s = general(steer_walking=False)
    s.down(W)
    s.down(key("D"))
    assert s.game == {W, key("D")} and not build("general", "x", "left", "switch").steer_walking


def test_turn_starts_gently():
    s = general()
    s.down(W)
    s.down(key("D"))
    s.run(0.1)
    first = s.cam[0]
    s.run(0.6)
    before = s.cam[0]
    s.run(0.1)
    assert 40 < first < 100 and s.cam[0] - before == pytest.approx(150, abs=10)


def test_layer_can_be_held_instead():
    s = general(layer_mode="hold")
    s.down(SPACE)
    s.tap(E_)
    s.tap(E_)
    assert s.log.count(KeyOut(key("I"), True)) == 2
    s.up(SPACE)
    assert s.e.layer == 0


def test_two_actions_sharing_a_game_key():
    s = general()
    s.tap(key("G"))                                  # seguir andando
    s.down(W)
    s.up(W)
    assert s.game == {W}                             # soltar la W no para lo que sigue andando
    s.tap(key("G"))
    assert s.game == set()


def test_combination_presses_modifiers_first():
    s = general()
    aid = s.e.p.add_custom("Curar", [key("3"), key("Ctrl")])
    s.e.p.assign(key("Q"), aid)
    s.tap(key("Q"))
    c, t = key("Ctrl"), key("3")
    assert s.log == [KeyOut(c, True), KeyOut(t, True), KeyOut(t, False), KeyOut(c, False)]


def test_action_without_key_sends_nothing():
    s = general()
    s.e.p.actions["mount"] = Action("Montura")
    s.e.p.assign(key("Q"), "mount")
    s.tap(key("Q"))
    assert s.log == []


def test_right_button_is_held_while_turning_in_mmo_style():
    s = reduced(turn_method="mouse_right")
    s.down(RIGHT)
    s.run(0.12)
    assert "mouse:right" in s.game
    s.up(RIGHT)
    s.run(0.5)
    assert s.game == set() and s.cam == [300, 0]


def test_game_turn_keys_only_have_fixed_length_in_single_player():
    for single, length in ((True, 0.2), (False, 1.0)):
        s = reduced(single=single, turn_method="keys", min_press_ms=0)
        s.e.p.actions["game_turn_left"].chord = [key("Q")]
        s.down(LEFT)
        s.run(length - 0.05)
        assert s.game == {key("Q")}
        if not single:
            s.up(LEFT)
        s.run(0.1)
        assert s.game == set()


# ------------------------------------------------------------------ grupos
def mmo(**kw):
    p = build("mmo", "x")
    for k, v in kw.items():
        setattr(p, k, v)
    return Sim(p)


@pytest.mark.parametrize("group", range(4))
@pytest.mark.parametrize("slot", range(4))
def test_two_presses_reach_sixteen_abilities_one_at_a_time(group, slot):
    s = mmo()
    s.tap(key("QERF"[group]))
    assert s.log == [] and s.e.snapshot().group == group + 1       # abrir un grupo no envía nada
    s.tap(key("QERF"[slot]))
    chord = s.e.p.actions[f"skill{group * 4 + slot + 1}"].chord
    assert s.log == [KeyOut(k, True) for k in chord] + [KeyOut(k, False) for k in reversed(chord)]
    assert s.e.snapshot().group == 0


def test_moving_with_a_group_open():
    s = mmo()
    s.down(W)
    s.tap(key("E"))
    s.tap(key("D"), secs=0.5)
    assert s.e.group == 2 and s.cam[0] > 200 and s.game == {W}     # ni andar ni girar lo cierran
    s.tap(key("Q"))
    assert s.game == {W} and KeyOut(key("5"), True) in s.log


def test_leaving_a_group_and_empty_slots():
    s = mmo()
    s.tap(key("Q"))
    s.tap(key("G"))
    assert s.e.group == 0 and not s.e.list_open and s.log == []
    s.e.p.groups[0]["items"][1] = ""
    s.tap(key("Q"))
    s.tap(key("E"))
    assert s.log == [] and s.e.group == 1                           # hueco vacío: se puede elegir otra
    s._apply(s.e.set_focus(False))
    assert s.e.group == 0


def test_group_can_stay_open():
    s = mmo(group_keep_open=True)
    s.tap(key("Q"))
    s.tap(key("Q"))
    s.tap(key("E"))
    assert s.log.count(KeyOut(key("1"), True)) == 1 and KeyOut(key("2"), True) in s.log and s.e.group == 1
    s.tap(key("G"))
    assert s.e.group == 0


def test_other_layers_can_use_groups():
    s = mmo()
    s._apply(s.e.perform("group3", s.t))
    s._apply(s.e.perform("group1", s.t))
    s.run(0.2)
    assert s.log == [KeyOut(key("9"), True), KeyOut(key("9"), False)]


# -------------------------------------------------------------- solo ratón
def test_mouse_only_list():
    s = general(mode="mouse")
    s.tap("mouse:middle")
    assert s.e.list_open
    s.down("mouse:wheel_down")
    s.down("mouse:wheel_down")
    assert s.e.list_index == 2
    name = s.e.list_items[2]
    s.tap("mouse:middle")
    assert s.log[0] == KeyOut(s.e.p.actions[name].chord[0], True) and not s.e.list_open
    assert not s.down(LMB)                           # el clic izquierdo es el de siempre
    assert not s.down("mouse:wheel_up")              # con la lista cerrada, la rueda es del juego


def test_holding_middle_button_is_the_emergency_stop():
    s = general(mode="mouse")
    s.tap("mouse:right")
    assert s.game == {W}
    s.down("mouse:middle")
    s.run(2.1)
    assert s.e.state == "stopped" and s.game == set()
    s.up("mouse:middle")
    assert not s.e.list_open


# ------------------------------------------------------ parar siempre suelta
@pytest.mark.parametrize("setup", ["walking", "list", "layer", "paused", "toggled"])
def test_emergency_stop_from_anywhere(setup):
    s = general() if setup in ("layer", "toggled") else reduced(single=False)
    {"walking": lambda: s.tap(FWD), "list": lambda: s.tap(LIST), "layer": lambda: s.tap(SPACE),
     "paused": lambda: s.tap(key("F1")), "toggled": lambda: s.tap(key("F"))}[setup]()
    assert not s.down(ESC)                           # el juego sigue recibiendo Esc
    s.run(1.8)
    assert s.e.state != "stopped"
    s.run(0.3)
    assert s.e.state == "stopped" and s.game == set()
    assert not s.up(ESC)
    s.up(W)
    assert not s.down(W)                             # teclado normal otra vez


def test_short_escape_does_not_stop():
    s = reduced()
    for _ in range(5):
        s.tap(ESC, secs=1.0)
    assert s.e.state == "active"


@pytest.mark.parametrize("how", ["pause", "focus"])
def test_interrupting_while_a_key_is_down(how):
    s = general()
    s.down(W)
    if how == "pause":
        s.tap(key("F1"))
        assert s.e.state == "paused"
    else:
        s._apply(s.e.set_focus(False))
        assert s.e.state == "waiting"
    assert s.game == set()
    assert s.up(W)                                   # el juego no vio «pulsar»: tampoco ve «soltar»
    assert not s.down(W) and not s.up(W)
    if how == "pause":
        s.tap(key("F1"))
    else:
        s._apply(s.e.set_focus(True))
    assert s.e.state == "active" and s.down(W)


def test_paused_stays_paused_after_changing_window():
    s = general()
    s.tap(key("F1"))
    s.e.set_focus(False)
    s.e.set_focus(True)
    assert s.e.state == "paused"


def test_key_pressed_before_starting_is_released_normally():
    s = Sim(build("general", "x"), focused=False)
    assert not s.down(W)
    s.e.set_focus(True)
    assert not s.up(W)


def test_chat_lets_you_write():
    s = general(chat_pause=True)
    enter = key("Intro")
    s.down(W)
    assert not s.down(enter)
    s.up(enter)
    assert s.game == set() and s.up(W)
    assert not s.down(E_) and not s.up(E_)
    s.tap(enter)
    assert s.e.state == "active" and s.down(E_)


def test_hiladia_shortcuts_still_work():
    s = general()
    s.down(key("Ctrl"))
    s.down(key("Alt"))
    assert not s.down(E_)
    assert s.log == []


@pytest.mark.parametrize("template", ["reduced", "general"])
def test_camera_with_the_games_own_keys(template):
    from a11y.onehand import games
    p = build(template, "ff7rebirth_")
    games.apply(p, games.find("ff7rebirth_"))
    s = Sim(p)
    if template == "general":
        s.tap(SPACE)
    left, up = ("A", "R") if template == "reduced" else ("A", "W")
    for k, sent in ((left, "J"), (up, "I")):
        s.down(key(k))
        s.run(1)
        assert s.game == {key(sent)}
        s.up(key(k))
        s.run(0.4)
        assert s.game == set() and s.cam == [0, 0]


def test_other_layers_can_ask_for_actions():
    s = reduced()
    s._apply(s.e.perform("turn_right", s.t))
    s._apply(s.e.perform("jump", s.t))
    s.run(0.5)
    assert s.cam == [300, 0] and s.game == set() and len(s.log) == 2


# ------------------------------------------------ sin esfuerzo: todo a toques
UP, DOWN, LEFT_, MENU = (key(c) for c in "IKHM")
S_, A_ = key("S"), key("A")


def effortless(scan=0, **kw):
    p = build("general", "x")
    p.bindings = {UP: ["move_forward", ""], DOWN: ["move_back", ""], LEFT_: ["move_left", ""], MAIN: ["interact", ""],
                  MENU: ["menu_mode", ""], LIST: ["list", ""]}
    p.directions, p.tap_only, p.scan_ms, p.steer_walking = True, True, scan, False
    for k, v in kw.items():
        setattr(p, k, v)
    return Sim(p)


def test_one_tap_walks_in_a_direction_and_another_stops():
    s = effortless()
    s.tap(UP)
    s.run(5)
    assert s.game == {W} and s.e.snapshot().walking
    s.tap(UP)
    assert s.game == set() and not s.e.snapshot().walking


def test_changing_direction_never_holds_two():
    s = effortless()
    s.tap(UP)
    s.log.clear()
    s.tap(LEFT_)
    assert s.log == [KeyOut(W, False), KeyOut(A_, True)] and s.game == {A_}


def test_another_action_stops_before_acting():
    s = effortless()
    s.tap(UP)
    s.log.clear()
    s.down(MAIN)
    s.run(5)                                         # se queda apretada: sigue siendo un toque
    s.up(MAIN)
    assert s.log == [KeyOut(W, False), KeyOut(E_, True), KeyOut(E_, False)]


def test_menu_mode_moves_once_per_tap():
    s = effortless()
    s.tap(UP)
    s.tap(MENU)                                      # entrar en un combate andando
    assert s.game == set() and s.e.snapshot().menu
    s.log.clear()
    s.down(DOWN)
    s.run(5)
    s.up(DOWN)
    assert s.log == [KeyOut(S_, True), KeyOut(S_, False)]
    s.tap(MENU)
    s.tap(DOWN)
    assert s.game == {S_} and not s.e.snapshot().menu


def test_menu_mode_uses_the_turning_keys_as_arrows():
    s = effortless(bindings={UP: ["advance", ""], LEFT_: ["turn_left", ""], MENU: ["menu_mode", ""]}, advance="auto")
    s.tap(MENU)
    s.log.clear()
    s.tap(UP)
    s.tap(LEFT_)
    assert s.log == [KeyOut(W, True), KeyOut(W, False), KeyOut(A_, True), KeyOut(A_, False)] and s.cam == [0, 0]


def test_going_back_replaces_going_forward():
    s = effortless(bindings={UP: ["advance", ""], DOWN: ["move_back", ""], LEFT_: ["turn_left", ""]}, advance="auto",
                   any_key_stops=False, turn_mode="step")
    s.tap(UP)
    s.tap(LEFT_)
    assert s.game == {W} and s.cam[0] < 0            # girar no detiene
    s.tap(DOWN)
    assert s.game == {S_}
    s.tap(LEFT_)
    assert s.game == {S_}
    s.tap(UP)
    assert s.game == {W}


@pytest.mark.parametrize("how", ["focus", "pause", "stop"])
def test_a_direction_never_stays_pressed(how):
    s = effortless()
    s.tap(UP)
    if how == "focus":
        s._apply(s.e.set_focus(False))
        assert s.game == set()
        s._apply(s.e.set_focus(True))
    elif how == "pause":
        s.tap(s.e.p.pause_key)
        assert s.game == set()
        s.tap(s.e.p.pause_key)
    else:
        s._apply(s.e.stop())
    s.run(1)
    assert s.game == set() and not s.e.snapshot().walking


def test_the_list_moves_by_itself_and_any_key_uses_it():
    s = effortless(scan=1000, list_items=["jump", "interact"])
    s.tap(LIST, after=0)
    assert s.e.busy and s.e.snapshot().list_index == 0
    s.run(1.1)
    assert s.e.snapshot().list_index == 1 and s.log == []
    s.tap(LIST)
    assert s.log == [KeyOut(E_, True), KeyOut(E_, False)] and not s.e.snapshot().list_open
    s.run(5)
    assert len(s.log) == 2 and not s.e.busy


def test_moving_from_the_list():
    s = effortless(scan=1000, list_items=["move_forward"], bindings={LIST: ["list", ""]})
    s.tap(LIST)
    s.tap(LIST)
    assert s.game == {W}
    s.tap(LIST)                                      # abrir la lista ya detiene
    assert s.game == set()
