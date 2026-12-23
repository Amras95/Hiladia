"""Tests del glosario: aprendizaje de términos y protección durante la traducción."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from a11y.capture import Frame
from a11y.config import TranslationConfig
from a11y.glossary import Glossary, GlossaryView, TermProtector, extract_candidates, game_id_for
from a11y.layers.translation import TranslationPipeline
from a11y.ocr import OcrEngine, OcrLine
from a11y.translate import TranslationCache, TranslationService, Translator

DICT = {"Date": "Fecha", "date": "fecha", "Somnium": "Somnio", "entered": "entró en", "the": "el",
        "with": "con", "is": "es", "dangerous": "peligroso", "We": "Nosotros", "need": "necesitamos",
        "to": "a", "find": "encontrar", "Where": "Dónde", "Let's": "Fijemos", "set": "", "a": "una"}


class NaiveTranslator(Translator):
    """Traduce palabra a palabra: comete justo el error que el glosario debe evitar ("Date" -> "Fecha")."""

    name = "naive"

    def __init__(self):
        self.sent: list[str] = []

    def translate_many(self, texts, src, tgt):
        self.sent.extend(texts)
        return [re.sub(r"[\w']+", lambda m: DICT.get(m.group(), m.group()), t) for t in texts]


class XmlTranslator(NaiveTranslator):
    """Como DeepL con ignore_tags: no toca lo que va dentro de <keep>."""

    name = "xml"
    supports_xml_keep = True

    def translate_many(self, texts, src, tgt):
        self.sent.extend(texts)
        out = []
        for t in texts:
            parts = re.split(r"(<keep>.*?</keep>)", t)
            out.append("".join(p if p.startswith("<keep>") else
                               re.sub(r"[\w']+", lambda m: DICT.get(m.group(), m.group()), p) for p in parts))
        return out


class LossyTranslator(NaiveTranslator):
    """Se 'come' los pseudo-nombres para probar el plan B."""

    name = "lossy"

    def translate_many(self, texts, src, tgt):
        self.sent.extend(texts)
        return [re.sub(r"Zor\w+|Vex\w+", "???", t) for t in texts]


def make(tmp_path: Path, threshold: int = 3) -> GlossaryView:
    return GlossaryView(Glossary(tmp_path / "g.sqlite"), "somnium", threshold=threshold)


# ------------------------------------------------------------------ extracción
def test_extract_names_and_concepts():
    terms = {c.term: c.strong for c in extract_candidates("Kaname Date entered the Somnium with Aiba.")}
    # "Kaname" empieza la frase: el nombre completo es evidencia débil, "Date" (en medio) fuerte
    assert terms == {"Kaname Date": False, "Date": True, "Somnium": True, "Aiba": True}
    # Títulos y nombres de objetos en Mayúscula Inicial no enseñan nada (antes protegía "Blowtorch")
    assert extract_candidates("Kaname Date") == []
    assert extract_candidates("Used Blowtorch") == [] and extract_candidates("Winter Wing Photo") == []
    strong = {c.term for c in extract_candidates("Kaname Date, Agent of the AIS.") if c.strong}
    assert "Date" in strong and "Date Agent" not in strong  # la coma corta el nombre
    assert "Von Karma" in {c.term for c in extract_candidates("We lost to Von Karma again.")}
    assert {c.term: c.strong for c in extract_candidates("Follow Kaname Date.")} == {
        "Follow Kaname Date": False, "Kaname Date": True}
    assert extract_candidates("Press Start to continue.") == []
    assert extract_candidates("MAIN MENU · OPTIONS") == []
    assert {c.term for c in extract_candidates("The Kingdom of Hyrule needs you.")} == {"Kingdom of Hyrule"}
    # Mayúscula solo por empezar frase: evidencia débil
    assert [(c.term, c.strong) for c in extract_candidates("Somnium is dangerous.")] == [("Somnium", False)]


# ------------------------------------------------------------------ aprendizaje
def test_learns_after_threshold_distinct_texts(tmp_path):
    g = make(tmp_path)
    assert g.observe(["We need to enter the Somnium now."]) == []
    assert g.observe(["We need to enter the Somnium now."]) == []  # mismo texto: no cuenta
    assert g.observe(["The Somnium is unstable."]) == []
    assert g.observe(["Get out of the Somnium!"]) == ["Somnium"]
    assert "Somnium" in g.protector().terms


def test_lowercase_evidence_blocks_common_words(tmp_path):
    g = make(tmp_path)
    for t in ["Ask Date about it.", "Talk to Date later.", "Call Date again.",
              "Let's set a date.", "What's the date today?"]:
        g.observe([t])
    assert "Date" not in g.protector().terms
    # pero el nombre completo sí se aprende
    for t in ["I am Kaname Date.", "Kaname Date is an agent.", "Follow Kaname Date."]:
        g.observe([t])
    assert "Kaname Date" in g.protector().terms


def test_ignored_and_manual_terms(tmp_path):
    g = make(tmp_path)
    g.glossary.set_term("somnium", "Somnium", status="ignored")
    for t in ["Into the Somnium.", "Leave the Somnium.", "Inside the Somnium."]:
        g.observe([t])
    assert "Somnium" not in g.protector().terms
    g.glossary.set_term("somnium", "Psync", "Psincronización")
    assert g.protector().terms["Psync"] == "Psincronización"
    data = g.glossary.export_json("somnium")
    other = Glossary(tmp_path / "other.sqlite")
    assert other.import_json("x", data) == 2
    assert other.protector("x").terms == {"Psync": "Psincronización"}


def test_game_id():
    assert game_id_for("AI_TheSomniumFiles.exe", "AI: The Somnium Files") == "AI_TheSomniumFiles"
    assert game_id_for("", "Mi juego") == "Mi juego"


# ------------------------------------------------------------------ protección
def test_protector_placeholders_roundtrip():
    prot = TermProtector({"Kaname Date": None, "Date": None, "Psync": "Psincronización"})
    prep = prot.prepare("Kaname Date used Psync on Date.")
    assert "Kaname" not in prep.text and "Psync" not in prep.text
    assert prep.restore(prep.text) == "Kaname Date used Psincronización on Date."
    assert prot.terms_in("Updated the data") == []  # respeta límites de palabra


def test_service_keeps_names_untranslated(tmp_path):
    g = make(tmp_path)
    g.glossary.set_term("somnium", "Kaname Date", status="learned")
    g.glossary.set_term("somnium", "Somnium", status="learned")
    tr = NaiveTranslator()
    svc = TranslationService(tr, TranslationCache(tmp_path / "c.sqlite"), "en", "es", g)
    out = svc.translate(["Kaname Date entered the Somnium"])["Kaname Date entered the Somnium"]
    assert out.startswith("Kaname Date entró en el Somnium")
    assert "Fecha" not in out
    # sin glosario el traductor ingenuo comete el error
    plain = TranslationService(NaiveTranslator(), None, "en", "es")
    assert "Fecha" in plain.translate(["Kaname Date entered the Somnium"])["Kaname Date entered the Somnium"]


def test_service_xml_mode_and_fallback(tmp_path):
    g = make(tmp_path)
    g.glossary.set_term("somnium", "Somnium", status="learned")
    xml = XmlTranslator()
    svc = TranslationService(xml, None, "en", "es", g)
    assert svc.translate(["the Somnium is dangerous & dark"]) == {
        "the Somnium is dangerous & dark": "el Somnium es peligroso & dark"}
    assert "<keep>Somnium</keep>" in xml.sent[0] and "&amp;" in xml.sent[0]

    lossy = LossyTranslator()
    svc = TranslationService(lossy, None, "en", "es", g)
    svc.translate(["the Somnium is dangerous"])
    assert svc.stats.unprotected_fallback == 1
    assert lossy.sent[-1] == "the Somnium is dangerous"  # reintento sin marcadores


def test_cache_key_changes_when_term_is_learned(tmp_path):
    g = make(tmp_path)
    cache = TranslationCache(tmp_path / "c.sqlite")
    svc = TranslationService(NaiveTranslator(), cache, "en", "es", g)
    assert svc.translate(["Ask Date"]) == {"Ask Date": "Ask Fecha"}
    g.glossary.set_term("somnium", "Date")
    assert svc.cached(["Ask Date"]) == {}  # la traducción vieja ya no sirve
    assert svc.translate(["Ask Date"]) == {"Ask Date": "Ask Date"}


# ------------------------------------------------------------------ pipeline
class ScriptOcr(OcrEngine):
    def __init__(self, texts):
        self.texts = list(texts)

    def recognize(self, image_bgr):
        t = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        return [OcrLine(t, 10, 10, 600, 28, 0.95)]


class NoiseGrabber:
    def __init__(self):
        self.i = 0

    def grab(self):
        self.i += 1
        img = np.random.default_rng(self.i).integers(0, 255, (120, 320, 3), dtype=np.uint8)
        return Frame(img, 0, 0, (0, 0, 320, 120))

    def close(self):
        pass


def test_pipeline_learns_while_playing(tmp_path):
    lines = ["Date entered the Somnium", "We need the Somnium", "Where is the Somnium", "Date entered the Somnium"]
    script = [t for t in lines for _ in range(2)]  # cada texto se lee dos veces (estabilidad)
    g = make(tmp_path)
    p = TranslationPipeline(NoiseGrabber(), ScriptOcr(script),
                            TranslationService(NaiveTranslator(), TranslationCache(tmp_path / "c.sqlite"),
                                               "en", "es", g),
                            TranslationConfig(ignore_dimmed=False, stability_passes=2))
    results = [p.step() for _ in range(len(script))]
    first = results[1].items[0].translation
    assert first == "Fecha entró en el Somnio"        # aún no sabe nada
    assert results[5].learned == ["Somnium"]           # tercera frase distinta con "Somnium"
    assert results[5].items[0].translation == "Dónde es el Somnium"
    assert results[7].items[0].translation == "Fecha entró en el Somnium"  # se retradujo con el término


def test_common_words_and_items_are_not_protected(tmp_path):
    import pytest
    pytest.importorskip("wordfreq")
    g = make(tmp_path)
    for t in ["You found an Iron Sword and a Potion.", "Equip the Iron Sword now, then drink a Potion.",
              "Sell the Iron Sword or keep the Potion?", "Give Iris the Iron Sword."]:
        g.observe([t])
    terms = g.protector().terms
    assert "Iron Sword" not in terms and "Potion" not in terms  # objetos: mejor traducirlos
    assert "Iris" not in terms                                    # palabra común sin más pistas


def test_common_word_learned_as_part_of_a_known_name(tmp_path):
    g = make(tmp_path)
    for t in ["I am Kaname Date.", "Follow Kaname Date.", "Meet Kaname Date there."]:
        g.observe([t])
    assert "Kaname Date" in g.protector().terms
    for t in ["Wait, Date!", "Where did Date go?", "Only Date knows."]:
        g.observe([t])
    assert "Date" in g.protector().terms  # "Date" a secas también, porque es parte de "Kaname Date"


def test_repeated_text_does_not_lock_other_instance(tmp_path):
    """Con la app abierta dos veces, releer un texto ya visto en una no puede dejar bloqueado el glosario de la otra."""
    path = tmp_path / "g.sqlite"
    a, b = Glossary(path), Glossary(path)
    b._db.execute("PRAGMA busy_timeout=100")
    try:
        a.observe("G", ["Talk to Kaname Date now."], 3)
        a.observe("G", ["Talk to Kaname Date now."], 3)  # repetido: no hay nada nuevo que guardar
        b.record_lines("G", ["Otra frase"])
        assert b.lines("G") == ["Otra frase"]
    finally:
        a.close()
        b.close()
