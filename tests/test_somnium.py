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


def test_sentence_read_with_and_without_noisy_colours_still_gets_translated(tmp_path):
    """Una lectura ve "{am I}" de color y la siguiente no: antes la versión elegida nunca llegaba a "estable" y
    se quedaba sin traducir para siempre."""
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.translate import TranslationCache, TranslationService
    from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator, line, noise

    a, b = "Where {am I} right now?", "Where am I right now?"
    ocr = FakeOcr([[line(t, 10, 10)] for t in (a, b, b, a, b, b)])
    p = TranslationPipeline(FakeGrabber([noise(i) for i in range(6)]), ocr,
                            TranslationService(FakeTranslator(), TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=2))
    results = [p.step() for _ in range(6)]
    assert results[-1].items[0].translation is not None
    keys = {r.items[0].key for r in results[2:]}
    assert len(keys) == 1   # siempre la misma clave: la traducción no cambia sin parar


def test_hint_bar_is_split_into_actions_and_key_names_are_not_translated():
    import numpy as np
    from a11y.layers.translation import is_key_name, split_hint_row

    img = np.zeros((1080, 1920, 3), np.uint8)
    row = OcrLine("Controls AlW Move Cursor O / -- Move Camera Space Check", 100, 990, 700, 40)
    assert [p.text for p in split_hint_row(img, row)] == ["Controls", "Move Cursor", "Move Camera", "Check"]
    assert [p.text for p in split_hint_row(img, OcrLine("SpaceCheck", 800, 990, 140, 30))] == ["Check"]
    for keep in ("A Strange Tale", "HP 120/120", "Where am I...?", "Converge Chapter 0", "You can freely move the"):
        assert [p.text for p in split_hint_row(img, OcrLine(keep, 0, 0, 400, 30))] == [keep]
    assert is_key_name("Space") and is_key_name("[Esc]") and not is_key_name("Check")


def test_conversation_log_entries_are_not_merged():
    names = [OcrLine("Host", 289, 33, 78, 33), OcrLine("Boss", 292, 107, 73, 33), OcrLine("Boss", 292, 144, 73, 33)]
    texts = [OcrLine("All right, let's keep going! Next question!", 430, 33, 700, 36),
             OcrLine("In Indian mythology, what is the name of the", 430, 70, 700, 36),
             OcrLine("Just press the button already....", 430, 107, 600, 36),
             OcrLine("You see that button on the table, right?", 430, 144, 650, 36)]
    out = sorted(p.text for p in group_lines(names + texts))
    assert out == sorted(["Host", "Boss", "Boss",
                          "All right, let's keep going! Next question! In Indian mythology, what is the name of the",
                          "Just press the button already....", "You see that button on the table, right?"])


def test_words_glued_by_the_ocr_are_split_but_names_are_not():
    from a11y.ocr.grouping import fix_glued_words

    assert fix_glued_words("Just pressthe button already.") == "Just press the button already."
    assert fix_glued_words("OptionsandLook") == "Options and Look"
    for keep in ("Kaname Date", "Somnium", "Ryuki", "Investigation", "THE SOMNIUM FILES nirvanA Initiative"):
        assert fix_glued_words(keep) == keep


def test_a_finished_sentence_is_not_taken_for_the_start_of_a_longer_remembered_one(tmp_path):
    from a11y.layers.memory import LineMemory
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.translate import TranslationCache, TranslationService
    from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator, line, noise

    merged = "Where am I...? What? You're joking, right? What are you talking about?"
    cache = TranslationCache(tmp_path / "c.sqlite")
    svc = TranslationService(FakeTranslator(), cache, "en", "es")
    svc.translate([merged])
    p = TranslationPipeline(FakeGrabber([noise(i) for i in range(3)]), FakeOcr([[line("Where am I...?", 10, 10)]] * 3),
                            svc, TranslationConfig(ignore_dimmed=False, stability_passes=2))
    p._memory = LineMemory([merged])
    res = [p.step() for _ in range(3)][-1]
    assert res.items[0].translation == "[es] Where am I...?"


def test_tutorial_buttons_read_the_same_every_time():
    from a11y.layers.translation import tidy_symbols

    for raw in ("12/3?X?SkipPage", "13/3+SkipPage", "12/3ESkipPage"):
        assert fix_glued(tidy_symbols(raw)).endswith("Skip Page")
    assert tidy_symbols("+Expand") == "Expand" and tidy_symbols("Is it 3/4?") == "Is it 3/4?"
    assert fix_glued(tidy_symbols("AStrange Tale")) == "A Strange Tale"


def fix_glued(t):
    from a11y.ocr.grouping import fix_glued_words

    return fix_glued_words(t)


def test_the_same_button_twice_on_screen_gets_two_keys():
    from a11y.layers.translation import DUP, TranslatedItem, _unique_keys

    items = [TranslatedItem("Story", "Story", "Historia", (373, 616, 78, 45)),
             TranslatedItem("Story", "Story", "Historia", (373, 318, 78, 43))]
    _unique_keys(items)
    assert sorted(i.key for i in items) == ["Story", f"Story{DUP}2"]
    assert next(i for i in items if i.rect[1] == 318).key == "Story"     # el de arriba conserva la suya


def test_highlighted_word_in_the_middle_does_not_split_the_sentence():
    white, yellow = (230, 230, 230), (240, 200, 40)
    lines = [OcrLine("By choosing", 1345, 450, 150, 30, 0.9, DARK, white),
             OcrLine("«Look» , you can observe that person.", 1520, 450, 420, 30, 0.9, DARK, yellow)]
    assert [p.text for p in group_lines(lines)] == ["By choosing «Look» , you can observe that person."]
