"""Búsqueda del juego en internet (Wikidata + Fandom) con respuestas simuladas en el formato real de MediaWiki."""
from __future__ import annotations

from a11y.glossary import Glossary
from a11y.glossary.web import GameLookup, clean_game_title


def claim(pid):
    return {"mainsnak": {"datavalue": {"value": {"id": pid}}}}


def label(en, es=None):
    labels = {"en": {"value": en}}
    if es:
        labels["es"] = {"value": es}
    return {"labels": labels}


class FakeSession:
    headers: dict = {}

    def __init__(self):
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params)))
        return Resp(self.route(url, params))

    def route(self, url, p):
        if "wikidata" in url and p["action"] == "wbsearchentities":
            return {"search": [{"id": "Q1", "label": "Ace Attorney Investigations Collection",
                                "description": "2024 video game compilation"}]}
        if "wikidata" in url and p["action"] == "wbgetentities":
            ids = p["ids"].split("|")
            db = {
                "Q1": {"claims": {"P179": [claim("Q2")], "P674": [claim("Q10")]}, **label("AAI Collection")},
                "Q2": {"claims": {"P674": [claim("Q11"), claim("Q12")], "P4073": [
                    {"mainsnak": {"datavalue": {"value": "aceattorney"}}}]}, **label("Ace Attorney")},
                "Q10": label("Miles Edgeworth", "Miles Edgeworth"),
                "Q11": label("Dick Gumshoe", "Dick Gumshoe"),
                "Q12": label("Phoenix Wright", "Phoenix Wright"),
            }
            return {"entities": {i: db[i] for i in ids if i in db}}
        if "aceattorney.fandom.com" in url:
            cat = p.get("cmtitle", "")
            if cat == "Category:Characters":
                if "cmcontinue" not in p:
                    return {"query": {"categorymembers": [{"ns": 0, "title": "Kay Faraday"},
                                                          {"ns": 0, "title": "Gumshoe (disambiguation)"}]},
                            "continue": {"cmcontinue": "page|2"}}
                return {"query": {"categorymembers": [{"ns": 0, "title": "Shi-Long Lang"},
                                                      {"ns": 14, "title": "Category:Prosecutors"}]}}
            if cat == "Category:Locations":
                return {"query": {"categorymembers": [{"ns": 0, "title": "Prosecutors Building"},
                                                      {"ns": 0, "title": "Gourd Lake"},
                                                      {"ns": 0, "title": "List of locations"}]}}
            if cat == "Category:Terminology":
                return {"query": {"categorymembers": [{"ns": 0, "title": "Logic Chess"},
                                                      {"ns": 0, "title": "Mind Chess"},
                                                      {"ns": 0, "title": "IS-7 Incident"}]}}
            return {"query": {"categorymembers": []}}
        raise AssertionError(f"URL inesperada {url} {p}")


class Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_clean_game_title():
    assert clean_game_title("Ace Attorney Investigations Collection - Episode 3 (DX11)") == \
        "Ace Attorney Investigations Collection"


def test_lookup_collects_names_and_skips_common_words(tmp_path):
    session = FakeSession()
    info = GameLookup("en", "es", session=session).lookup("Ace Attorney Investigations Collection")
    terms = {t.term: t for t in info.terms}
    assert info.qid == "Q1" and info.fandom_wikis == ["aceattorney"]
    for name in ("Miles Edgeworth", "Edgeworth", "Dick Gumshoe", "Gumshoe", "Kay Faraday", "Faraday",
                 "Shi-Long Lang", "Gourd Lake"):
        assert name in terms, name
    assert "Miles" not in terms and "Kay" not in terms        # nombres que también son palabras comunes
    assert "Prosecutors Building" not in terms                 # lugar con palabras corrientes: se traduce
    assert "Mind Chess" not in terms and "List of locations" not in terms
    assert "IS-7 Incident" not in terms   # "Incident" debe traducirse ("Incidente IS-7")
    # Fandom: se siguió la paginación
    assert any(p.get("cmcontinue") == "page|2" for _, p in session.calls)

    g = Glossary(tmp_path / "g.sqlite")
    g.set_term("aai", "Gumshoe", "Gumshoe", status="ignored")  # lo tuyo manda
    n = g.add_web_terms("aai", info.terms, {"qid": info.qid})
    active = g.protector("aai").terms
    assert "Edgeworth" in active and "Gumshoe" not in active and n == len(info.terms) - 1
    assert not g.needs_web_lookup("aai") and g.needs_web_lookup("otro")


def test_official_localized_names(tmp_path):
    class JaSession(FakeSession):
        def route(self, url, p):
            if p.get("action") == "wbgetentities" and "Q12" in p["ids"]:
                return {"entities": {"Q12": {"labels": {"ja": {"value": "成歩堂龍一"},
                                                        "es": {"value": "Phoenix Wright"}}}}}
            return super().route(url, p)

    info = GameLookup("ja", "es", session=JaSession()).lookup("逆転裁判")
    terms = {t.term: t.translation for t in info.terms}
    assert terms.get("成歩堂龍一") == "Phoenix Wright"
