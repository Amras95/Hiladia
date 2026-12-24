"""Fallos vistos en una partida grabada (Ace Attorney): fecha de otra escena, frases a medio traducir y avisos de Steam."""
from __future__ import annotations

import time

import numpy as np

from a11y.config import TranslationConfig
from a11y.layers.cutscene import CutsceneMemory
from a11y.layers.memory import LineMemory
from a11y.layers.notifications import is_notification
from a11y.layers.translation import TextStyle, TranslationPipeline
from a11y.translate import TranslationService, Translator
from tests.test_cutscenes import H, W, Watch, item, scene, small

FR = (0, 0, W, H)
ONE, MID, TWO = "The night was long and nobody slept.", "What other choice do I have?", "The night was dark when the shot rang."
END = "Then the lights went out."


class Echo(Translator):
    name = "echo"

    def translate_many(self, texts, src, tgt):
        return [f"ES {t}" for t in texts]


def _memory(tmp_path, lines):
    mem, watch, t = CutsceneMemory(tmp_path, "juego"), Watch(), 100.0
    for ln in lines:
        mem.observe([item(ln, t)], small(scene(ln)), FR, t + 0.5, watch)
        t += 4
    mem.close()
    return CutsceneMemory(tmp_path, "juego")


def test_another_line_that_starts_the_same_is_not_taken_for_the_remembered_one(tmp_path):
    mem = _memory(tmp_path, [ONE, MID, END])
    assert [h.key for h in mem.watch(small(scene(ONE, 0.6)), FR, 10.0)] == [ONE]      # la suya, a medio escribir: sí
    mem = _memory(tmp_path, [ONE, MID, END])
    assert mem.watch(small(scene(TWO)), FR, 10.0) == []                              # empieza igual, pero sigue distinto


def test_a_line_that_already_went_by_does_not_come_back_by_its_first_letters(tmp_path):
    mem = _memory(tmp_path, [ONE, MID, END])
    mem.watch(small(scene(ONE)), FR, 10.0)
    mem.watch(small(scene(MID)), FR, 14.0)
    assert ONE not in [h.key for h in mem.watch(small(scene(TWO, 0.37)), FR, 25.0)]   # solo se ve «The night was »


def _pipeline():
    service = TranslationService(Echo(), None, "en", "es")
    service.defer_fast = True
    p = TranslationPipeline(None, None, service, TranslationConfig())
    p._dialog_boxes = [(50, 420, 700, 60)]
    return p


def test_a_dialogue_line_is_not_translated_while_letters_keep_coming():
    p, now = _pipeline(), time.monotonic()
    rect = (56, 426, 300, 40)

    def typing(text, at):
        det = [(text, rect, TextStyle((0, 0, 0), (255, 255, 255), 30))]
        p._track_growth([text], det, at)
        return bool(p._still_typing([text], det, at))

    assert typing("Hmph. You've got", now)
    assert typing("Hmph. You've got some nerve", now + 0.3)
    assert typing("Hmph. You've got some nerve", now + 0.5)
    assert not typing("Hmph. You've got some nerve", now + 0.8)        # ya no crece


def test_a_background_that_never_stops_does_not_hold_the_line_forever():
    p, now = _pipeline(), time.monotonic()
    p._dialog_quiet = lambda rect, t: 0.0
    det = [("Is that a threat", (56, 426, 300, 40), None)]
    p._track_growth([det[0][0]], det, now)
    assert p._still_typing([det[0][0]], det, now + 0.5)
    assert p._still_typing([det[0][0]], det, now + 1.5) and p._recheck      # antes de rendirse, se lee otra vez
    p._last_ocr = now + 1.6
    assert not p._still_typing([det[0][0]], det, now + 1.7)


def test_a_known_line_read_in_two_pieces_is_put_back_together():
    p = _pipeline()
    p._memory = LineMemory(["My name is Miles Edgeworth."])
    st = TextStyle((0, 0, 0), (255, 255, 255), 30)
    out = p._rejoin_known([("My name", (60, 430, 120, 34), st), ("Miles Edgeworth.", (225, 430, 230, 34), st)])
    assert [(t, r) for t, r, _ in out] == [("My name is Miles Edgeworth.", (60, 430, 395, 34))]
    far = [("My name", (60, 430, 120, 34), st), ("Miles Edgeworth.", (600, 100, 230, 34), st)]
    assert p._rejoin_known(far) == far


def test_a_steam_notice_never_becomes_a_cutscene_line(tmp_path):
    fr = (0, 0, 1920, 1080)
    assert is_notification("jugando : Warframe", (1705, 1042, 72, 27), fr)
    assert not is_notification("Estaba jugando: eso dijo", (210, 840, 400, 40), fr)
    mem, toast = CutsceneMemory(tmp_path, "juego"), item("Amigo está jugando a Otro juego", 100.0)
    toast.rect = (700, 480, 250, 40)
    mem.observe([toast], np.zeros((H // 2, W // 2), np.uint8), FR, 100.5, Watch())
    assert mem._pending is None


def test_loose_pieces_of_a_two_line_sentence_are_absorbed():
    from a11y.layers.cutscene import _pieces_of

    whole = "sorry, maybe i wasn't clear enough, but a guilty verdict is all that matters to me."
    assert _pieces_of("sorry, mayb verdict is", whole) and _pieces_of("clear enoug ers to me.", whole)
    assert not _pieces_of("verdict is sorry", whole) and not _pieces_of("no matter what the cost.", whole)


def test_a_short_finished_line_is_shown_soon_even_if_something_moves_next_to_it():
    p, now = _pipeline(), time.monotonic()
    p._dialog_quiet = lambda rect, t: 0.0
    det = [("Freeze.", (56, 426, 130, 40), None)]
    p._track_growth(["Freeze."], det, now)
    assert not p._still_typing(["Freeze."], det, now + 0.4)


def test_a_short_dialogue_line_next_to_small_text_is_not_a_logo():
    from a11y.capture import Frame
    from a11y.ocr import OcrLine
    from a11y.ocr.base import OcrEngine

    lines = [OcrLine("Shut up.", 60, 430, 150, 46), OcrLine("Autoplay", 700, 20, 60, 14),
             OcrLine("History", 800, 20, 50, 14), OcrLine("Options", 880, 20, 50, 14)]

    class Ocr(OcrEngine):
        name = "falso"

        def recognize(self, image):
            return list(lines)

    class Grab:
        def grab(self):
            return Frame(scene("Shut up."), 0, 0, (0, 0, W, H))

        def close(self):
            pass

    service = TranslationService(Echo(), None, "en", "es")
    p = TranslationPipeline(Grab(), Ocr(), service, TranslationConfig(stability_passes=1))
    got = {}
    for _ in range(12):
        got = {i.key: i.translation for i in p.step().items}
        p._last_small = None
        time.sleep(0.05)
    assert got.get("Shut up.") == "ES Shut up."


def _dialog_frame(text="", arrow=None):
    from a11y.capture import Frame

    img = scene(text).copy()
    if arrow is not None:
        img[470 + arrow:486 + arrow, 860:876] = 235          # la flecha de «sigue», que sube y baja
    return Frame(img, 0, 0, (0, 0, W, H))


def test_the_blinking_arrow_is_not_taken_for_new_letters():
    p, now, text = _pipeline(), 100.0, "Shut up."
    p._dialog_seen = [((56, 426, 150, 40), now)]
    waits = []
    for i in range(60):                                       # 6 s: la flecha cambia de sitio cada 0,3 s
        t = now + i * 0.1
        p._dialog_seen = [((56, 426, 150, 40), t)]
        p._watch_dialog(_dialog_frame(text, 0 if i // 3 % 2 else 14), t)
        waits.append(t - p._dlg["t"])
    assert max(waits[-20:]) > 1.5                             # el texto lleva quieto desde el principio


def test_typed_letters_are_still_letters():
    p, text = _pipeline(), "No one gets away with committing murder"
    for n in range(1, len(text) + 1, 2):
        t = 100.0 + n * 0.05
        p._dialog_seen = [((56, 426, 150, 40), t)]
        p._watch_dialog(_dialog_frame(text[:n]), t)
        assert t - p._dlg["t"] < 0.25
    assert not p._anim.any()


def test_when_the_line_goes_away_the_screen_is_read_at_once():
    p, rect = _pipeline(), (56, 426, 150, 40)
    p._dialog_seen = [(rect, 100.0)]
    p._last_items = [item("Shut up.", 100.0)]
    p._last_items[0].rect = rect
    p._watch_dialog(_dialog_frame("Shut up."), 100.0)
    p._mark_read()
    assert not p._watch_dialog(_dialog_frame("Shut up."), 100.1)
    assert p._watch_dialog(_dialog_frame("H"), 100.2)        # ya hay otra: no se espera a que acabe


def test_an_open_bracket_means_there_is_more_to_come():
    p, now = _pipeline(), time.monotonic()
    det = [("(Hm...?", (56, 426, 120, 40), None)]
    p._track_growth(["(Hm...?"], det, now)
    assert p._still_typing(["(Hm...?"], det, now + 0.8)
    whole = [("(Hm...?)", (56, 426, 120, 40), None)]
    p._track_growth(["(Hm...?)"], whole, now)
    assert not p._still_typing(["(Hm...?)"], whole, now + 0.8)


def test_all_dialogue_lines_get_the_same_letter_size():
    p, sizes = _pipeline(), []
    for text, h in (("Is that a threat?", 50), ("Freeze right now.", 63), ("No one gets away.", 58), ("What is it?", 70),
                    ("Let me be clear.", 54)):
        st = TextStyle((0, 0, 0), (255, 255, 255), h)
        p._stable_style([text], [(text, (56, 426, 300, h), st)])
        sizes.append(st.line_h)
    assert max(sizes[2:]) - min(sizes[2:]) <= 5
