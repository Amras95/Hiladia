"""IA genérica compatible con OpenAI: Ollama (local, gratis) y servicios con clave, con servidores simulados."""
from __future__ import annotations

import json

import pytest
import requests

from a11y.translate import TranslationError, create_translator
from a11y.translate.llm import PRESETS, LLMTranslator, OpenAICompatTranslator


class Resp:
    def __init__(self, status=200, payload=None, lines=None):
        self.status_code = status
        self._payload = payload or {}
        self._lines = lines or []
        self.text = json.dumps(self._payload)

    def json(self):
        return self._payload

    def iter_lines(self):
        yield from (json.dumps(l).encode() for l in self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeChat:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):  # noqa: A002
        self.calls.append((url, json, headers))
        return Resp(200, {"choices": [{"message": {"content": self.reply}}]})


def test_ollama_downloads_missing_model_then_translates(monkeypatch):
    pulled, msgs = [], []
    monkeypatch.setattr(requests, "get", lambda url, timeout=None: Resp(200, {"models": [{"name": "llama3:latest"}]}))

    def fake_post(url, json=None, stream=False, timeout=None):  # noqa: A002
        pulled.append(json["model"])
        return Resp(lines=[{"status": "pulling manifest"},
                           {"status": "downloading", "total": 3_000_000_000, "completed": 1_500_000_000},
                           {"status": "success"}])

    monkeypatch.setattr(requests, "post", fake_post)
    tr = OpenAICompatTranslator(PRESETS["ollama"].base_url, "gemma3:4b", progress=msgs.append)
    tr._session = FakeChat('<think>hmm</think>["Bueno... hemos perdido."]')
    assert tr.translate_many(["Well... we lost."], "en", "es") == ["Bueno... hemos perdido."]
    assert pulled == ["gemma3:4b"] and any("50 %" in m for m in msgs)
    url, body, headers = tr._session.calls[0]
    assert url == "http://localhost:11434/v1/chat/completions" and body["model"] == "gemma3:4b"
    assert "Authorization" not in headers and tr.online is False  # local: sin clave ni reserva


def test_ollama_not_running_gives_clear_message(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(requests, "get", boom)
    with pytest.raises(TranslationError) as e:
        OpenAICompatTranslator(PRESETS["ollama"].base_url, "gemma3:4b").prepare()
    assert "ollama.com" in str(e.value)


def test_remote_service_with_user_key():
    p = PRESETS["groq"]
    tr = OpenAICompatTranslator(p.base_url, p.model, "gsk-123", game="AceAttorney")
    tr._session = FakeChat('["Sí", "Opciones"]')
    assert tr.translate_many(["Yes", "Options"], "en", "es") == ["Sí", "Opciones"]
    _, body, headers = tr._session.calls[0]
    assert headers["Authorization"] == "Bearer gsk-123" and tr.online is True
    assert "AceAttorney" in body["messages"][0]["content"]
    with pytest.raises(TranslationError):  # sin clave en un servicio que la pide
        OpenAICompatTranslator(p.base_url, p.model, "").translate_many(["Yes"], "en", "es")


def test_factory_and_parse_tolerance():
    from a11y.config import TranslationConfig

    cfg = TranslationConfig(translator="llm", llm_base_url="http://localhost:1234/v1", llm_model="")
    tr = create_translator("llm", cfg, game="X")
    assert isinstance(tr, OpenAICompatTranslator) and tr.is_local
    assert LLMTranslator.parse('```json\n["a", "b"]\n```', 2) == ["a", "b"]
    assert LLMTranslator.parse('["Bueno...", "hemos perdido."]', 1) == ["Bueno... hemos perdido."]
