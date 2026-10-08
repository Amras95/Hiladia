"""Mucho texto en pantalla (webs, MMO): releer solo lo que cambia, seguir el scroll, chats y columnas."""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from a11y.capture import Frame  # noqa: E402
from a11y.config import TranslationConfig  # noqa: E402
from a11y.layers.translation import TranslationPipeline, _small_gray, split_columns  # noqa: E402
from a11y.ocr import OcrEngine, OcrLine, group_lines  # noqa: E402
from a11y.translate import TranslationService, Translator  # noqa: E402


class Echo(Translator):
    name = "echo"

    def translate_many(self, texts, src, tgt):
        return [f"ES {t}" for t in texts]


class RegionOcr(OcrEngine):
    reads_regions = True

    def recognize(self, img):
        return []


MSGS = ["hello there", "need a healer", "selling iron ore", "who is up for the raid", "brb", "thanks all",
        "anyone at the gate", "lol", "group for the dungeon", "gg", "where is the inn", "see you tomorrow",
        "nice drop", "ok"]


def page(chat_off=0, scroll=0):
    img = np.full((720, 1280, 3), 235, np.uint8)
    for i in range(10):   # columna principal (con scroll)
        y = 80 + i * 40 - scroll
        if 40 < y < 680:
            cv2.putText(img, f"Main column line number {i} with text", (40, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                        (20, 20, 20), 2, cv2.LINE_AA)
    cv2.rectangle(img, (850, 300), (1270, 710), (25, 25, 30), -1)   # chat
    for i in range(12):
        y = 330 + i * 30
        cv2.putText(img, f"[Guild] Aldo: {MSGS[i + chat_off]}", (870, y), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (220, 220, 200), 1, cv2.LINE_AA)
    return img


def _pipe():
    p = TranslationPipeline(None, RegionOcr(), TranslationService(Echo(), None, "en", "es"), TranslationConfig())
    return p


def _read_of(img_lines):
    return [(t, r, None) for t, r in img_lines]


def _plan(prev_img, cur_img, read):
    p = _pipe()
    p._last_gray = cv2.cvtColor(prev_img, cv2.COLOR_BGR2GRAY)
    frame = Frame(cur_img, 0, 0, (0, 0, 1280, 720))
    return p._plan_read(_small_gray(prev_img), _small_gray(cur_img), frame,
                        cv2.cvtColor(cur_img, cv2.COLOR_BGR2GRAY), read)


MAIN = [(f"Main column line number {i} with text", (40, 62 + i * 40, 520, 24)) for i in range(10)]
CHAT = [(f"[Guild] Aldo: {MSGS[i]}", (870, 316 + i * 30, 300, 20)) for i in range(12)]


def test_nothing_changed_nothing_is_read():
    kept, regions = _plan(page(), page(), _read_of(MAIN + CHAT))
    assert regions == [] and len(kept) == len(MAIN + CHAT)


def test_a_new_chat_line_only_reads_the_bottom_of_the_chat():
    kept, regions = _plan(page(0), page(1), _read_of(MAIN + CHAT))
    assert len(regions) == 1
    x, y, w, h = regions[0]
    assert y > 560 and h < 200 and x >= 800               # solo la franja nueva de abajo del chat
    old = dict(CHAT)
    moved = [k for k in kept if k[0].startswith("[Guild]")]
    assert len(moved) >= 9 and all(r[1] == old[t][1] - 30 for t, r, _ in moved)   # han subido una línea
    assert all(k in kept for k in _read_of(MAIN))          # la columna principal ni se toca


def test_scrolled_page_moves_what_was_read():
    kept, regions = _plan(page(0, 0), page(0, 80), _read_of(MAIN))
    main = {t: r for t, r, _ in kept}
    assert main["Main column line number 5 with text"][1] == 62 + 5 * 40 - 80
    assert all(r[1] > 450 for r in regions)                 # solo lo que entra por abajo


def test_chat_messages_are_not_one_paragraph():
    lines = [OcrLine(f"[Guild] Aldo: message {i}.", 870, 316 + i * 30, 300, 22, 0.95) for i in range(4)]
    lines.insert(1, OcrLine("Brina: ok see you there", 870, 331, 300, 22, 0.95))
    lines = sorted(lines, key=lambda l: l.y)
    assert len(group_lines(lines)) == len(lines)
    # una frase normal en dos líneas sigue siendo una
    two = [OcrLine("The ancient gate has been sealed for a", 100, 500, 700, 30, 0.95),
           OcrLine("thousand years.", 100, 536, 300, 30, 0.95)]
    assert len(group_lines(two)) == 1


def test_two_panels_read_as_one_line_are_split():
    img = np.full((60, 1280, 3), 235, np.uint8)
    cv2.putText(img, "end of the sentence here.", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (20, 20, 20), 2)
    cv2.rectangle(img, (760, 0), (1279, 59), (25, 25, 30), -1)
    cv2.putText(img, "[Guild] Aldo: hello", (800, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (220, 220, 200), 2)
    line = OcrLine("end of the sentence here. [Guild] Aldo: hello", 20, 15, 1060, 32, 0.95)
    parts = split_columns(img, line)
    assert [p.text for p in parts] == ["end of the sentence here.", "[Guild] Aldo: hello"]
    assert parts[1].x >= 760
    # una frase normal (sin hueco) no se parte
    img2 = np.full((60, 1280, 3), 235, np.uint8)
    cv2.putText(img2, "a normal long sentence with words all the way", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                (20, 20, 20), 2)
    line2 = OcrLine("a normal long sentence with words all the way", 20, 15, 700, 32, 0.95)
    assert len(split_columns(img2, line2)) == 1


def test_with_instant_text_the_quick_translation_is_skipped():
    class Slow(Translator):
        name = "deepl"

        def __init__(self):
            self.got = []

        def translate_many(self, texts, src, tgt):
            self.got += texts
            return [f"BUENA {t}" for t in texts]

    class Local(Translator):
        name = "local"

        def __init__(self):
            self.got = []

        def translate_many(self, texts, src, tgt):
            self.got += texts
            return [f"rápida {t}" for t in texts]

    good, quick = Slow(), Local()
    svc = TranslationService(good, None, "en", "es", None, None, quick)
    svc.defer_fast = True
    assert svc.translate(["Hello there", "Open the door"]) == {}     # aún nada: va directo a la buena
    assert quick.got == []                                             # la rápida ni se calcula
    import time
    for _ in range(100):
        if not svc.pending_upgrades and not svc.upgrading("Open the door"):
            break
        time.sleep(0.02)
    up = svc.pop_upgrades()
    assert up == {"Hello there": "BUENA Hello there", "Open the door": "BUENA Open the door"}
    assert good.got[:2] == ["Hello there", "Open the door"]           # en orden de lectura
    svc.close()


def test_poor_font_matches_fall_back_to_the_main_game_font(tmp_path):
    import pytest

    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from a11y.ui.fontmatch import FontMatch, FontMatcher

    m = FontMatcher("juego", tmp_path / "f.json")
    m.matches = {"h3-fg222-bgd": FontMatch("Segoe UI", False, 1.0, 0.0, 0.85),
                 "h4-fg222-bgd": FontMatch("Segoe UI", False, 1.0, 0.0, 0.83),
                 "h6-fg411-bgd": FontMatch("Bahnschrift Light", False, 1.0, 0.0, 0.32),
                 "h5-fg555-bgd": FontMatch("Rockwell", False, 1.0, 0.0, 0.74)}
    assert m.get("h6-fg411-bgd").family == "Segoe UI"                 # 0,32: no vale, la principal
    assert m.get("h6-fg411-bgd", allow_any=False) is None              # (botones: la normal)
    assert m.get("h5-fg555-bgd").family == "Segoe UI"                 # 0,74 a otra letra: la principal
    assert m.get("h3-fg222-bgd").family == "Segoe UI"
    m.close() if hasattr(m, "close") else None
