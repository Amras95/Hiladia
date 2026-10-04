"""Libro de traducciones del juego: lo traducido una vez (con su imagen) no se vuelve a traducir."""
from __future__ import annotations

import numpy as np

from a11y.translate import TranslationCache, TranslationService
from a11y.translate.book import TranslationBook

from tests.test_core import FakeTranslator


def test_book_is_a_text_file_with_images_and_your_corrections_win(tmp_path):
    book = TranslationBook(tmp_path, "AI Somnium")
    assert book.add("Where am I...?", "¿Dónde estoy...?")
    book.attach_image("Where am I...?", np.full((30, 200, 3), 128, np.uint8))
    book.set_mine("I told you, it's Kagami!!!", "¡Te he dicho que es Kagami!")
    assert not book.add("I told you, it's Kagami!!!", "Te dije, es Kagami")   # la tuya no se pisa
    book.save(force=True)
    raw = (tmp_path / "ai_somnium" / "traducciones_en-es.txt").read_text(encoding="utf-8")
    assert "Where am I...?\t¿Dónde estoy...?\tauto\t" in raw and "\ttuya\t" in raw
    again = TranslationBook(tmp_path, "AI Somnium")
    e = again.lookup("Where am I...?")
    assert e.tgt == "¿Dónde estoy...?" and again.image_path(e) is not None
    # una lectura con alguna letra distinta es la misma frase
    assert again.lookup("I told you, it's Kagamil!!").tgt == "¡Te he dicho que es Kagami!"


def test_partial_sentences_are_removed_when_the_whole_one_is_there(tmp_path):
    book = TranslationBook(tmp_path, "g")
    book.add("Ayer fui", "Yesterday I went")
    book.add("Ayer fui a mi casa", "Yesterday I went home")
    book.save(force=True)
    assert [e.src for e in book.entries.values()] == ["Ayer fui a mi casa"]


def test_service_uses_the_book_before_the_translator_and_fills_it(tmp_path):
    tr = FakeTranslator()
    svc = TranslationService(tr, TranslationCache(tmp_path / "c.sqlite"), "en", "es")
    svc.book = TranslationBook(tmp_path, "g")
    assert svc.translate(["The culprit is known as Tearer."]) == {"The culprit is known as Tearer.":
                                                                   "[es] The culprit is known as Tearer."}
    assert len(svc.book) == 1
    svc.book.set_mine("The culprit is known as Tearer.", "Al culpable lo llaman Tearer.")
    calls = len(tr.calls)
    out = svc.translate(["The culprit is known as Tearer", "The cu1prit is known as Tearer."])
    assert set(out.values()) == {"Al culpable lo llaman Tearer."} and len(tr.calls) == calls


def test_editing_the_file_outside_the_app_is_picked_up(tmp_path, monkeypatch):
    from a11y.translate import book as book_mod

    monkeypatch.setattr(book_mod, "RELOAD_EVERY", 0.0)
    b = TranslationBook(tmp_path, "g")
    b.add("Close", "Cerrar")
    b.save(force=True)
    p = tmp_path / "g" / "traducciones_en-es.txt"
    import os
    import time

    p.write_text("Close\tCerrar ventana\ttuya\t\n", encoding="utf-8")
    os.utime(p, (time.time() + 5, time.time() + 5))
    v = b.version
    b.maybe_reload()
    assert b.lookup("Close").tgt == "Cerrar ventana" and b.version > v
