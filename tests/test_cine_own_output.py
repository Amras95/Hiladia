"""Cinemáticas cuando la captura ve nuestra propia traducción: se graba el inglés del juego (nunca nuestro
español) y, al repetirse, la frase traducida se mantiene aunque debajo ya no se pueda ver el inglés."""
from __future__ import annotations

import os
import time
import tempfile

import numpy as np
import pytest

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from a11y.config import TranslationConfig  # noqa: E402
from a11y.layers.cutscene import SCALE, STICKY, CutsceneMemory, shot_id  # noqa: E402
from a11y.layers.translation import TextStyle, TranslatedItem, TranslationPipeline  # noqa: E402
from a11y.translate import TranslationService, Translator  # noqa: E402

from tests.test_cutscenes import LINES, H, W, Watch, _font, item, scene, small  # noqa: E402

RECT = (56, 426, 560, 44)
SPANISH = {"A": "La noche del asesinato hacía mucho frío.", "B": "Nadie oyó el disparo aquella noche."}


def ours_over(english: str, spanish: str) -> np.ndarray:
    """Lo que ve la captura cuando no puede ocultar el overlay: nuestra placa y el español encima del inglés."""
    img = Image.fromarray(scene(english)[:, :, ::-1].copy())
    d = ImageDraw.Draw(img)
    d.rectangle((RECT[0], RECT[1], RECT[0] + RECT[2] + 40, RECT[1] + RECT[3]), fill=(20, 20, 24))
    d.text((60, 430), spanish, font=_font(), fill=(255, 255, 255))
    return np.ascontiguousarray(np.array(img)[:, :, ::-1])


def crop(sm: np.ndarray, rect=RECT) -> np.ndarray:
    x, y, w, h = (int(v * SCALE) for v in rect)
    return sm[y:y + h, x:x + w]


def similar(a: np.ndarray, b: np.ndarray) -> float:
    return float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED).max())


class Tr(Translator):
    name = "t"

    def translate_many(self, texts, s, t):
        return ["ES " + x for x in texts]


def test_recording_keeps_the_english_and_ignores_our_translation_drawn_on_top(tmp_path):
    mem = CutsceneMemory(tmp_path, "aa")
    watch = Watch()
    fr = (0, 0, W, H)
    t = 100.0
    mem.observe([item(LINES["A"], t)], small(scene(LINES["A"])), fr, t + 0.5, watch)
    # ya está traducida y la captura ve nuestro español encima: esa imagen no vale para grabar
    mem.observe([item(LINES["A"], t)], small(ours_over(LINES["A"], SPANISH["A"])), fr, t + 1.2, watch,
                covered=[RECT])
    mem.observe([item(LINES["B"], t + 3)], small(scene(LINES["B"])), fr, t + 3.5, watch)
    watch.last_press = t + 5
    mem.observe([item(LINES["C"], t + 5.5)], small(scene(LINES["C"])), fr, t + 6.0, watch)
    mem.close()
    tpl = mem.template(shot_id(LINES["A"]))
    assert tpl is not None
    english = crop(small(scene(LINES["A"])))
    ours = crop(small(ours_over(LINES["A"], SPANISH["A"])))
    assert similar(english, tpl) > 0.97 > similar(ours, tpl)         # el recorte es el inglés del juego
    assert abs(mem.shots[shot_id(LINES["A"])].shown - 3.0) < 0.01     # y lo que duró en pantalla
    # la próxima vez se reconoce por el inglés
    again = CutsceneMemory(tmp_path, "aa")
    assert [h.key for h in again.watch(small(scene(LINES["A"])), fr, 500.0)] == [LINES["A"]]


def test_a_new_line_read_under_our_translation_is_not_recorded_from_that_frame(tmp_path):
    mem = CutsceneMemory(tmp_path, "aa2")
    watch = Watch()
    fr = (0, 0, W, H)
    mem.observe([item(LINES["A"], 1.0)], small(scene(LINES["A"])), fr, 1.5, watch)
    # en esta imagen la frase B sale debajo de nuestra traducción de A: el OCR lee una mezcla, no se usa
    mixed = item("Nobody heard la noche del asesinato", 3.0)
    mem.observe([mixed], small(ours_over(LINES["B"], SPANISH["A"])), fr, 3.1, watch, covered=[RECT])
    mem.observe([item(LINES["B"], 3.0)], small(scene(LINES["B"])), fr, 3.4, watch)   # ya limpia
    mem.tick(20.0)
    keys = [mem.shots[s].key for r in mem.runs for s in r]
    assert keys == [LINES["A"], LINES["B"]]
    assert similar(crop(small(scene(LINES["B"]))), mem.template(shot_id(LINES["B"]))) > 0.97


def test_the_backlog_keeps_the_last_image_of_each_moment_and_where_we_were_drawing(tmp_path):
    mem = CutsceneMemory(tmp_path, "b")
    fr = (0, 0, W, H)
    mem.keep_frame(scene(LINES["A"], 0.3), fr, 10.0)
    mem.keep_frame(scene(LINES["A"], 0.6), fr, 10.1)
    mem.keep_frame(scene(LINES["A"], 1.0), fr, 10.2, covered=[(1, 2, 3, 4)])   # la más escrita del tramo
    mem.keep_frame(scene(LINES["B"], 0.5), fr, 10.6)
    mem.jobs.append({"run": ["x", "y"], "t0": 0.0, "t1": 20.0})
    job = mem.take_job()
    times = [round(f[0], 1) for f in job["frames"]]
    assert 10.2 in times and 10.6 in times
    full = job["frames"][times.index(10.2)]
    assert full[3] == ((1, 2, 3, 4),) and job["frames"][times.index(10.6)][3] == ()
    img = cv2.imdecode(full[1], cv2.IMREAD_COLOR)
    assert float(np.abs(img.astype(int) - scene(LINES["A"], 1.0).astype(int)).mean()) < 3


def test_the_review_does_not_read_our_spanish_as_a_line_of_the_cutscene(tmp_path):
    from a11y.ocr import create_ocr

    try:
        ocr = create_ocr("auto", "en")
    except Exception:
        pytest.skip("sin OCR")
    mem = CutsceneMemory(tmp_path, "rev")
    fr = (0, 0, W, H)
    t = 10.0
    frames = [(scene(LINES["A"], 0.5), ()), (scene(LINES["A"]), ()),
              (ours_over(LINES["A"], SPANISH["A"]), (RECT,)),      # nuestra traducción, sabiendo dónde está
              (ours_over(LINES["A"], SPANISH["A"]), ()),           # ... y sin saberlo (se nota que es español)
              (scene(LINES["B"], 0.5), ()), (scene(LINES["B"]), ()),
              (ours_over(LINES["B"], SPANISH["B"]), ())]
    for img, cov in frames:
        mem.keep_frame(img, fr, t, cov)
        t += 0.5
    mem.jobs.append({"run": [shot_id(LINES["A"]), shot_id(LINES["B"])], "t0": 9.0, "t1": t})
    mem.runs.append([shot_id(LINES["A"]), shot_id(LINES["B"])])
    p = TranslationPipeline(None, ocr, TranslationService(Tr(), None, "en", "es"),
                            TranslationConfig(source_lang="en", target_lang="es"))
    p.cutscenes = mem
    now = 1000.0
    for _ in range(30):
        p._offline_step(now)
        now += 1.0
        if not mem.jobs and p._offline_job is None:
            break
    keys = [mem.shots[s].key for s in mem.runs[0]]
    assert keys == [LINES["A"], LINES["B"]]
    assert not any("noche" in s.key.lower() for s in mem.shots.values())
    tpl = mem.template(shot_id(LINES["A"]))
    assert similar(crop(small(scene(LINES["A"]))), tpl) > 0.95


def test_replay_keeps_the_translation_while_the_capture_only_sees_our_spanish(tmp_path):
    mem = CutsceneMemory(tmp_path, "rep")
    watch = Watch()
    fr = (0, 0, W, H)
    mem.observe([item(LINES["A"], 1.0)], small(scene(LINES["A"])), fr, 1.5, watch)
    mem.observe([item(LINES["B"], 4.0)], small(scene(LINES["B"])), fr, 4.5, watch)   # A estuvo 3 s
    mem.tick(20.0)
    assert mem.runs

    t = 100.0
    assert [h.key for h in mem.watch(small(scene(LINES["A"])), fr, t)] == [LINES["A"]]
    dirty = small(ours_over(LINES["A"], SPANISH["A"]))
    # ya se ve nuestro español: no se puede comprobar el inglés, pero la frase sigue lo que duró la otra vez
    for dt in (0.2, STICKY + 0.4, 2.5):
        assert [h.key for h in mem.watch(dirty, fr, t + dt, covered=[RECT])] == [LINES["A"]]
    assert mem.watch(dirty, fr, t + 3.3, covered=[RECT]) == []   # y luego se suelta (sale la siguiente)
    # sin saber que la captura nos ve, se comporta como siempre (no se queda puesta a ciegas)
    mem2 = CutsceneMemory(tmp_path, "rep")
    assert mem2.watch(small(scene(LINES["A"])), fr, t) != []
    assert mem2.watch(dirty, fr, t + STICKY + 0.4) == []


def test_drawn_regions_only_when_the_capture_can_see_us():
    p = TranslationPipeline(None, None, TranslationService(Tr(), None, "en", "es"), TranslationConfig())
    st = TextStyle((20, 20, 24), (235, 235, 235), 34)
    p._last_items = [TranslatedItem("Hello there friend", "Hello there friend", "Hola, amigo", RECT, st),
                     TranslatedItem("Untranslated", "Untranslated", None, (0, 0, 50, 20), st)]
    p._note_drawn(p._last_items, 1000.0)
    assert p._drawn_regions(1000.0) == []          # la captura no nos ve: todo lo capturado es del juego
    p.filter_own_output = True
    regions = p._drawn_regions(1000.5)
    assert p._drawn_regions(1000.0 + p.DRAWN_LINGER + 0.1) == []   # ya no se dibuja (ni se desvanece)
    assert len(regions) == 1 and regions[0][0] < RECT[0] and regions[0][2] > RECT[2]


class Unattended(Watch):
    def __init__(self):
        super().__init__()
        self.last_press = -1e9   # nadie pulsa nada: el texto pasa solo (cinemática)


def _pipeline(tmp_path, sees_us: bool):
    p = TranslationPipeline(None, None, TranslationService(Tr(), None, "en", "es"),
                            TranslationConfig(source_lang="en", target_lang="es"))
    p.cutscenes = CutsceneMemory(tmp_path, "aside")
    p.input_watch = Unattended()
    p.filter_own_output = sees_us
    return p


def test_while_recording_the_translation_goes_beside_the_english_when_the_capture_sees_it(tmp_path):
    from a11y.capture import Frame

    frame = Frame(scene(LINES["A"]), 0, 0, (0, 0, W, H))
    st = TextStyle((20, 20, 24), (235, 235, 235), 34)
    p = _pipeline(tmp_path, True)
    it = TranslatedItem(LINES["A"], LINES["A"], SPANISH["A"], RECT, st, role="dialogue")
    p._place_aside([it], frame, 1000.0)
    assert it.aside is None                    # un aviso quieto sin pulsar nada no es una cinemática: encima
    from a11y.fan.pack import normalize_key

    p._grow_t[normalize_key(LINES["A"])] = 999.5  # pero una frase que se ha escrito sola, letra a letra, sí
    p._place_aside([it], frame, 1000.0)
    assert it.aside is not None
    for sees_us in (False, True):
        p = _pipeline(tmp_path, sees_us)
        p.cutscenes._pending = {"auto": True, "started": 999.0}   # las frases están pasando solas
        it = TranslatedItem(LINES["A"], LINES["A"], SPANISH["A"], RECT, st, role="dialogue")
        p._place_aside([it], frame, 1000.0)
        if not sees_us:
            assert it.aside is None            # la captura no nos ve: se pone encima, como siempre
            continue
        assert it.aside is not None
        x, y, w, h = it.aside
        assert y + h <= RECT[1] and (x, w, h) == (RECT[0], RECT[2], RECT[3])   # justo encima, sin tapar el inglés
        # la captura la ve: se tapa en la imagen antes de leer, para que el OCR no la junte con la frase del juego
        p._note_drawn([it], time.monotonic())
        img = ours_over(LINES["A"], SPANISH["A"]).copy()
        img[y:y + h, x:x + w] = 255
        f2 = Frame(img, 0, 0, (0, 0, W, H))
        p._mask_aside(f2)
        assert int(f2.image[y + h // 2, x + w // 2].max()) == 0
        assert int(f2.image[RECT[1] + RECT[3] // 2, :].max()) > 200      # el texto del juego sigue ahí
        assert any(_ov(r, it.aside) > 0.5 for r in p._drawn_regions(time.monotonic()))
        assert not any(_ov(r, RECT) > 0.2 for r in p._drawn_regions(time.monotonic()))


def test_an_ended_cutscene_line_is_removed_even_if_the_capture_only_sees_our_spanish(tmp_path):
    from a11y.capture import Frame

    p = _pipeline(tmp_path, True)
    st = TextStyle((20, 20, 24), (235, 235, 235), 34)
    p._last_items = [TranslatedItem(LINES["A"], LINES["A"], SPANISH["A"], RECT, st, role="dialogue", instant=True)]
    p._translations[LINES["A"]] = SPANISH["A"]
    p._cine_prev = {LINES["A"]}
    p._last_small = np.zeros((10, 10), np.uint8)
    p.cutscenes.watch = lambda *a, **k: []          # la frase ya no se mantiene (duró lo que la otra vez)
    frame = Frame(ours_over(LINES["A"], SPANISH["A"]), 0, 0, (0, 0, W, H))
    assert p._cine_watch(frame, small(frame.image), [RECT]) is None
    assert p._last_items == [] and p._last_small is None   # se quita y se vuelve a mirar qué hay debajo


def test_after_a_press_the_app_looks_under_its_own_translation(tmp_path):
    p = _pipeline(tmp_path, True)
    st = TextStyle((20, 20, 24), (235, 235, 235), 34)
    old = TranslatedItem(LINES["A"], LINES["A"], SPANISH["A"], RECT, st, role="dialogue")
    p._translations[LINES["A"]] = SPANISH["A"]
    p._last_items = [old]
    now = time.monotonic()
    p._note_drawn([old], now - 1.0)
    read = [(SPANISH["A"], RECT, st)]                 # la captura ve nuestro español
    p.input_watch.last_press = now - 2.0             # (pulsó antes de que se pusiera)
    assert [d[0] for d in p._drop_own_output(read)] == [LINES["A"]]   # sigue la frase de debajo
    p.input_watch.last_press = now - 0.5             # ha pulsado después: debajo puede haber otra frase
    assert p._drop_own_output(read) == []            # se quita un momento para ver el texto del juego
    assert p._take_dropped() == [LINES["A"]]          # y el overlay la quita ya, sin esperar a otra lectura


def test_our_translation_does_not_keep_itself_alive_forever(tmp_path):
    """La captura ve nuestra traducción y debajo ya no hay nada (otra ventana, la frase se fue sin pulsar): la app
    no puede seguir creyendo que la frase sigue ahí solo porque ve su propio español."""
    from a11y.layers.translation import OWN_KEEP

    p = _pipeline(tmp_path, True)
    st = TextStyle((20, 20, 24), (235, 235, 235), 34)
    old = TranslatedItem(LINES["A"], LINES["A"], SPANISH["A"], RECT, st, role="dialogue")
    p._translations[LINES["A"]] = SPANISH["A"]
    p._last_items = [old]
    now = time.monotonic()
    p._note_drawn([old], now - OWN_KEEP - 1.0)
    p._read_at[LINES["A"]] = now - OWN_KEEP - 1.0
    assert p._drop_own_output([(SPANISH["A"], RECT, st)]) == []
    assert p._take_dropped() == [LINES["A"]] and p._last_small is None   # fuera, y se mira qué hay de verdad


def test_a_press_rereads_even_if_our_translation_hides_the_change(tmp_path):
    p = _pipeline(tmp_path, True)
    now = time.monotonic()
    p._drawn_at = {LINES["A"]: now - 1.0}
    assert not p._pressed_under_us()                 # nadie ha pulsado desde que se puso
    p.input_watch.last_press = now - 0.5
    assert p._pressed_under_us()                     # ha pulsado: la frase nueva puede estar debajo, se lee
    assert not p._pressed_under_us()                 # una vez por pulsación
    p.filter_own_output, p._overlay_in_capture = False, 0.0
    p.input_watch.last_press = time.monotonic()
    assert not p._pressed_under_us()                 # si la captura no nos ve, el cambio ya se ve solo


def test_overlay_removes_what_the_pipeline_drops_right_away():
    from PySide6.QtWidgets import QApplication

    from a11y.config import OverlayConfig
    from a11y.layers.translation import StepResult
    from a11y.ui.overlay import InplaceOverlay

    QApplication.instance() or QApplication([])
    ov = InplaceOverlay(OverlayConfig(mode="inplace"))
    st = TextStyle((20, 20, 24), (235, 235, 235), 34)
    it = TranslatedItem(LINES["A"], LINES["A"], SPANISH["A"], RECT, st, role="dialogue")
    ov.update_result(StepResult(items=[it]))
    assert LINES["A"] in ov.entries
    ov.update_result(StepResult(items=[], changed=False))   # imagen "quieta": antes se quedaba para siempre
    assert LINES["A"] in ov.entries
    ov.update_result(StepResult(items=[], changed=False, drop=[LINES["A"]]))
    assert LINES["A"] not in ov.entries


def _ov(a, b):
    from a11y.layers.translation import _rect_overlap

    return _rect_overlap(a, b)


def test_a_clean_background_is_never_taken_from_where_our_translation_is_drawn(tmp_path):
    """Si la captura ve el overlay, el fondo limpio sacado de donde está nuestra traducción llevaría restos de ella
    (y, repetido, se emborronaría): solo vale uno sacado antes, con la imagen limpia; si no lo hay, recuadro opaco."""
    from a11y.capture import Frame

    p = _pipeline(tmp_path, True)
    st = TextStyle((36, 36, 36), (235, 235, 235), 34)
    it = TranslatedItem(LINES["A"], LINES["A"], SPANISH["A"], RECT, st, role="dialogue")
    clean = Frame(scene(LINES["A"]), 0, 0, (0, 0, W, H))
    p._attach_plates([it], clean)                     # aún no hay nada nuestro dibujado: fondo limpio
    assert st.plate is not None
    good = st.plate.copy()
    p._note_drawn([it], time.monotonic())             # ya está puesta y la captura la ve
    p._attach_plates([], clean)                       # un momento sin ella (se quitó para mirar debajo)
    st2 = TextStyle((36, 36, 36), (235, 235, 235), 34)
    it2 = TranslatedItem(LINES["A"], LINES["A"], SPANISH["A"], RECT, st2, role="dialogue")
    dirty = Frame(ours_over(LINES["A"], SPANISH["A"]), 0, 0, (0, 0, W, H))
    p._attach_plates([it2], dirty)
    assert st2.plate is not None and np.array_equal(st2.plate, good)   # el de antes, no uno sacado del español
    other = TranslatedItem(LINES["B"], LINES["B"], SPANISH["B"], RECT, TextStyle((36, 36, 36), (235, 235, 235), 34),
                           role="dialogue")
    p._attach_plates([other], dirty)
    assert other.style.plate is None                  # sin fondo limpio de antes: recuadro opaco, tapa entero


def test_the_complete_sentence_is_kept_even_if_it_vanishes_right_away(tmp_path):
    """Una frase que termina de escribirse y desaparece enseguida: la imagen con la frase COMPLETA se guarda (antes
    se perdía si caía en el mismo tramo que la siguiente)."""
    mem = CutsceneMemory(tmp_path, "fast2")
    fr = (0, 0, W, H)
    mem.keep_frame(scene(LINES["A"], 0.95), fr, 10.0)
    mem.keep_frame(scene(LINES["A"]), fr, 10.05)       # completa...
    mem.keep_frame(scene(""), fr, 10.12)               # ... y se va
    mem.keep_frame(scene(LINES["B"], 0.2), fr, 10.2)
    mem.keep_frame(scene(LINES["B"]), fr, 10.7)
    mem.jobs.append({"run": ["x", "y"], "t0": 0.0, "t1": 20.0})
    job = mem.take_job()
    imgs = [cv2.imdecode(f[1], cv2.IMREAD_COLOR).astype(int) for f in job["frames"]]
    assert any(float(np.abs(im - scene(LINES["A"]).astype(int)).mean()) < 2 for im in imgs)


def test_half_written_sentences_are_replaced_by_the_complete_one(tmp_path):
    """"Ayer fui" y "Ayer fui a mi casa": se borra la de a medias (y su recorte) y en la cinemática queda la completa.
    Al repetirse, en cuanto empieza a salir se reconoce la completa."""
    from pathlib import Path

    from a11y.layers.cutscene import grows_into

    assert grows_into("Why go this fa", "Why go this far?")
    assert grows_into("Prosecutor's Building - 12th", "Prosecutor's Building - 12th Floor Hallway")
    assert grows_into("Th-That rnay be tr", "Th-That may be true, but why...?")     # con un error del OCR
    assert not grows_into("Nobody heard the shot", LINES["A"])
    mem = CutsceneMemory(tmp_path, "half")
    watch = Watch()
    fr = (0, 0, W, H)
    half = LINES["A"][:18]
    # en directo la frase desapareció a medias (se grabó "The night of the m"); otra vez, entera
    mem.observe([item(half, 1.0)], small(scene(LINES["A"], 18 / len(LINES["A"]))), fr, 1.5, watch)
    mem.observe([item(LINES["B"], 3.0)], small(scene(LINES["B"])), fr, 3.5, watch)
    mem.observe([item(LINES["C"], 5.0)], small(scene(LINES["C"])), fr, 5.5, watch)
    mem.tick(30.0)
    assert [mem.shots[s].key for s in mem.runs[0]] == [half, LINES["B"], LINES["C"]]
    mem.observe([item(LINES["A"], 40.0)], small(scene(LINES["A"])), fr, 40.5, watch)
    mem.observe([item(LINES["B"], 42.0)], small(scene(LINES["B"])), fr, 42.5, watch)
    mem.tick(80.0)
    keys = {s.key for s in mem.shots.values()}
    assert half not in keys and LINES["A"] in keys                          # la de a medias, fuera
    assert not (Path(tmp_path) / "half" / f"{shot_id(half)}.png").exists()   # también su recorte
    assert all(mem.shots[s].key != half for r in mem.runs for s in r)
    assert [mem.shots[s].key for s in mem.runs[0]] == [LINES["A"], LINES["B"], LINES["C"]]
    # al repetirse: con las primeras letras se reconoce la COMPLETA (su traducción sale entera de golpe)
    again = CutsceneMemory(tmp_path, "half")
    hits = again.watch(small(scene(LINES["A"], 0.45)), fr, 200.0)
    assert [h.key for h in hits] == [LINES["A"]]


def test_memory_already_on_disk_is_cleaned_when_loaded(tmp_path):
    mem = CutsceneMemory(tmp_path, "disk")
    watch = Watch()
    fr = (0, 0, W, H)
    half = LINES["A"][:18]
    mem.observe([item(half, 1.0)], small(scene(LINES["A"], 18 / len(LINES["A"]))), fr, 1.5, watch)
    mem.observe([item(LINES["B"], 3.0)], small(scene(LINES["B"])), fr, 3.5, watch)
    mem.tick(30.0)
    # (una versión anterior guardaba también la completa por separado, en otra cinemática)
    full = item(LINES["A"], 50.0)
    mem._store(full, small(scene(LINES["A"])), fr)
    mem.runs.append([shot_id(LINES["A"]), shot_id(LINES["C"])])
    mem._dirty = True
    mem.save(force=True)
    again = CutsceneMemory(tmp_path, "disk")
    assert half not in {s.key for s in again.shots.values()}
    assert [again.shots[s].key for s in again.runs[0] if s in again.shots] == [LINES["A"], LINES["B"]]


def test_two_lines_that_start_the_same_are_not_confused(tmp_path):
    """"The night of the murder…" y "Then the lights went out.": con 2-3 letras son iguales. Gana la que coincide en
    más letras y, si no, la que toca; la que ya salió entera no vuelve por coincidir solo su principio."""
    mem = CutsceneMemory(tmp_path, "same")
    watch = Watch()
    fr = (0, 0, W, H)
    mem.observe([item(LINES["A"], 1.0)], small(scene(LINES["A"])), fr, 1.5, watch)
    mem.observe([item(LINES["C"], 3.0)], small(scene(LINES["C"])), fr, 3.5, watch)
    mem.observe([item(LINES["B"], 5.0)], small(scene(LINES["B"])), fr, 5.5, watch)
    mem.tick(30.0)
    assert [mem.shots[s].key for s in mem.runs[0]] == [LINES["A"], LINES["C"], LINES["B"]]
    assert [h.key for h in mem.watch(small(scene(LINES["A"])), fr, 100.0)] == [LINES["A"]]
    for frac in (0.15, 0.3, 0.5, 0.8):
        hits = mem.watch(small(scene(LINES["C"], frac)), fr, 101.0 + frac)
        assert [h.key for h in hits] == [LINES["C"]], frac


def test_the_recorder_keeps_images_without_waiting_for_the_ocr(tmp_path):
    from a11y.capture import Frame

    frames = [scene(LINES["A"], f) for f in (0.2, 0.4, 0.6, 0.8, 1.0)] + [scene("")] + [scene(LINES["B"], 0.3)]
    t0 = time.monotonic()

    class G:
        def grab(self):
            i = min(len(frames) - 1, int((time.monotonic() - t0) / 0.08))
            return Frame(frames[i].copy(), 0, 0, (0, 0, W, H))

        def close(self):
            pass

    p = _pipeline(tmp_path, False)
    p.recorder_grabber = G
    p.start_recorder()
    assert p.recording()
    time.sleep(0.8)              # el OCR no ha leído nada: la grabadora va por su cuenta
    p.stop_recorder()
    p.cutscenes.jobs.append({"run": ["x", "y"], "t0": 0.0, "t1": time.monotonic() + 1})
    job = p.cutscenes.take_job()
    imgs = [cv2.imdecode(f[1], cv2.IMREAD_COLOR).astype(int) for f in job["frames"]]
    # entre ellas, la frase COMPLETA, aunque solo estuvo un momento antes de irse
    assert any(float(np.abs(im - scene(LINES["A"]).astype(int)).mean()) < 2 for im in imgs)
