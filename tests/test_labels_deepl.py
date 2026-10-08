"""Botones con icono de tecla, etiquetas largas y DeepL con contexto para las expresiones."""
from __future__ import annotations

import os
import tempfile

import numpy as np

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2  # noqa: E402

from a11y.layers.translation import _gap_after_icon  # noqa: E402
from a11y.ocr.grouping import strip_keycap  # noqa: E402
from a11y.translate.engines import DeepLTranslator  # noqa: E402


def test_strip_keycap():
    assert strip_keycap("R History") == ("History", True)
    assert strip_keycap("GOptions") == ("Options", True)
    assert strip_keycap("OAutoplay") == ("Autoplay", True)
    assert strip_keycap("I think") == ("I think", False)          # una frase, no un botón
    assert strip_keycap("Options") == ("Options", False)
    assert strip_keycap("Episode 3") == ("Episode 3", False)


def _button(with_icon: bool, text: str = "Autoplay") -> np.ndarray:
    img = np.full((40, 200, 3), 50, np.uint8)
    x = 10
    if with_icon:
        cv2.rectangle(img, (4, 6), (30, 34), (235, 235, 235), -1)  # cuadradito de la tecla
        cv2.putText(img, "O", (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (20, 20, 20), 2)
        x = 40
    cv2.putText(img, text, (x, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (240, 240, 240), 2)
    return img


def test_icon_gap_found_only_for_real_icons():
    shift = _gap_after_icon(_button(True), 0, 0, 200, 40, need_filled=True)
    assert shift is not None and 28 <= shift <= 40
    assert _gap_after_icon(_button(False), 0, 0, 200, 40, need_filled=True) is None
    assert _gap_after_icon(_button(False, "Go Back"), 0, 0, 200, 40, need_filled=True) is None


class _Resp:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._payload, self.text = status, payload, text

    def json(self):
        return self._payload


class _Session:
    def __init__(self, reject=()):
        self.bodies = []
        self.reject = set(reject)

    def post(self, url, json=None, **kw):
        self.bodies.append(json)
        if self.reject & set(json):
            return _Resp(400, text="unsupported parameter")
        return _Resp(200, {"translations": [{"text": f"ES:{t}"} for t in json["text"]]})


def test_deepl_sends_context_and_instructions():
    d = DeepLTranslator("k:fx")
    d._session = _Session()
    d.translate_many(["Combined with his confession, the poor guy's goose was well and truly cooked."], "en", "es")
    d.translate_many(["But Gregory still had his ace in the hole, though."], "en", "es")
    first, second = d._session.bodies
    assert "context" not in first
    assert "goose was well and truly cooked" in second["context"]
    assert second["model_type"] == "prefer_quality_optimized"
    assert any("idioms" in i for i in second["custom_instructions"])
    assert second["ignore_tags"] == ["keep"] and second["tag_handling"] == "xml"


def test_deepl_degrades_when_account_rejects_extras():
    d = DeepLTranslator("k:fx")
    d._session = _Session(reject={"custom_instructions"})
    assert d.translate_many(["Hello there, my good friend, how are you?"], "en", "es") == \
        ["ES:Hello there, my good friend, how are you?"]
    assert d._level == 1 and "custom_instructions" not in d._session.bodies[-1]
    d.translate_many(["Second line of the dialogue goes here."], "en", "es")
    assert "context" in d._session.bodies[-1]  # el contexto sigue funcionando


def test_two_line_label_fits_button():
    from PySide6.QtWidgets import QApplication

    from a11y.config import OverlayConfig
    from a11y.ui.overlay import InplaceOverlay

    _app = QApplication.instance() or QApplication([])
    ov = InplaceOverlay(OverlayConfig())
    fit = ov._fit_two_lines("Reproducción automática", cap=110, box_h=40, start_px=24)
    assert fit is not None
    px, _font, br = fit
    assert px >= 11 and br.width() <= 110 and br.height() <= 40 * 1.35


def test_missing_key_is_reported():
    from a11y.config import TranslationConfig
    from a11y.translate import missing_key

    assert missing_key(TranslationConfig(translator="deepl")) == "DeepL"
    assert missing_key(TranslationConfig(translator="deepl", deepl_api_key="abc:fx")) == ""
    assert missing_key(TranslationConfig(translator="local")) == ""
    assert missing_key(TranslationConfig(translator="llm", llm_preset="ollama")) == ""  # en tu PC: sin clave
    assert missing_key(TranslationConfig(translator="llm", llm_preset="groq")) != ""


def test_upgrade_error_is_visible():
    import time

    from a11y.translate import TranslationService, Translator

    class Fast(Translator):
        name = "local"

        def translate_many(self, texts, src, tgt):
            return [f"local:{t}" for t in texts]

    svc = TranslationService(DeepLTranslator(""), None, "en", "es", fast=Fast())
    assert svc.translate(["Hello there"]) == {"Hello there": "local:Hello there"}
    for _ in range(50):
        if svc.upgrade_error:
            break
        time.sleep(0.02)
    svc.close()
    assert "falta la clave" in svc.upgrade_error


def test_deepl_translates_buttons_without_the_dialogue_as_context():
    """Con el diálogo como contexto, el modelo mezclaba la frase de antes con el botón ("Space" → "¡Responde!",
    "Investigation" → "¿Quieres ver la guía? Investigación")."""
    d = DeepLTranslator("k:fx")
    d._session = _Session()
    d.translate_many(["Would you like to view the tutorial before we start?"], "en", "es")
    out = d.translate_many(["Investigation", "Inspecting people and objects will progress the story."], "en", "es")
    assert out == ["ES:Investigation", "ES:Inspecting people and objects will progress the story."]
    dialogue, buttons = d._session.bodies[1], d._session.bodies[2]
    assert "context" in dialogue and dialogue["text"] == ["Inspecting people and objects will progress the story."]
    assert "context" not in buttons and buttons["text"] == ["Investigation"]


def test_bad_cached_button_translations_are_asked_again(tmp_path):
    from a11y.translate import TranslationCache, TranslationService
    from a11y.translate.service import implausible

    assert implausible("Check", "¡A ver!") and implausible("Move Camera", "/ l Mover cámara")
    assert implausible("Investigation", "¿Quieres ver la guía? Investigación")
    assert not implausible("Where am I...?", "¿Dónde estoy?") and not implausible("OK", "Aceptar")
    d = DeepLTranslator("k:fx")
    d._session = _Session()
    cache = TranslationCache(tmp_path / "c.sqlite")
    svc = TranslationService(d, cache, "en", "es")
    from a11y.translate.service import _cache_name

    cache.put_many(_cache_name(d), "en", "es", {"Check": "¡A ver!", "Options": "Opciones"})
    assert svc.cached(["Check", "Options"]) == {"Options": "Opciones"}


def _glossary_deepl():
    class S(_Session):
        def post(self, url, json=None, **kw):
            self.bodies.append(json)
            if url.endswith("/v2/glossaries"):
                return _Resp(201, {"glossary_id": "g-1"})
            return _Resp(200, {"translations": [{"text": f"ES:{t}"} for t in json["text"]]})

        def delete(self, *a, **kw):
            return _Resp(204)

    d = DeepLTranslator("k:fx")
    d._session = S()
    return d


def test_fixed_name_translation_goes_through_a_deepl_glossary(tmp_path):
    """Un nombre con traducción fija ("Kaname" → "Kanamé") va por un glosario de DeepL."""
    from a11y.glossary import Glossary, GlossaryView
    from a11y.translate import TranslationService

    d = _glossary_deepl()
    g = Glossary(tmp_path / "g.sqlite")
    g.set_term("somnium", "Kaname", "Kanamé")
    g.set_term("somnium", "Somnium", None)
    svc = TranslationService(d, None, "en", "es", GlossaryView(g, "somnium"))
    svc.translate(["Kaname is in the Somnium, right?"])
    gloss, req = d._session.bodies[0], d._session.bodies[1]
    assert "Kaname\tKanamé" in gloss["entries"] and gloss["source_lang"] == "en"
    assert req["glossary_id"] == "g-1"
    sent = req["text"][0]
    assert "Kaname" in sent and "<keep>Kanamé</keep>" not in sent   # el término va tal cual: lo traduce el glosario
    assert "<keep>Somnium</keep>" in sent                          # lo que no se traduce, sigue congelado


def test_a_title_used_as_a_name_goes_as_a_person_and_comes_back_with_its_article(tmp_path):
    """"Boss" → "Jefa": por el glosario de DeepL salía "trabajas en Jefa" o "Jefae". Se manda como nombre de mujer
    (la frase sale en femenino) y vuelve como "la Jefa" o "Jefa" según la frase."""
    from a11y.glossary import Glossary, GlossaryView
    from a11y.translate import TranslationService

    d = _glossary_deepl()
    g = Glossary(tmp_path / "g.sqlite")
    g.set_term("somnium", "Boss", "Jefa")
    svc = TranslationService(d, None, "en", "es", GlossaryView(g, "somnium"))
    out = svc.translate(["Mr. Ryuki, you're working under Boss, right?", "Boss, have you been giving him time off?"])
    assert all("glossary_id" not in b for b in d._session.bodies)   # sin glosario de DeepL
    sent = d._session.bodies[-1]["text"]
    assert "Lucinda" in sent[0] and "Boss" not in sent[0]
    res = list(out.values())
    assert "under la Jefa, right?" in res[0]
    assert res[1] == "ES:Jefa, have you been giving him time off?"


def test_title_placement_in_spanish():
    from a11y.glossary.protect import fix_title_fallback, place_title

    f = lambda t: place_title(t, "Lucinda", "Jefa", "f")
    assert f("Ryuki, trabajas a las órdenes de Lucinda, ¿verdad?") == "Ryuki, trabajas a las órdenes de la Jefa, ¿verdad?"
    assert f("Lucinda, ¿le has estado dando días libres?") == "Jefa, ¿le has estado dando días libres?"
    assert f("Lucinda fue invitada aquí por Ma.") == "La Jefa fue invitada aquí por Ma."
    assert f("¿Me recibes, Lucinda?") == "¿Me recibes, Jefa?"
    assert f("Esa tal «Lucinda» te tiene en sus garras.") == "Esa tal «Jefa» te tiene en sus garras."
    assert f("{Lucinda} está a mi lado.") == "La {Jefa} está a mi lado."
    assert place_title("Vi a Reginald. Es de Reginald.", "Reginald", "Comandante", "m") == \
        "Vi al Comandante. Es del Comandante."
    assert fix_title_fallback("El jefe fue. Trabajas para el jefe. Jefe, ven.", "Jefa", "f") == \
        "La Jefa fue. Trabajas para la Jefa. Jefa, ven."


def test_verbs_and_plurals_are_not_titles():
    """"Check" → "Mirar" y "Skip" → "Omitir" son verbos: no se mandan como nombre de persona ("El Omitir Page")."""
    from a11y.glossary.protect import TermProtector, title_gender

    assert title_gender("Mirar", "es") is None and title_gender("Omitir", "es") is None
    assert title_gender("Controles", "es") is None and title_gender("Jefa", "es") == "f"
    p = TermProtector({"Skip": "Omitir"})
    p.tgt = "es"
    assert "Lucinda" not in p.prepare("Skip Page").text and "Reginald" not in p.prepare("Skip Page").text


def test_an_ordinary_word_is_not_kept_as_a_name(tmp_path):
    """"Inspecting" (resaltada en el tutorial) se había aprendido como nombre y no se traducía."""
    from a11y.glossary import Glossary

    g = Glossary(tmp_path / "g.sqlite")
    g.set_term("somnium", "Inspecting", None, status="learned")
    g.set_term("somnium", "Tearer", None, status="learned")
    prot = g.protector("somnium")
    assert "Inspecting" not in prot.terms and "Tearer" in prot.terms
