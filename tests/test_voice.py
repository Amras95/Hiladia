"""Lectura en voz alta: qué se lee, con qué voz, y que «Detener» no se quede colgado."""
from __future__ import annotations

import os
import tempfile
import time

import numpy as np
import pytest

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from a11y.config import VoiceConfig  # noqa: E402
from a11y.layers.speech import DialogueRoots, MouthWatcher, find_speaker, is_dialogue  # noqa: E402
from a11y.layers.translation import StepResult, TranslatedItem  # noqa: E402
from a11y.voice import Narrator, SpeakerBook, Voice, choose_gender  # noqa: E402
from a11y.voice.speakers import gender_from_wikitext  # noqa: E402


def test_dialogue_vs_menus():
    assert is_dialogue("Combined with his confession, the poor guy's goose was well and truly cooked.", 2)
    assert is_dialogue("But Gregory still had his ace in the hole, though.", 1)
    for label in ("Options", "Title Selection", "Fender", "History", "Autoplay"):
        assert not is_dialogue(label, 1)


def test_speaker_is_the_nameplate_above_the_box():
    dlg = (208, 836, 1386, 131)
    labels = [("Fender", (226, 748, 155, 50)), ("History", (1437, 1022, 97, 34)), ("Options", (1776, 1019, 100, 38))]
    assert find_speaker(dlg, labels) == "Fender"
    assert find_speaker(dlg, labels[1:]) == ""          # sin placa: no se sabe quién habla


def test_mouth_watcher():
    rng = np.random.default_rng(0)
    base = (rng.random((180, 320)) * 40 + 60).astype(np.uint8)
    w = MouthWatcher()
    t = 100.0
    w.observe(base, [], 150, t)
    assert w.observe(base.copy(), [], 150, t + 0.15) is False      # nada se mueve
    mouth = base.copy()
    mouth[60:72, 150:166] = 200                                      # la boca se abre
    assert w.observe(mouth, [], 150, t + 0.3) is True
    flash = (base.astype(np.int16) + 80).clip(0, 255).astype(np.uint8)
    assert w.observe(flash, [], 150, t + 0.45) is False             # fundido de toda la pantalla
    words = base.copy()
    words[160:175, 20:300] = 255                                     # el texto que se escribe (abajo)
    assert w.observe(words, [], 150, t + 0.6) is False              # el cuadro de diálogo no cuenta


def test_dialogue_roots_follow_typing():
    r = DialogueRoots()
    a = r.root("Well...", 1.0)
    assert r.root("Well... we lost.", 1.3) == a
    assert r.root("Objection!", 2.0) != a
    assert r.last_change[a] == 1.3


def test_choose_gender():
    assert choose_gender("f", True, True, True) == "f"
    assert choose_gender("m", None, True, True) == "m"        # no se sabe si mueve la boca: por el nombre
    assert choose_gender("f", False, True, True) == "n"       # nadie mueve la boca: narración / pensamiento
    assert choose_gender(None, True, True, True) == "n"       # no se sabe quién habla
    assert choose_gender("m", True, False, True) == "n"       # voz por personaje desactivada


def test_gender_from_wiki_page():
    assert gender_from_wikitext("{{Infobox character\n| gender = Female\n}} Kay is a thief.") == "f"
    assert gender_from_wikitext("Jacques Portsman is a prosecutor. He was ... his ... him ...") == "m"
    assert gender_from_wikitext("A place in the city.") is None


class FakeEngine:
    def __init__(self):
        self.said = []

    def voices(self):
        return [Voice("H", "Helena", "f", "es-ES"), Voice("P", "Pablo", "m", "es-ES"),
                Voice("L", "Laura", "f", "es-ES"), Voice("Z", "Zira", "f", "en-US")]

    def synthesize(self, text, voice, rate):
        self.said.append((text, voice.name if voice else None))
        return b"RIFF"


class FakePlayer:
    def __init__(self):
        self.played = 0
        self.stopped = 0

    def play(self, wav):
        self.played += 1

    def stop(self):
        self.stopped += 1


def _dlg(text, tr, speaker="", talking=None, did="d1", live=False):
    return TranslatedItem(text, text, tr, (200, 840, 1300, 120), role="dialogue", speaker=speaker,
                          talking=talking, dialog_id=did, live=live)


def _wait(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)


def test_narrator_reads_each_line_once_with_the_right_voice(monkeypatch):
    import a11y.voice.narrator as nar

    clock = [100.0]
    monkeypatch.setattr(nar.time, "monotonic", lambda: clock[0])
    book = SpeakerBook(None)
    book.add_known("AA", {"Kay Faraday": "f", "Fender": "m"}, "wikidata")
    eng, player = FakeEngine(), FakePlayer()
    n = Narrator(VoiceConfig(enabled=True), book, "AA", "es-ES", engine=eng, player=player)
    try:
        menu = TranslatedItem("Options", "Options", "Opciones", (1700, 1000, 100, 30))
        line = _dlg("Combined with his confession...", "Combinado con su confesión...", "Fender", True)
        n.feed(StepResult(items=[menu, line]))
        assert eng.said == []                                  # espera a que la traducción esté quieta
        clock[0] += 0.8
        n.feed(StepResult(items=[menu, line]))
        _wait(lambda: eng.said)
        assert eng.said == [("Combinado con su confesión...", "Pablo")]   # chico: voz masculina
        clock[0] += 2
        n.feed(StepResult(items=[menu, line]))
        time.sleep(0.05)
        assert len(eng.said) == 1                              # una sola vez; los menús nunca
        kay = _dlg("Hey, Mr. Edgeworth!", "¡Eh, señor Edgeworth!", "Kay", True, did="d2")
        n.feed(StepResult(items=[kay]))
        clock[0] += 0.8
        n.feed(StepResult(items=[kay]))
        _wait(lambda: len(eng.said) == 2)
        assert eng.said[-1][1] == "Helena"                     # chica: voz femenina
        thought = _dlg("(I need to think...)", "(Tengo que pensar...)", "Kay", False, did="d3")
        n.feed(StepResult(items=[thought]))
        clock[0] += 0.8
        n.feed(StepResult(items=[thought]))
        _wait(lambda: len(eng.said) == 3)
        assert eng.said[-1][1] == "Laura"                      # sin mover la boca: voz neutra
    finally:
        n.close()


def test_narrator_waits_while_typing_and_stops_on_pause(monkeypatch):
    import a11y.voice.narrator as nar

    clock = [100.0]
    monkeypatch.setattr(nar.time, "monotonic", lambda: clock[0])
    eng, player = FakeEngine(), FakePlayer()
    n = Narrator(VoiceConfig(enabled=True), SpeakerBook(None), "G", "es-ES", engine=eng, player=player)
    try:
        for i in range(5):  # se está escribiendo: traducción provisional (live)
            n.feed(StepResult(items=[_dlg("Well" + "." * i, "Bueno" + "." * i, live=True)]))
            clock[0] += 0.3
        assert eng.said == []
        n.feed(StepResult(paused=True))
        assert player.stopped >= 1
    finally:
        n.close()


def test_stop_does_not_wait_for_stuck_threads():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QApplication

    from a11y.config import AppConfig
    from a11y.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])

    class Stuck(QThread):
        def stop(self):
            pass  # no hace caso, como una captura de un juego ya cerrado

        def run(self):
            time.sleep(1.5)

    w = MainWindow(AppConfig())
    t = Stuck()
    t.start()
    w.worker = t
    t0 = time.perf_counter()
    w.stop()
    assert time.perf_counter() - t0 < 0.3          # la ventana responde al momento
    assert w.worker is None and t in w._retiring
    t.wait(3000)
    app.processEvents()


def test_narrator_reads_original_text_with_game_language_voices(monkeypatch):
    import a11y.voice.narrator as nar

    clock = [100.0]
    monkeypatch.setattr(nar.time, "monotonic", lambda: clock[0])
    eng, player = FakeEngine(), FakePlayer()
    cfg = VoiceConfig(enabled=True, read="original", female="H")   # Helena es española: no vale para inglés
    n = Narrator(cfg, SpeakerBook(None), "G", "es-ES", engine=eng, player=player, source_lang="en")
    try:
        line = _dlg("Combined with his confession...", "Combinado con su confesión...", "Kay", None)
        n.book.set("G", "Kay", "f", "manual")
        n.feed(StepResult(items=[line]))
        clock[0] += 0.8
        n.feed(StepResult(items=[line], improving=3))   # no espera a la traducción buena
        _wait(lambda: eng.said)
        assert eng.said == [("Combined with his confession...", "Zira")]  # el texto del juego, voz inglesa
    finally:
        n.close()


def test_without_translator_reads_the_game_text():
    n = Narrator(VoiceConfig(enabled=True), SpeakerBook(None), "G", "es-ES", engine=FakeEngine(),
                 player=FakePlayer(), source_lang="auto", translating=False)
    try:
        assert n.reads_original and n.lang == "en"
    finally:
        n.close()
