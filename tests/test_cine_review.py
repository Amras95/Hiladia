"""Repaso de las cinemáticas: se hace aunque la pantalla no pare, espera a las traducciones que llegan después y la
cinemática queda guardada seguida."""
from __future__ import annotations

import types

import numpy as np

from tests.test_cutscenes import H, LINES, W, Watch, item, scene, small

import a11y.layers.translation as T
from a11y.capture import Frame
from a11y.config import TranslationConfig
from a11y.layers.cutscene import CutsceneMemory, shot_id
from a11y.ocr.base import OcrEngine
from a11y.translate import TranslationService, Translator

FR = (0, 0, W, H)


class NoOcr(OcrEngine):
    def recognize(self, img):
        return []


class Tr(Translator):
    name = "t"

    def translate_many(self, texts, s, t):
        return ["ES " + x for x in texts]


class Clock:
    """Un reloj que avanza cuando se le dice."""

    def __init__(self, monkeypatch, start=1000.0):
        import time as real

        self.now = start
        monkeypatch.setattr(T, "time", types.SimpleNamespace(
            monotonic=lambda: self.now, perf_counter=lambda: self.now, time=real.time, sleep=lambda s: None))


def _pipe(tmp_path, moving: bool):
    rng = np.random.default_rng(1)

    class Grab:
        def grab(self):
            img = scene("")
            if moving:
                img[:380] = rng.integers(0, 255, img[:380].shape, dtype=np.uint8)
            return Frame(img, 0, 0, FR)

        def close(self):
            pass

    p = T.TranslationPipeline(Grab(), NoOcr(), TranslationService(Tr(), None, "en", "es"), TranslationConfig())
    p.cutscenes = CutsceneMemory(tmp_path, "g")
    p.cutscenes.jobs.append({"run": ["a", "b"], "t0": 0.0, "t1": 1.0,
                             "frames": [(0.1 * i, None, FR) for i in range(5)], "before": []})
    p.reviewed = []

    def read(job):
        job["i"] += 1
        p.reviewed.append(job["i"])
        return True
    p._offline_read = read
    return p


def _run(p, clock, seconds):
    for _ in range(int(seconds / 0.25)):
        p.step()
        clock.now += 0.25


def test_rereading_a_still_screen_does_not_stop_the_review(tmp_path, monkeypatch):
    clock = Clock(monkeypatch)
    p = _pipe(tmp_path, moving=False)
    _run(p, clock, 15)
    assert len(p.reviewed) == 5


def test_the_review_is_done_even_if_the_world_never_stops(tmp_path, monkeypatch):
    clock = Clock(monkeypatch)
    p = _pipe(tmp_path, moving=True)
    _run(p, clock, 30)
    assert len(p.reviewed) == 5


def test_the_review_waits_while_a_cutscene_is_running(tmp_path, monkeypatch):
    clock = Clock(monkeypatch)
    p = _pipe(tmp_path, moving=True)
    p.cutscenes._run = ["x"]
    p.cutscenes._last_line_t = 1e9
    _run(p, clock, 10)
    assert p.reviewed == []


def test_the_review_waits_for_translations_that_arrive_later(tmp_path):
    p = _pipe(tmp_path, moving=False)
    mem = p.cutscenes
    mem.jobs.clear()
    ready: dict[str, str] = {}
    asked: list[str] = []

    class Later:   # «de golpe»: se pide ahora y llega un poco después
        def cached(self, texts):
            return {t: ready[t] for t in texts if t in ready}

        def translate(self, texts):
            asked.extend(texts)
            return self.cached(texts)
    p.service = Later()
    st = item("x", 0).style
    found = [(10.0 + 3 * i, LINES[k], (56, 426, 560, 44), st, small(scene(LINES[k])), FR) for i, k in enumerate("ABC")]
    p._offline_job = {"run": [shot_id(LINES["B"]), shot_id(LINES["C"])], "t0": 0.0, "t1": 30.0, "frames": [], "before": [],
                      "i": 0, "found": found}
    p._offline_step(1000.0)
    assert set(asked) == set(LINES.values()) and p._offline_job is not None and mem.runs == []   # aún no han llegado
    ready.update({v: "ES " + v for v in LINES.values()})
    p._offline_step(1002.0)
    assert p._offline_job is None
    assert [mem.shots[s].key for s in mem.runs[0]] == [LINES["A"], LINES["B"], LINES["C"]]


def _record(mem, watch, keys, t):
    for k in keys:
        mem.observe([item(LINES[k], t)], small(scene(LINES[k])), FR, t + 0.8, watch)
        t += 3.0
    return t


def test_a_pause_without_text_does_not_split_the_cutscene(tmp_path):
    LINES_D = "Wait. Did you hear something?"
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    t = _record(mem, watch, "AB", 100.0)
    mem.tick(t + 9.0)                      # 12 s sin texto: se da por cerrada...
    assert len(mem.runs) == 1
    t += 12.0
    t = _record(mem, watch, "C", t)
    mem.observe([item(LINES_D, t)], small(scene(LINES_D)), FR, t + 0.8, watch)
    mem.tick(t + 12.0)                     # ... pero seguía, sin que nadie pulsara nada
    assert [[mem.shots[s].key for s in r] for r in mem.runs] == [[LINES["A"], LINES["B"], LINES["C"], LINES_D]]
    assert len(mem.jobs) == 1 and mem.jobs[0]["run"] == mem.runs[0]


def test_reviewing_one_part_keeps_the_rest_of_the_cutscene(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    _record(mem, watch, "ABC", 100.0)
    mem.close()
    a, b, c = mem.runs[0]
    st = [{"item": item(LINES[k], 0), "small": small(scene(LINES[k])), "frame": FR, "t": i, "dur": 0.5}
          for i, k in enumerate("AB")]
    mem.apply_offline({"run": [a, b], "before": []}, st)     # el repaso de la primera parte
    assert mem.runs == [[a, b, c]]


def test_a_cutscene_never_reviewed_is_reviewed_when_it_is_seen_again(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    t = _record(mem, watch, "ABC", 100.0)
    mem.close()
    mem = CutsceneMemory(tmp_path, "g")        # otro día: la app se cerró antes de repasarla
    a, b, c = mem.runs[0]
    _record(mem, watch, "AC", t + 100.0)       # esta vez solo se han leído dos de las tres
    mem.close()
    assert mem.runs == [[a, b, c]]             # no se guarda otra cinemática con menos frases
    assert [j["run"] for j in mem.jobs] == [[a, b, c]]
    st = [{"item": item(LINES[k], 0), "small": small(scene(LINES[k])), "frame": FR, "t": i, "dur": 0.5}
          for i, k in enumerate("ABC")]
    mem.apply_offline({**mem.jobs.pop(), "before": []}, st)
    mem.close()
    mem = CutsceneMemory(tmp_path, "g")
    _record(mem, watch, "ABC", t + 200.0)
    mem.close()
    assert mem.jobs == [] and mem.runs == [[a, b, c]]   # ya repasada: no se repite


def test_seeing_only_part_of_a_cutscene_again_reviews_only_that_part(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    t = _record(mem, watch, "ABC", 100.0)
    mem.close()
    mem = CutsceneMemory(tmp_path, "g")
    _record(mem, watch, "AB", t + 100.0)       # el jugador se salta el final
    mem.close()
    assert [j["run"] for j in mem.jobs] == [mem.runs[0][:2]] and len(mem.runs[0]) == 3


def test_a_line_that_stays_on_screen_does_not_keep_the_cutscene_open(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    t = _record(mem, watch, "AB", 100.0)
    for i in range(12):                        # la última frase se queda, esperando un botón
        mem.observe([item(LINES["B"], 103.0)], small(scene(LINES["B"])), FR, t + i, watch)
        mem.tick(t + i)
    assert len(mem.runs) == 1 and len(mem.jobs) == 1 and not mem.busy(t + 12)


def test_the_review_reads_each_sentence_once_already_complete(tmp_path):
    p = _pipe(tmp_path, moving=False)
    del p._offline_read
    p.service.defer_fast = False
    mem, watch = p.cutscenes, Watch()
    mem.jobs.clear()
    _record(mem, watch, "AB", 100.0)
    mem.close()
    mem.jobs.clear()
    t, shots = 50.0, []
    for k in "AB":
        for i in range(1, 11):                  # se escribe en 2 s y se queda 1 s
            shots.append((t, scene(LINES[k], i / 10)))
            t += 0.2
        shots.append((t + 0.8, scene(LINES[k])))
        t += 1.0
        shots.append((t, scene("")))
        t += 0.4
    from a11y.layers.translation import cv2_encode
    job = {"run": list(mem.runs[0]), "t0": 40.0, "t1": 99.0, "before": [], "i": 0, "found": [],
           "frames": [(at, cv2_encode(img), FR) for at, img in shots]}
    reads = []

    def ocr(frame, scale_hint=None):
        g = frame.image.max(axis=2) > 150
        reads.append(1)
        if not g.any():
            return []
        best = min("AB", key=lambda k: np.abs((scene(LINES[k]).max(axis=2) > 150)[frame.top:frame.top + g.shape[0]]
                                              .astype(int) - g).sum())
        return [(LINES[best], (56, 426, 560, 44), item("x", 0).style)]
    p._ocr = ocr
    p._offline_job = job
    while p._offline_job is not None:
        p._offline_read(job) if job["i"] < len(job["frames"]) else p._offline_finish(job)
    assert len(reads) <= 4                      # no las 24 imágenes
    a, b = (mem.shots[s] for s in mem.runs[0])
    assert (a.key, b.key) == (LINES["A"], LINES["B"]) and a.checked and b.checked
    assert 2.6 < a.shown < 3.4                  # empezó con las primeras letras, no cuando se leyó


def test_a_two_line_sentence_is_recognised_before_its_second_line_appears(tmp_path):
    from PIL import Image, ImageDraw

    from a11y.layers.translation import TextStyle, TranslatedItem
    from tests.test_cutscenes import _font

    one, two = "Sorry, maybe I wasn't clear enough,", "but a verdict is all that matters."

    def two_lines(letters):
        img = Image.fromarray(scene("")[:, :, ::-1].copy())
        d = ImageDraw.Draw(img)
        d.text((60, 430), one[:letters], font=_font(), fill=(235, 235, 235))
        d.text((60, 470), two[:max(0, letters - len(one))], font=_font(), fill=(235, 235, 235))
        return np.ascontiguousarray(np.array(img)[:, :, ::-1])
    full = two_lines(200)
    key = f"{one} {two}"
    it = TranslatedItem(key, key, "ES", (56, 426, 560, 84), TextStyle((20, 20, 24), (235, 235, 235), 42, 2),
                        role="dialogue", started=1.0)
    mem = CutsceneMemory(tmp_path, "g")
    mem.observe([it], small(full), FR, 2.0, Watch())
    mem.observe([item(LINES["B"], 5.0)], small(scene(LINES["B"])), FR, 6.0, Watch())
    mem.close()
    again = CutsceneMemory(tmp_path, "g")
    for letters in (18, 25, len(one)):
        assert [h.key for h in again.watch(small(two_lines(letters)), FR, 200.0 + letters)] == [key], letters
    assert not again.watch(small(full), FR, 300.0)[0].typing


def test_a_long_pause_keeps_waiting_for_the_next_line(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    _record(mem, watch, "ABC", 100.0)
    mem.close()
    mem = CutsceneMemory(tmp_path, "g")
    assert mem.watch(small(scene(LINES["A"])), FR, 200.0)
    assert mem.armed(214.0)                    # la escena sin texto dura más que otras: sigue la cinemática
    assert mem.watch(small(scene(LINES["C"])), FR, 215.0)
    assert not mem.armed(230.0)                # era la última


def test_what_the_review_reads_wins_over_the_live_reading(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    cut = LINES["A"][:-2]                      # en directo faltaron las últimas letras, y se ha visto varias veces
    for n in range(3):
        t = 100.0 + 50 * n
        mem.observe([item(cut, t)], small(scene(cut)), FR, t + 0.8, watch)
        mem.observe([item(LINES["B"], t + 3)], small(scene(LINES["B"])), FR, t + 3.8, watch)
        watch.last_press = t + 10
    mem.close()
    st = [{"item": item(LINES[k], 0), "small": small(scene(LINES[k])), "frame": FR, "t": i, "dur": 0.5}
          for i, k in enumerate("AB")]
    mem.apply_offline({"run": list(mem.runs[0]), "before": []}, st)
    assert [mem.shots[s].key for s in mem.runs[0]] == [LINES["A"], LINES["B"]]


def test_the_second_line_read_alone_is_still_the_same_sentence(tmp_path):
    from a11y.layers.cutscene import Hit

    p = _pipe(tmp_path, moving=False)
    key = "To make sure the defendant is found guilty. What other choice do I have?"
    p._cine_hits = {key: Hit(key, (208, 835, 1146, 127), None, {}, True, "x")}
    keys = ["To make sure the defendant is found guilty", "What other ch"]
    out = p._cine_keys(keys, [(keys[0], (210, 840, 900, 60), None), (keys[1], (212, 905, 300, 52), None)])
    assert key in p._cine_hits and out == {key: None} and keys[0] == key
    # otra frase en su sitio sí manda
    keys = ["Nobody heard the shot"]
    p._cine_keys(keys, [(keys[0], (210, 840, 900, 60), None)])
    assert p._cine_hits == {}


def test_one_wrong_guess_does_not_lose_the_thread_of_the_cutscene(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    _record(mem, watch, "ABC", 100.0)
    mem.close()
    mem = CutsceneMemory(tmp_path, "g")
    mem.watch(small(scene(LINES["A"])), FR, 200.0)
    mem.reject(LINES["A"], 200.5)
    assert mem.watch(small(scene(LINES["B"], 0.6)), FR, 203.0)
    mem = CutsceneMemory(tmp_path, "g")
    mem.follow([LINES["B"]], 300.0)             # leída con el OCR: ya se sabe por dónde va
    assert mem.armed(301.0) and [h.key for h in mem.watch(small(scene(LINES["C"], 0.3)), FR, 303.0)] == [LINES["C"]]


def test_a_long_cutscene_keeps_the_start_that_no_longer_has_images(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    _record(mem, watch, "ABC", 100.0)
    mem.close()
    a, b, c = mem.runs[0]
    st = [{"item": item(LINES[k], 0), "small": small(scene(LINES[k])), "frame": FR, "t": 103.0 + 3 * i, "dur": 0.5}
          for i, k in enumerate("BC")]
    mem.apply_offline({"run": [a, b, c], "t0": 90.0, "before": [], "frames": [(102.5, None, FR)]}, st)   # A ya no está
    assert mem.runs == [[a, b, c]]


def test_saved_images_have_a_memory_limit(tmp_path, monkeypatch):
    import a11y.layers.cutscene as C

    rng = np.random.default_rng(1)
    noisy = [rng.integers(0, 255, (H, W, 3), dtype=np.uint8) for _ in range(4)]
    mem = CutsceneMemory(tmp_path, "g")
    monkeypatch.setattr(C, "BACKLOG_BYTES", 3_000_000)
    for i in range(30):
        mem.keep_frame(noisy[i % 4], FR, 10.0 + i)
    assert 2 <= len(mem._backlog) < 29 and sum(len(f[1]) for f in mem._backlog) <= 3_000_000


def test_lines_already_recognised_are_part_of_the_cutscene_too(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    _record(mem, watch, "AB", 100.0)
    mem.close()
    mem = CutsceneMemory(tmp_path, "g")
    d = "Wait. Did you hear something?"
    t = 200.0
    for k in (LINES["A"], LINES["B"], LINES["C"], d):    # A y B se reconocen por su recorte; C y D son nuevas
        it = item(k, t)
        it.instant = k in (LINES["A"], LINES["B"])
        mem.observe([it], small(scene(k)), FR, t + 0.8, watch)
        t += 3.0
    mem.close()
    assert [[mem.shots[s].key for s in r] for r in mem.runs] == [[LINES["A"], LINES["B"], LINES["C"], d]]
    assert [j["run"] for j in mem.jobs] == mem.runs      # y se repasa entera


def test_the_whole_cutscene_replaces_the_pieces_saved_before(tmp_path):
    mem = CutsceneMemory(tmp_path, "g")
    for k in "ABC":
        mem._store(item(LINES[k], 0), small(scene(LINES[k])), FR)
    a, b, c = (shot_id(LINES[k]) for k in "ABC")
    mem.runs, mem.leads = [[a, b], [b, c], [c, a]], {f"{a}|{b}": [[1] * 576], f"{b}|{c}": [[2] * 576]}
    st = [{"item": item(LINES[k], 0), "small": small(scene(LINES[k])), "frame": FR, "t": 3.0 * i, "dur": 0.5}
          for i, k in enumerate("ABC")]
    mem.apply_offline({"run": [a, b, c], "before": []}, st)
    assert sorted(mem.runs) == sorted([[c, a], [a, b, c]])      # [c, a] no es un trozo: es otra
    assert mem.leads == {f"{a}|{b}|{c}": [[1] * 576]}


def test_a_recognised_line_that_stays_does_not_stop_the_review(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    _record(mem, watch, "AB", 100.0)
    mem.tick(120.0)
    for i in range(20):                        # la última frase sigue en pantalla y se reconoce una y otra vez
        assert mem.watch(small(scene(LINES["B"])), FR, 121.0 + i)
    assert mem.armed(140.0) and not mem.busy(140.0)


def test_old_pieces_do_not_prevent_joining_after_a_pause(tmp_path):
    mem, watch = CutsceneMemory(tmp_path, "g"), Watch()
    d = "Wait. Did you hear something?"
    mem._store(item(LINES["C"], 0), small(scene(LINES["C"])), FR)
    mem._store(item(d, 0), small(scene(d)), FR)
    mem.runs = [[shot_id(LINES["C"]), shot_id(d)]]          # un trozo guardado con una versión anterior
    t = _record(mem, watch, "AB", 100.0)
    mem.tick(t + 9.0)
    t = _record(mem, watch, "C", t + 12.0)
    mem.observe([item(d, t)], small(scene(d)), FR, t + 0.8, watch)
    mem.tick(t + 12.0)
    assert [[mem.shots[s].key for s in r] for r in mem.runs] == [[LINES["A"], LINES["B"], LINES["C"], d]]
