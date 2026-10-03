"""Volver a una pantalla ya vista: su traducción se pone al momento, sin traducir en directo otra vez."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())

from a11y.config import TranslationConfig  # noqa: E402
from a11y.glossary import Glossary, GlossaryView  # noqa: E402
from a11y.layers.memory import LineMemory  # noqa: E402
from a11y.layers.translation import TranslatedItem, TranslationPipeline  # noqa: E402
from a11y.translate import TranslationCache, TranslationService  # noqa: E402

import sys  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from test_typewriter import FULL, Changing, Local, Script  # noqa: E402


def test_line_memory():
    m = LineMemory([FULL, "Well... we won, for once.", "Options"])
    assert m.complete("Well... we lo") == (FULL, len("wellwelo") / len("wellwelostvonkarmadidarealnumberonus"))
    assert m.complete("Well... we") is None            # dos frases empiezan así: aún no se sabe cuál
    assert m.complete("Opt") is None                     # demasiado corto
    assert m.similar("Well... we lost. Von Karrna did a real number on us.") == FULL   # error del OCR
    assert m.similar("Well... we lost. Von Karma did a real number on them.") is None  # otra frase
    m2 = LineMemory(["You have 3 keys left, detective."])
    assert m2.similar("You have 8 keys left, detective.") is None  # otro número: otra frase


def _session(cache, glossary, texts):
    tr = Local()
    svc = TranslationService(tr, cache, "en", "es", GlossaryView(glossary, "gk12"))
    p = TranslationPipeline(Changing(), Script(texts), svc,
                            TranslationConfig(stability_passes=2, ignore_dimmed=False, change_threshold=0.01))
    return tr, [p.step().items for _ in texts]


def test_revisiting_a_screen_reuses_the_saved_translation(tmp_path):
    cache, gl = TranslationCache(tmp_path / "c.sqlite"), Glossary(tmp_path / "g.sqlite")
    typing = ["Well...", "Well... we", "Well... we lost.", "Well... we lost. Von Karma did", FULL, FULL, FULL]
    _session(cache, gl, typing)                           # primera vez: se traduce
    tr, steps = _session(cache, gl, typing)               # vuelves a la misma pantalla (otra partida)
    assert all(FULL not in t and "Von Karma" not in t for t in tr.sent)   # nada de la frase se retraduce
    partial = steps[2][0]
    assert partial.translation == f"ES[{FULL}]" and not partial.live      # la traducción guardada, ya
    assert 0 < partial.progress < 1                                        # al ritmo al que se escribe
    assert steps[-1][0].translation == f"ES[{FULL}]" and steps[-1][0].progress is None
    tr, steps = _session(cache, gl, ["Well... we lost. Von Karrna did a real number on us."] * 3)  # OCR distinto
    assert tr.sent == [] and steps[0][0].translation == f"ES[{FULL}]"


def test_overlay_reveals_recalled_translation_as_the_game_types(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from a11y.config import OverlayConfig
    from a11y.layers.translation import StepResult
    from a11y.ui import overlay as overlay_mod

    QApplication.instance() or QApplication([])
    clock = [100.0]
    monkeypatch.setattr(overlay_mod.time, "monotonic", lambda: clock[0])
    ov = overlay_mod.InplaceOverlay(OverlayConfig())
    tr = "Bueno... perdimos. Von Karma nos dio una buena paliza."
    ov.update_result(StepResult(items=[TranslatedItem("Well... we lo", "Well... we lo", tr, (100, 900, 600, 40),
                                                      progress=0.3)]))
    clock[0] += 5
    e = next(iter(ov.entries.values()))
    shown = e.visible_chars(clock[0])
    assert 10 < shown < len(tr) * 0.5 and tr[shown - 1] != " "   # solo lo ya escrito, sin cortar palabras
