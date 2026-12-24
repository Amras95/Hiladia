"""Capa 3: qué teclas son cómodas para la persona y cómo se reparten en ellas los controles de un juego."""
import json

import pytest

from a11y.onehand import build, layout, person
from a11y.onehand.actions import Action
from a11y.onehand.keys import ESC, key, label
from a11y.onehand.person import Person, timing
from tests.test_onehand_engine import Sim

KEYS = [key(c) for c in "JKLIUOPH"]


def make(n=5, fixed=False, hold="no", mouse="no", base=None, keys=KEYS):
    return layout.build(Person(keys[:n], hold, mouse), base or build("reduced", "x"), fixed)


def test_numpad_keys_have_a_name():
    for n in [*(f"{d} num." for d in "0123456789"), "+ num.", "- num.", "* num.", "/ num.", ". num."]:
        assert label(key(n)) == n
    assert len({key("8 num."), key("8"), key("Arriba")}) == 3


# ----------------------------------------------------------------- la persona
def test_person_is_saved_and_forgotten(tmp_path):
    p = Person(KEYS[:3], "little", "no", 40, 200)
    person.save(p, tmp_path)
    assert person.load(tmp_path) == p
    person.delete(tmp_path)
    assert person.load(tmp_path) is None and list(tmp_path.iterdir()) == []


def test_a_game_called_persona_does_not_mix_with_the_person(tmp_path):
    from a11y.onehand import ProfileStore
    person.save(Person(KEYS[:1], "no", "no"), tmp_path)
    ProfileStore(tmp_path / "onehand").save(build("reduced", "Persona"))
    assert person.load(tmp_path).keys == KEYS[:1]


def test_person_is_cleaned():
    p = Person([key("J"), key("J"), "mouse:left", ESC, "raro", key("Windows"), *KEYS], "?", None, "x", 99999)
    assert p.keys == KEYS and (p.hold, p.mouse, p.min_press_ms, p.repeat_ms) == ("no", "no", 80, 600)


def test_damaged_and_future_files(tmp_path):
    f = tmp_path / person.FILE
    for bad in ("{", "[]", '{"keys": []}'):
        f.write_text(bad, encoding="utf-8")
        assert person.load(tmp_path) is None and not f.exists() and f.with_suffix(".json.bak").exists()
    f.write_text(json.dumps({"keys": KEYS, "version": 99}), encoding="utf-8")
    assert person.load(tmp_path) is None and f.exists()


def test_timing():
    assert timing([]) == timing([(0, 0.1)]) == (80, 300)
    assert timing([(0, 0.1), (0.5, 0.7), (1.5, 1.6)]) == (50, 200)
    assert timing([(0, 1), (5, 6)]) == (80, 600)     # toques largos y lentos: no se pide más
    assert timing([(0, 0.02), (0.05, 0.07)]) == (10, 150)


# ----------------------------------------------------------------- el reparto
@pytest.mark.parametrize("n", range(1, 9))
@pytest.mark.parametrize("fixed", [False, True])
@pytest.mark.parametrize("mouse", ["no", "yes"])
def test_nothing_is_lost(n, fixed, mouse):
    p = make(n, fixed, mouse=mouse)
    on_keys = [a for a, _ in p.bindings.values()]
    assert list(p.bindings) == KEYS[:n] and len(set(on_keys)) == n and "list" in on_keys
    everything = {*on_keys, *p.list_items}
    assert everything >= set(layout.FIXED if fixed else layout.FREE)
    assert not set(on_keys) & set(p.list_items)
    if not fixed:
        assert {"look_up", "look_down", "menu_mode"} <= set(p.list_items)
    assert (p.scan_ms > 0) == (n < 3)
    p.validate()
    assert len(p.bindings) == n


@pytest.mark.parametrize("fixed", [False, True])
@pytest.mark.parametrize("hold", ["no", "little"])
def test_holding_a_key_is_the_same_as_tapping_it(fixed, hold):
    for k in KEYS:
        got = []
        for secs in (0.2, 5):
            s = Sim(make(8, fixed, hold))
            s.tap(k, secs, after=0)
            s.run(6 - secs)
            got.append((s.log, s.cam, s.game))
        assert got[0] == got[1], label(k)


def test_one_key_is_enough_to_walk_and_stop():
    s = Sim(make(1))
    s.tap(KEYS[0])
    s.tap(KEYS[0])
    assert s.game == {key("W")}
    s.tap(KEYS[0])
    assert s.game == set()


def test_reserved_keys_do_not_clash():
    p = make(2, keys=[key("F1"), key("F12")])
    assert len(p.bindings) == 2 and p.pause_key == key("F11")
    base = build("reduced", "x")
    base.emergency_key = KEYS[0]
    assert make(2, base=base).emergency_key == ESC and len(make(2, base=base).bindings) == 2


def test_game_keys_survive_and_camera_can_change():
    base = build("reduced", "x")
    base.actions["move_forward"] = Action("Arriba", [key("8 num.")])
    base.risk_accepted, base.route, base.turn_method = True, "remap", "keys"
    fixed = make(5, True, base=base)
    free = make(5, False, base=fixed)
    assert free.actions["move_forward"].chord == [key("8 num.")]
    assert free.risk_accepted and free.route == "remap" and free.turn_method == "keys" and free.template == "effortless"
    assert not {"advance", "turn_left"} & {*fixed.list_items, *(a for a, _ in fixed.bindings.values())}
    assert set(free.list_items) - {"cancel"} == set(make(5, False, base=base).list_items)


def test_mmo_skills_go_to_the_list():
    assert {f"skill{n}" for n in range(1, 17)} <= set(make(5, base=build("mmo", "x")).list_items)


# ------------------------------------------- las direcciones van donde la mano las espera
def keys_of(names):
    return [key(c) for c in names.split()]


def where(p):
    return {a: label(k) for k, (a, _) in p.bindings.items()}


@pytest.mark.parametrize("names,up,left,down,right", [
    ("A W S D Q E Z X", "W", "A", "S", "D"), ("J K L I U O", "I", "J", "K", "L"),
    ("Abajo Arriba Derecha Izquierda Intro Ctrl", "Arriba", "Izquierda", "Abajo", "Derecha"),
    ("6 4 8 2 1 3".replace(" ", " num. ") + " num.", None, None, None, None)])
def test_directions_follow_the_shape_of_the_keys(names, up, left, down, right):
    if up is None:
        ks = [key(f"{d} num.") for d in "648213"]
        up, left, down, right = "8 num.", "4 num.", "2 num.", "6 num."
    else:
        ks = keys_of(names)
    w = where(make(len(ks), True, keys=ks))
    assert (w["move_forward"], w["move_left"], w["move_back"], w["move_right"]) == (up, left, down, right)
    w = where(make(len(ks), False, keys=ks))
    assert (w["advance"], w["turn_left"], w["turn_right"]) == (up, left, right)


def test_three_keys_in_a_row_and_loose_keys():
    w = where(make(5, keys=keys_of("L K J M P")))
    assert (w["turn_left"], w["advance"], w["turn_right"]) == ("J", "K", "L")
    w = where(make(5, keys=keys_of("G P Z T 5")))
    assert (w["turn_left"], w["turn_right"]) == ("Z", "P")


def test_five_keys_walk_everywhere_and_the_list_key_uses_the_list():
    p = make(5, True, keys=keys_of("W A S D E"))
    assert set(where(p)) == {"move_forward", "move_left", "move_back", "move_right", "list"}
    assert p.list_items[0] == "interact"
    s = Sim(p)
    s.tap(key("E"), after=0.7)
    s.tap(key("E"), after=0.7)
    assert [o.key for o in s.log] == [key("E")] * 2


def test_who_can_hold_walks_as_usual_without_a_menu_mode():
    p = make(8, True, hold="yes", keys=keys_of("A W S D Q E Z X"))
    assert "menu_mode" not in {*where(p), *p.list_items}
    s = Sim(p)
    s.down(key("W"))
    s.run(3)
    assert s.game == {key("W")}
    s.up(key("W"))
    s.run(1)
    assert s.game == set()


def test_actions_the_game_does_not_have():
    base = build("reduced", "x")
    base.absent = ["cancel", "run", "crouch"]
    p = make(8, True, base=base)
    assert not {"cancel", "run", "crouch"} & {*where(p), *p.list_items} and len(p.bindings) == 8


def test_directions_go_to_the_most_comfortable_arrows():
    p = make(8, True)                                    # también cabrían en U, H, J, K
    assert [p.key_for(a) for a in ("move_forward", "move_left", "move_back", "move_right")] == [key(c) for c in "IJKL"]
