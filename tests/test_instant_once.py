""""De golpe": la traducción se prepara sin enseñarla (la buena, su letra y su fondo) y se pone una sola vez."""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from a11y.config import OverlayConfig  # noqa: E402
from a11y.layers.translation import StepResult, TextStyle, TranslatedItem  # noqa: E402
from a11y.ui import overlay as ov_mod  # noqa: E402

app = QApplication.instance() or QApplication([])


def _overlay(monkeypatch, **kw):
    clock = [100.0]
    monkeypatch.setattr(ov_mod.time, "monotonic", lambda: clock[0])
    ov = ov_mod.InplaceOverlay(OverlayConfig(mode="inplace", instant_text=True, **kw))
    ov.resize(800, 600)
    return ov, clock


def _item(key, tr, rect=(10, 10, 300, 30), style=None, **kw):
    return TranslatedItem(key, key, tr, rect, role="dialogue", style=style, **kw)


def test_the_quick_one_is_never_shown_while_the_good_one_is_on_its_way(monkeypatch):
    ov, clock = _overlay(monkeypatch)
    ov.update_result(StepResult(items=[_item("Hello there", "Hola ahí", provisional=True)]))
    e = ov.entries["Hello there"]
    clock[0] += 3.0                                      # antes se enseñaba la rápida a los 2 s
    assert ov._held(e, clock[0])
    ov.update_result(StepResult(items=[_item("Hello there", "Hola, ¿qué tal?")]))
    assert not ov._held(e, clock[0]) and e.ready_at == clock[0] and e.item.translation == "Hola, ¿qué tal?"
    # si la buena no llega nunca, al final se pone la rápida (mejor que nada)
    ov.update_result(StepResult(items=[_item("Bye", "Adiós", (10, 80, 100, 30), provisional=True)]))
    clock[0] += ov_mod.HOLD_MAX + 0.01
    assert not ov._held(ov.entries["Bye"], clock[0])


def test_once_shown_its_text_and_look_do_not_change(monkeypatch):
    ov, clock = _overlay(monkeypatch)
    st1 = TextStyle(bg=(20, 20, 20), fg=(255, 255, 255), line_h=30, sig="a")
    ov.update_result(StepResult(items=[_item("Where is Mizuki?", "¿Dónde está Mizuki?", style=st1)]))
    e = ov.entries["Where is Mizuki?"]
    assert not ov._held(e, clock[0])
    clock[0] += 0.5
    st2 = TextStyle(bg=(60, 30, 30), fg=(250, 250, 250), line_h=33, sig="a")
    ov.update_result(StepResult(items=[_item("Where is Mizuki?", "¿Dónde se encuentra Mizuki?", style=st2)]))
    assert e.item.translation == "¿Dónde está Mizuki?" and e.item.style is st1
    # la misma frase leída con una letra distinta: se queda lo mismo (sin fundido ni otra traducción)
    ov.update_result(StepResult(items=[_item("Where is Mizukl?", "¿Dónde está Mizukl?", style=st2)]))
    e2 = ov.entries["Where is Mizukl?"]
    assert e2 is e and e2.item.translation == "¿Dónde está Mizuki?" and e2.item.style is st1
    assert "Where is Mizuki?" not in ov.entries


def test_it_waits_for_the_game_font_before_showing(monkeypatch):
    ov, clock = _overlay(monkeypatch)

    class Matcher:
        matches: dict = {}

        def get(self, sig, allow_any=True):
            return self.matches.get(sig)

    ov.font_matcher = Matcher()
    st = TextStyle(bg=(0, 0, 0), fg=(255, 255, 255), line_h=30, sig="s1")
    ov.update_result(StepResult(items=[_item("Good morning everyone", "Buenos días a todos", style=st)]))
    e = ov.entries["Good morning everyone"]
    assert ov._held(e, clock[0])                         # la letra aún se está buscando
    clock[0] += 0.3
    Matcher.matches["s1"] = None                         # búsqueda terminada (sin una parecida): ya se sabe
    assert not ov._held(e, clock[0])


def test_translating_hint_only_for_a_real_wait(monkeypatch):
    ov, clock = _overlay(monkeypatch)
    pending = TranslatedItem("Open the gate", "Open the gate", None, (10, 10, 200, 30))
    ov.update_result(StepResult(items=[pending]))
    assert not ov._hint_on(clock[0])                     # recién leída: aún no (parpadearía)
    clock[0] += 0.5
    ov.update_result(StepResult(items=[pending]))
    assert ov._hint_on(clock[0])
    ov.update_result(StepResult(items=[_item("Open the gate", "Abre la puerta", (10, 10, 200, 30))]))
    clock[0] += 0.1
    assert ov._hint_on(clock[0])                         # se quita con un poco de margen
    clock[0] += ov_mod.HINT_LINGER + 0.1
    assert not ov._hint_on(clock[0])
    ov2, clock2 = _overlay(monkeypatch, translating_hint=False)
    ov2.update_result(StepResult(items=[pending]))
    clock2[0] += 1.0
    ov2.update_result(StepResult(items=[pending]))
    assert not ov2._hint_on(clock2[0])


def test_lines_regrouped_into_a_paragraph_keep_their_translation_until_the_new_one(monkeypatch):
    """Dos líneas ya traducidas que una lectura nueva agrupa en un párrafo: siguen las dos hasta que llega la
    traducción del párrafo y entonces se cambian de una vez (sin huecos en inglés mientras)."""
    ov, clock = _overlay(monkeypatch)
    a = _item("The ancient gate has been sealed", "La antigua puerta fue sellada", (10, 10, 400, 30))
    b = _item("for a thousand years by the king.", "por el rey hace mil años.", (10, 44, 400, 30))
    ov.update_result(StepResult(items=[a, b]))
    for e in ov.entries.values():
        assert not ov._held(e, clock[0])
    both = "The ancient gate has been sealed for a thousand years by the king."
    for _ in range(8):                           # 4 s esperando la traducción del párrafo
        clock[0] += 0.5
        ov.update_result(StepResult(items=[_item(both, None, (10, 10, 400, 64))]))
        ov._expire_entries()
    assert {"The ancient gate has been sealed", "for a thousand years by the king."} <= set(ov.entries)
    ov.update_result(StepResult(items=[_item(both, "La antigua puerta fue sellada por el rey hace mil años.",
                                             (10, 10, 400, 64))]))
    assert both in ov.entries
