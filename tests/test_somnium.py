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


def test_book_spines_are_vertical_text_translated_in_their_direction(tmp_path):
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline, is_vertical
    from a11y.translate import TranslationCache, TranslationService
    from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator, noise

    assert is_vertical(OcrLine("Persons [Present]", 819, 313, 54, 357))
    assert not is_vertical(OcrLine("Appendix", 219, 76, 181, 48)) and not is_vertical(OcrLine("I", 0, 0, 10, 40))
    spines = [OcrLine("Appendix", 300, 100, 30, 160, 0.95), OcrLine("Trivia", 340, 100, 30, 100, 0.95),
              OcrLine("Choose a file to read.", 100, 500, 400, 30, 0.95)]
    p = TranslationPipeline(FakeGrabber([noise(1), noise(2)]), FakeOcr([spines, spines]),
                            TranslationService(FakeTranslator(), TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1))
    res = [p.step() for _ in range(2)][-1]
    by = {it.key: it for it in res.items}
    assert set(by) == {"Appendix", "Trivia", "Choose a file to read."}      # dos lomos: dos textos, no uno
    assert by["Appendix"].translation == "[es] Appendix"                  # se traduce (no es un "logotipo")
    assert by["Appendix"].style.angle == 90 and by["Appendix"].style.rot_size == (160, 30)


def test_each_copy_keeps_its_key_even_if_one_read_misses_the_other():
    from a11y.layers.translation import DUP, TranslatedItem, _unique_keys

    slots = {}
    top, low = (1446, 316, 126, 40), (1450, 624, 118, 30)
    a = [TranslatedItem("Standard", "Standard", "Estándar", top), TranslatedItem("Standard", "Standard", "Estándar", low)]
    _unique_keys(a, slots)
    assert {i.rect: i.key for i in a} == {top: "Standard", low: f"Standard{DUP}2"}
    b = [TranslatedItem("Standard", "Standard", "Estándar", low)]        # esta vez el OCR no vio la de arriba
    _unique_keys(b, slots)
    assert b[0].key == f"Standard{DUP}2"                                 # la de abajo sigue siendo la suya


def test_giant_background_words_are_not_translated(tmp_path):
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.translate import TranslationCache, TranslationService
    from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator, noise

    import numpy as np

    big = np.random.default_rng(3).integers(0, 255, (1080, 1920, 3), dtype=np.uint8)
    lines = [OcrLine("Investigation Squad", 100, 200, 900, 140, 0.95), OcrLine("Language", 800, 600, 160, 34, 0.95)]
    from tests.test_core import FakeGrabber as G

    p = TranslationPipeline(G([big, big.copy()]), FakeOcr([lines, lines]),
                            TranslationService(FakeTranslator(), TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1, max_ocr_side=4000))
    res = [p.step() for _ in range(2)][-1]
    by = {it.key: it.translation for it in res.items}
    assert by["Investigation Squad"] == "Investigation Squad"   # enorme: no se traduce
    assert by["Language"] == "[es] Language"


def test_translation_goes_at_once_when_its_place_changes_completely(tmp_path):
    import numpy as np

    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.translate import TranslationCache, TranslationService
    from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator

    menu = np.full((360, 640, 3), 30, np.uint8)
    other = np.full((360, 640, 3), 220, np.uint8)
    ocr = FakeOcr([[OcrLine("OPTIONS", 300, 100, 120, 30, 0.95)], []])
    p = TranslationPipeline(FakeGrabber([menu, other]), ocr,
                            TranslationService(FakeTranslator(), TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1))
    r = [p.step() for _ in range(2)]
    assert r[0].items and r[0].items[0].translation
    assert "OPTIONS" in r[1].drop          # otra pantalla: fuera ya, sin esperar


def test_numbers_are_kept_six_years_ago():
    import numpy as np

    from a11y.layers.translation import split_hint_row

    img = np.zeros((1080, 1920, 3), np.uint8)
    for t in ("Persons [6 Years Ago]", "6 Years Ago", "Chapter 0"):
        assert [p.text for p in split_hint_row(img, OcrLine(t, 100, 100, 400, 40))] == [t]
    # pero la flecha de un icono leída como "-1-" sigue sin ser texto
    assert [p.text for p in split_hint_row(img, OcrLine("-1- Move Camera Space Check", 100, 990, 600, 40))] == \
        ["Move Camera", "Check"]


def test_pipeline_keeps_the_number_of_6_years_ago(tmp_path):
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.translate import TranslationCache, TranslationService
    from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator, line, noise

    p = TranslationPipeline(FakeGrabber([noise(1)]), FakeOcr([[line("6 Years Ago", 10, 10, 220, 30)]]),
                            TranslationService(FakeTranslator(), TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1))
    assert p.step().items[0].key == "6 Years Ago"


def test_page_counter_is_not_a_date():
    import numpy as np

    from a11y.layers.translation import split_hint_row
    from a11y.translate.service import implausible

    img = np.zeros((1080, 1920, 3), np.uint8)
    assert [p.text for p in split_hint_row(img, OcrLine("3/12? Skip Page", 1340, 420, 320, 30))] == ["Skip Page"]
    assert implausible("3/12? Skip Page", "3 de diciembre: Saltar página")
    assert not implausible("Meet me on 3/12 at the station, please.", "Nos vemos el 3 de diciembre en la estación.")
    assert implausible("Inspecting people and objects will progress the story.",
                       "Inspecting (los personajes y los objetos hacen avanzar la historia).")


def test_second_line_starting_with_a_highlighted_term_stays_in_the_sentence():
    white, yellow = (230, 230, 230), (240, 200, 40)
    lines = [OcrLine("If you want to exit the game, you can go back to the title screen from", 660, 540, 900, 34,
                     0.9, DARK, white),
             OcrLine("«TOP MENU» located on the bottom left.", 680, 578, 520, 34, 0.9, DARK, yellow)]
    assert len(group_lines(lines)) == 1


def test_garbled_ocr_readings_do_not_poison_the_book(tmp_path):
    from a11y.translate.book import TranslationBook

    book = TranslationBook(tmp_path, "g")
    assert not book.add("Inspecting people and pbjects win)progresstory", "Los Inspecting y los pbjects ganan")
    book.add("Inspecting people and objects will progress the story.", "Examinar a personas y objetos hace avanzar.")
    assert book.lookup("Inspecting people and objects will progress the story.").tgt.startswith("Examinar")


def test_key_letter_before_an_option_is_not_translated():
    from a11y.layers.translation import tidy_symbols

    assert tidy_symbols("D wWhat was the question again...?") == "What was the question again...?"
    assert tidy_symbols("X marks the spot.") == "X marks the spot."


def test_counter_and_key_letter_are_left_out_of_the_translation(tmp_path):
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.translate import TranslationCache, TranslationService
    from tests.test_core import FakeGrabber, FakeOcr, FakeTranslator, noise

    lines = [OcrLine("3/12? Skip Page", 100, 100, 300, 30, 0.95),
             OcrLine("{D} What was the question again...?", 100, 300, 480, 34, 0.95)]
    p = TranslationPipeline(FakeGrabber([noise(1)]), FakeOcr([lines]),
                            TranslationService(FakeTranslator(), TranslationCache(tmp_path / "c.sqlite"), "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1))
    keys = {it.key: it for it in p.step().items}
    assert "Skip Page" in keys and keys["Skip Page"].rect[0] > 200       # el contador se queda fuera del parche
    assert "What was the question again...?" in keys


def test_translation_of_a_broken_reading_is_rejected():
    from a11y.translate.service import implausible

    assert implausible("Inspecting people and objects will progress the story.",
                       "Los Inspecting y los pbjects ganan)progresstory.")
    assert not implausible("Inspecting people and objects will progress the story.",
                           "Al examinar a personas y objetos, la historia avanza.")
