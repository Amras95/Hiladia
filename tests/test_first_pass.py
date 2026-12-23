"""La primera vez que pasa una cinemática: cada frase se lee en cuanto termina de escribirse y su traducción se pide ya."""
from __future__ import annotations

import numpy as np

from tests.test_cine_review import FR, Clock
from tests.test_cutscenes import LINES, Watch, scene

import a11y.layers.translation as T
from a11y.capture import Frame
from a11y.config import TranslationConfig
from a11y.layers.cutscene import CutsceneMemory
from a11y.ocr import OcrLine
from a11y.ocr.base import OcrEngine

CPS = 0.07   # s por letra


class Film:
    """Frases que se escriben solas, una detrás de otra. `script`: (empieza, se va, texto, [(letra, pausa)])."""

    def __init__(self, clock, script):
        self.clock, self.script, self.reads = clock, script, 0
        self.end = {txt: a + len(txt) * CPS + sum(p for _, p in pauses) for a, _b, txt, pauses in script}

    def text(self):
        for a, b, txt, pauses in self.script:
            if a <= self.clock.now < b:
                t, n = self.clock.now - a, 0
                stops = dict(pauses)
                while n < len(txt) and t >= CPS:
                    t -= CPS + stops.get(n, 0.0)
                    n += 1
                return txt[:n]
        return ""

    def grab(self):
        s = self.text()
        img = scene("")
        if s.strip():
            from PIL import Image, ImageDraw

            from tests.test_cutscenes import _font
            im = Image.fromarray(img[:, :, ::-1].copy())
            ImageDraw.Draw(im).text((60, 430), s, font=_font(), fill=(235, 235, 235))
            img = np.ascontiguousarray(np.array(im)[:, :, ::-1])
        return Frame(img, 0, 0, FR)

    def close(self):
        pass


class Later:
    """DeepL «de golpe»: la traducción llega 0,5 s después de pedirla."""
    defer_fast, fast, using_fallback, pending_upgrades, upgrade_error = True, object(), False, 0, ""
    glossary = book = cache = None

    def __init__(self, clock):
        self.clock, self.asked, self.given = clock, {}, set()
        self.stats = type("S", (), {"requests": 0})()

    def cached(self, texts):
        return {t: "ES " + t[::-1] for t in texts if t in self.given}

    def translate(self, texts):
        for t in texts:
            self.asked.setdefault(t, self.clock.now)
        return self.cached(texts)

    def upgrading(self, t):
        return t in self.asked and t not in self.given

    def pop_upgrades(self):
        new = {t for t, at in self.asked.items() if t not in self.given and self.clock.now - at >= 0.5}
        self.given |= new
        return self.cached(new)

    def fan_lookup(self, texts):
        return {}


def _play(tmp_path, monkeypatch, script, until):
    clock = Clock(monkeypatch)
    film = Film(clock, script)

    class Ocr(OcrEngine):
        def recognize(self, img):
            film.reads += 1
            s = film.text().strip()
            return [OcrLine(s, 60, 430, len(s) * 15, 34, 0.95)] if s else []
    w = Watch()
    w.last_press = -1e9
    # (como la configuración de quien lo usa: sensibilidad 10)
    p = T.TranslationPipeline(film, Ocr(), Later(clock), TranslationConfig(source_lang="en", change_threshold=10.0))
    p.cutscenes, p.input_watch = CutsceneMemory(None, "g"), w
    seen: dict[str, float] = {}
    changes = []
    while clock.now < until:
        res = p.step()
        for it in (res.items if res else []):
            if it.translation and it.translation != it.key:
                seen.setdefault(it.key, clock.now)
                if not changes or changes[-1] != it.key:
                    changes.append(it.key)
        clock.now += 0.1
    return film, p.service, seen, changes


def test_a_sentence_is_translated_soon_after_it_is_complete(tmp_path, monkeypatch):
    a, b, c = LINES.values()
    film, svc, seen, changes = _play(tmp_path, monkeypatch, [(1001.0, 1005.5, a, []), (1006.0, 1010.5, b, []),
                                                             (1011.0, 1015.5, c, [])], 1016.0)
    for txt in (b, c):   # (la primera enseña dónde está el cuadro de diálogo)
        assert txt in seen and seen[txt] - film.end[txt] <= 1.0, (txt, seen.get(txt, 0) - film.end[txt])
    assert set(svc.asked) == {a, b, c}           # ni un trozo a medio escribir
    assert film.reads < 40


def test_a_pause_in_the_middle_does_not_show_half_a_sentence(tmp_path, monkeypatch):
    a, b, _c = LINES.values()
    two = "It is found. What other choice?"
    film, svc, seen, changes = _play(tmp_path, monkeypatch, [(1001.0, 1005.5, a, []), (1006.0, 1010.5, b, []),
                                                             (1011.0, 1016.5, two, [(11, 0.4)])], 1017.0)
    assert changes == [k for k in changes if k in (a, b, two)] and two in changes   # la mitad nunca se enseña
    assert seen[two] - film.end[two] <= 1.0


def test_sentences_that_leave_too_soon_are_left_at_the_side(tmp_path, monkeypatch):
    a, b, c = LINES.values()
    got = []
    real = T.TranslationPipeline._translate_late
    monkeypatch.setattr(T.TranslationPipeline, "_translate_late",
                        lambda self, now: (lambda r: (got.extend(x[0] for x in r), r)[1])(real(self, now)))
    end = 1006.0 + len(b) * CPS
    # b se va 0,3 s después de completarse (no llega a salir); c, 1 s después (sale, pero no da tiempo a leerla)
    end_c = end + 0.8 + len(c) * CPS
    film, svc, seen, _ = _play(tmp_path, monkeypatch, [(1001.0, 1005.5, a, []), (1006.0, end + 0.3, b, []),
                                                       (end + 0.8, end_c + 1.0, c, [])], end_c + 4.0)
    assert b in got and c in got and got.count(b) == got.count(c) == 1
    assert a not in got                                    # esa estuvo puesta de sobra
