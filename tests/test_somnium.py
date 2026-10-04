"""Casos reales de AI: The Somnium Files – nirvanA Initiative: textos distintos que salían fusionados en uno y
la misma frase guardada dos veces en la memoria de cinemáticas."""
from __future__ import annotations

from a11y.layers.cutscene import CutsceneMemory, Shot, shot_id
from a11y.ocr import OcrLine, group_lines
from a11y.ocr.grouping import new_sentence

DARK, LIGHT = (20, 20, 24), (230, 230, 230)


def test_options_and_logo_side_by_side_are_not_one_sentence():
    assert new_sentence("This show...", "Look")
    assert new_sentence("Can I hear the question again?", "BIE-TV")
    assert not new_sentence("...And that's pretty much how things", "went down.")
    assert not new_sentence("Pulsa", "Q para recordar")
    lines = [OcrLine("Can I hear the question again?", 408, 30, 420, 34, 0.9, DARK, LIGHT),
             OcrLine("BIE-TV", 860, 22, 120, 46, 0.9, DARK, LIGHT)]
    assert sorted(p.text for p in group_lines(lines)) == ["BIE-TV", "Can I hear the question again?"]


def test_small_notification_text_is_not_glued_to_the_big_line_next_to_it():
    lines = [OcrLine("©Spike Chunsoft Co., Ltd. All Rights Reserved.", 1174, 988, 460, 34, 0.9, DARK, LIGHT),
             OcrLine("Accede a las características de", 1650, 996, 230, 14, 0.9, DARK, LIGHT)]
    assert len(group_lines(lines)) == 2


def _shot(key, rect):
    return Shot(key, rect, (0, 0, 1920, 1080), seen=1, last=1.0)


def test_same_sentence_with_noisy_highlights_is_kept_once(tmp_path):
    mem = CutsceneMemory(tmp_path, "somnium")
    a, b = "Are you or are you not familiar with it?", "Are you or are you not familiar {with} it?"
    for k in (a, b):
        mem.shots[shot_id(k)] = _shot(k, (493, 915, 640, 43))
    mem.consolidate()
    assert [s.key for s in mem.shots.values()] == [a]   # la de menos marcas (las otras son ruido del fondo)


def test_second_line_alone_is_absorbed_by_the_whole_sentence(tmp_path):
    mem = CutsceneMemory(tmp_path, "somnium")
    whole = "The one who resolved the New Cyclops Serial Killings was Kaname Date of ABIS.."
    part = "Kaname Date of ABIS.."
    mem.shots[shot_id(whole)] = _shot(whole, (496, 897, 969, 76))
    mem.shots[shot_id(part)] = _shot(part, (496, 936, 378, 37))
    mem.runs = [[shot_id("x" * 20), shot_id(part)]]
    mem.shots[shot_id("x" * 20)] = _shot("x" * 20, (10, 10, 300, 40))
    mem.consolidate()
    assert part not in {s.key for s in mem.shots.values()}
    assert mem.runs == [[shot_id("x" * 20), shot_id(whole)]]
