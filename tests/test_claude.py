"""Traductor IA (API simulada) y migración de configuración."""
from __future__ import annotations

import json

import pytest

from a11y.translate import TranslationError, TranslationService
from a11y.translate.claude import ClaudeTranslator
from a11y.glossary import Glossary, GlossaryView


class FakeResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests: list[dict] = []

    def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002
        self.requests.append({"url": url, "json": json, "headers": headers})
        status, text = self.replies.pop(0)
        return FakeResponse(status, {"content": [{"type": "text", "text": text}], "usage": {}})


def make(replies, game="AceAttorney"):
    tr = ClaudeTranslator("sk-test", game=game)
    tr._session = FakeSession(replies)
    return tr


def test_request_format_and_parse():
    tr = make([(200, 'Aquí tienes:\n["Bueno... hemos perdido.", "Von Karma nos ha dado una buena paliza."]')])
    out = tr.translate_many(["Well... we lost.", "Von Karma did a real number on us."], "en", "es")
    assert out == ["Bueno... hemos perdido.", "Von Karma nos ha dado una buena paliza."]
    req = tr._session.requests[0]
    assert req["url"] == "https://api.anthropic.com/v1/messages"
    assert req["headers"]["x-api-key"] == "sk-test" and req["headers"]["anthropic-version"] == "2023-06-01"
    assert req["json"]["model"] == "claude-haiku-4-5-20251001"
    assert "AceAttorney" in req["json"]["system"] and "Spanish" in req["json"]["system"]
    assert json.loads(req["json"]["messages"][0]["content"])["texts"][0] == "Well... we lost."


def test_previous_lines_are_sent_as_context():
    tr = make([(200, '["Von Karma nos ha dado una buena paliza."]'), (200, '["¿Y ahora qué?"]')])
    tr.translate_many(["Von Karma did a real number on us."], "en", "es")
    tr.translate_many(["What now?"], "en", "es")
    payload = json.loads(tr._session.requests[1]["json"]["messages"][0]["content"])
    assert payload["previous_lines_for_context_only"][0]["original"] == "Von Karma did a real number on us."


def test_wrong_count_and_errors():
    with pytest.raises(TranslationError):
        make([(200, '["solo uno"]')]).translate_many(["a", "b"], "en", "es")
    with pytest.raises(TranslationError) as e:
        make([(429, "")]).translate_many(["a"], "en", "es")
    assert e.value.rate_limited
    with pytest.raises(TranslationError):
        ClaudeTranslator("").translate_many(["a"], "en", "es")


def test_glossary_placeholders_survive(tmp_path):
    g = GlossaryView(Glossary(tmp_path / "g.sqlite"), "aai")
    g.glossary.set_term("aai", "Fender")
    tr = ClaudeTranslator("sk-test")

    class Echo(FakeSession):
        def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002
            texts = __import__("json").loads(json["messages"][0]["content"])["texts"]
            return FakeResponse(200, {"content": [{"type": "text",
                                                   "text": __import__("json").dumps(["ES " + t for t in texts])}]})

    tr._session = Echo([])
    svc = TranslationService(tr, None, "en", "es", g)
    assert svc.translate(["Fender is here."]) == {"Fender is here.": "ES Fender is here."}


def test_config_migration_speeds_up_old_configs(tmp_path, monkeypatch):
    monkeypatch.setenv("A11Y_DATA_DIR", str(tmp_path))
    from a11y.config import AppConfig

    (tmp_path / "config.json").write_text(json.dumps({"translation": {"max_ocr_side": 1920}}), encoding="utf-8")
    cfg = AppConfig.load()
    assert cfg.translation.max_ocr_side == 1280 and cfg.config_version >= 3
