"""Traducción con la API de Claude (Anthropic). La lógica común está en llm.py."""
from __future__ import annotations

from .engines import TranslationError
from .llm import LLMTranslator

API_URL = "https://api.anthropic.com/v1/messages"
DEFAULT_MODEL = "claude-haiku-4-5-20251001"  # el más rápido y barato; suficiente para traducir


class ClaudeTranslator(LLMTranslator):
    name = "claude"
    label = "IA Claude (máxima calidad, requiere clave)"
    needs_key = True

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, game: str = ""):
        super().__init__(game)
        self.api_key = api_key.strip()
        self.model = (model or DEFAULT_MODEL).strip()

    def complete(self, system: str, user: str, max_tokens: int) -> str:
        if not self.api_key:
            raise TranslationError("IA: falta la clave de la API de Claude (Ajustes → Traducción)")
        body = {"model": self.model, "max_tokens": max_tokens, "system": system,
                "messages": [{"role": "user", "content": user}]}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        r = self._post(API_URL, json=body, headers=headers, timeout=20)
        if r.status_code in (429, 529):
            raise TranslationError("IA: servicio saturado o límite de uso; se reintentará", rate_limited=True)
        if r.status_code in (401, 403):
            raise TranslationError("IA: clave de la API no válida")
        if r.status_code != 200:
            detail = ""
            try:
                detail = r.json().get("error", {}).get("message", "")
            except Exception:
                pass
            raise TranslationError(f"IA: error HTTP {r.status_code} {detail}".strip())
        data = r.json()
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
