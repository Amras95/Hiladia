"""Capa 3: teclas, perfiles, plantillas, guía y antitrampas."""
import json

import pytest

from a11y.onehand import Profile, ProfileStore, anticheat, build, keys, valid_chord
from a11y.onehand.guide import guide_rows
from a11y.onehand.keys import key
from a11y.onehand.templates import MODES, REDUCED_ROLES


@pytest.mark.parametrize("hand", ["left", "right"])
@pytest.mark.parametrize("mode", list(MODES))
def test_general_template_is_complete(hand, mode):
    p = build("general", "x", hand, mode)
    acts = [a for pair in p.bindings.values() for a in pair if a]
    assert all(p.known(a) for a in acts)
    assert all(p.assignable(k) for k in p.bindings)
    first = [b[0] for b in p.bindings.values() if b[0]]
    assert len(first) == len(set(first))
    assert "list" in acts and p.list_items
    if mode != "mouse":
        assert {"move_forward", "attack", "interact", "jump", "layer"} <= set(first)


def test_reduced_template_for_the_right_hand():
    p, left = build("reduced", "x", "right"), build("reduced", "x")
    assert [p.key_for(a) for a in ("advance", "turn_left", "move_back", "turn_right")] == [key(c) for c in "IJKL"]
    assert [b[0] for b in p.bindings.values()] == REDUCED_ROLES and not set(p.bindings) & set(left.bindings)
    assert p.pause_key == key("F12") and all(any(keys.adjacent(a, b) for b in p.bindings) for a in p.bindings)


def test_reduced_template_is_under_one_hand():
    p = build("reduced", "x")
    assert [b[0] for b in p.bindings.values()] == REDUCED_ROLES
    ks = list(p.bindings)
    assert all(any(keys.adjacent(a, b) for b in ks) for a in ks)
    assert p.key_for("advance") == key("W") and p.key_for("move_back") == key("S")
    assert not p.walks_by_steps                      # sin marcar «de un jugador», nada de tramos
    p.single_player = True
    assert p.walks_by_steps


def test_chord_is_one_key_with_modifiers():
    assert valid_chord([key("Ctrl"), key("3")])
    assert valid_chord([key("Mayús")])
    assert not valid_chord([key("1"), key("2")])     # dos acciones en una pulsación
    assert not valid_chord([key("Ctrl"), "mouse:wheel_up"])
    assert not valid_chord(["k999", key("1")])
    p = Profile()
    with pytest.raises(ValueError):
        p.add_custom("Todo", [key("1"), key("2")])
    aid = p.add_custom("Curar", [key("3"), key("Ctrl")])
    assert p.actions[aid].chord == [key("Ctrl"), key("3")]


def test_assign_moves_action_and_protects_reserved_keys():
    p = build("reduced", "x")
    p.assign(key("P"), "advance")
    assert p.key_for("advance") == key("P") and key("W") not in p.bindings
    for reserved in ("Esc", "F1", "Windows"):
        with pytest.raises(ValueError):
            p.assign(key(reserved), "jump")


def test_store_roundtrip_and_bad_files(tmp_path):
    st = ProfileStore(tmp_path)
    p = build("reduced", "Un: juego?")
    aid = p.add_custom("Curar", [key("Ctrl"), key("3")])
    p.assign(key("P"), aid)
    st.save(p)
    q = st.load("Un: juego?")
    assert q == p
    path = st.path("Un: juego?")
    path.write_text("{roto", encoding="utf-8")
    assert st.load("Un: juego?") is None
    assert path.with_suffix(".json.bak").exists()
    assert st.load("otro") is None


def test_hand_edited_profile_is_cleaned(tmp_path):
    st = ProfileStore(tmp_path)
    tmp_path.joinpath("g.json").write_text(json.dumps({
        "bindings": {"k001": ["jump", ""], "k01e": ["no existe", "jump"], "basura": ["jump"], "k020": "x"},
        "actions": {"seq": {"name": "Secuencia", "chord": [key("1"), key("2")]}},
        "step_ms": 999999, "repeat_ms": "mucho", "route": "hack", "single_player": "sí",
        "emergency_key": "mouse:left", "desconocido": 1}), encoding="utf-8")
    p = st.load("g")
    assert p.bindings == {"k01e": ["", "jump"]}
    assert p.actions["seq"].chord == []
    assert (p.step_ms, p.repeat_ms, p.route, p.single_player) == (3000, 0, "guide", False)
    assert p.emergency_key == key("Esc")


def test_guide_lists_direct_keys_and_what_does_not_fit():
    p = build("general", "x")
    p.guide_done = ["jump"]
    rows = {r.action: r for r in guide_rows(p)}
    assert rows["jump"].key == "R" and rows["jump"].done
    assert rows["inventory"].key == ""               # solo cabe en la segunda capa
    assert "layer" not in rows and "list" not in rows


@pytest.mark.parametrize("hand", ["left", "right"])
def test_mmo_template_is_complete(hand, tmp_path):
    p = build("mmo", "x", hand)
    assert len(p.bindings) == 12 and all(p.known(a[0]) and p.assignable(k) for k, a in p.bindings.items())
    skills = [a for g in p.groups for a in g["items"]]
    chords = [tuple(p.actions[a].chord) for a in skills]
    assert len(set(chords)) == 16 and all(valid_chord(list(c)) for c in chords)
    st = ProfileStore(tmp_path)
    st.save(p)
    assert st.load("x") == p


def test_damaged_groups_are_completed():
    p = build("mmo", "x")
    p.groups = [{"name": "", "items": ["skill1", "group2", 7]}, "roto"]
    p.validate()
    assert len(p.groups) == 4 and p.groups[0] == {"name": "Grupo 1", "items": ["skill1", "", "", ""]}
    p.groups = []
    p.validate()
    assert not p.key_for("group1")                    # sin grupos, sus teclas no hacen nada


def test_mmo_guide_gives_the_first_group_direct_keys():
    rows = {r.action: r for r in guide_rows(build("mmo", "x"))}
    assert [rows[f"skill{n}"].key for n in range(1, 6)] == ["Q", "E", "R", "F", ""] and "group1" not in rows


def test_known_game_keys_are_put_once_and_respect_changes():
    from a11y.onehand import games
    g = games.find("ff7rebirth_", "")
    assert g is games.find("x", "FINAL FANTASY VII REBIRTH  ") and games.find("ff7remake_", "FINAL FANTASY VII REMAKE") is None
    p = build("general", "ff7rebirth_")
    p.actions["map"].chord = [key("N")]
    assert games.apply(p, g)
    assert p.actions["interact"].chord == [key("F")] and p.actions["map"].chord == [key("N")]
    p.actions["interact"].chord = [key("E")]         # a partir de aquí manda quien juega, aunque vuelva a la de siempre
    assert not games.apply(p, g) and p.actions["interact"].chord == [key("E")]
    for known in games.KNOWN:
        assert all(valid_chord([key(x) for x in k.split("+")]) for _n, k, _t in known.actions.values())
        assert all(a in known.actions or a in p.actions for a in known.extra_list)


def test_anticheat_names():
    assert anticheat.match_names(["EasyAntiCheat_EOS.exe", "BEService.exe", "vgc.exe"]) == [
        "BattlEye", "Easy Anti-Cheat", "Vanguard"]
    assert anticheat.match_names(["vgtray.exe", "UnityPlayer.dll", "chrome.exe"]) == []


def test_anticheat_folder(tmp_path):
    exe = tmp_path / "steamapps" / "common" / "Juego" / "Game" / "Binaries" / "Win64" / "g.exe"
    exe.parent.mkdir(parents=True)
    root = anticheat.game_root(str(exe))
    assert root.name == "Juego"
    assert anticheat.scan_folder(root) == []
    (root / "EasyAntiCheat").mkdir()
    assert anticheat.scan_folder(root) == ["Easy Anti-Cheat"]
    assert anticheat.scan_folder(tmp_path / "no_existe") is None
