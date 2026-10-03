"""Traducción con modelos de lenguaje (IA): entienden modismos, tono y contexto del juego.

Hay dos familias de conexión, con la misma lógica de traducción (instrucciones, contexto, JSON):
- API de Claude (Anthropic)                      -> claude.py
- Cualquier servidor compatible con OpenAI       -> OpenAICompatTranslator (este archivo)
  * Ollama o LM Studio: modelos en tu propio PC, GRATIS, sin límites ni conexión.
  * OpenRouter, Groq, Mistral, OpenAI, DeepSeek… con la clave de cada usuario.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import re
from collections import deque
from dataclasses import dataclass
from typing import Callable

from .engines import TranslationError, Translator

log = logging.getLogger(__name__)

LANG_NAMES = {
    "auto": "the original language (detect it)", "en": "English", "ja": "Japanese", "zh-CN": "Simplified Chinese",
    "zh-TW": "Traditional Chinese", "ko": "Korean", "es": "Spanish (Spain)", "fr": "French", "de": "German",
    "it": "Italian", "pt": "Portuguese", "ru": "Russian", "pl": "Polish", "ca": "Catalan", "gl": "Galician",
    "eu": "Basque",
}

SYSTEM_PROMPT = """You translate the on-screen text of a video game{game} from {src} into {tgt}, for a player who \
cannot read the original language. The text was read from the screen with OCR, so it may contain small \
recognition errors: silently correct them.

Rules:
- Translate naturally, as a professional game localizer would: adapt idioms, jokes and tone instead of \
translating word by word. Keep each character's voice.
- Keep names of characters, places, organizations and game-specific concepts in their usual form; do not \
translate surnames that happen to be words (e.g. "Date", "Fender", "Gumshoe").
- Words that look like invented names (for example "Zorbak", "Vexrix", "Quilmot") are placeholders: copy them \
EXACTLY, unchanged, in the right place of the sentence.
- Interface labels (buttons, menus, item names) must stay short, like real game UI.
- Keep ellipses, parentheses (inner thoughts), quotes and punctuation style. If a text needs no translation, \
return it unchanged.
- Reply with ONLY a JSON array of strings: one translation per input text, same order, same count. No comments."""

Progress = Callable[[str], None]


class LLMTranslator(Translator):
    """Lógica común: instrucciones, contexto de las últimas frases y lectura de la respuesta JSON."""

    def __init__(self, game: str = ""):
        self.game = game.strip()
        self._context: deque[tuple[str, str]] = deque(maxlen=6)  # últimas frases (original, traducción)
        self._session = None

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("requests") is not None

    def system_prompt(self, src: str, tgt: str) -> str:
        game = f' ("{self.game}")' if self.game and self.game.lower() != "general" else ""
        return SYSTEM_PROMPT.format(game=game, src=LANG_NAMES.get(src, src), tgt=LANG_NAMES.get(tgt, tgt))

    def user_prompt(self, texts: list[str]) -> str:
        payload: dict = {"texts": texts}
        if self._context:
            payload["previous_lines_for_context_only"] = [{"original": o, "translation": t} for o, t in self._context]
        return json.dumps(payload, ensure_ascii=False)

    @staticmethod
    def parse(reply: str, expected: int) -> list[str]:
        reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)  # modelos que "piensan" en voz alta
        m = re.search(r"\[.*\]", reply, re.DOTALL)
        if not m:
            raise TranslationError("IA: la respuesta no contiene la lista de traducciones")
        try:
            data = json.loads(m.group())
        except json.JSONDecodeError as exc:
            raise TranslationError(f"IA: respuesta mal formada ({exc})") from exc
        if isinstance(data, list) and expected == 1 and len(data) != 1:
            data = [" ".join(str(x) for x in data)]  # algún modelo pequeño parte una frase en varias
        if not isinstance(data, list) or len(data) != expected:
            raise TranslationError(f"IA: devolvió {len(data) if isinstance(data, list) else '?'} traducciones "
                                   f"en vez de {expected}")
        return [str(x).strip() for x in data]

    def complete(self, system: str, user: str, max_tokens: int) -> str:  # pragma: no cover - abstracto
        raise NotImplementedError

    def translate_many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        max_tokens = min(4096, 256 + sum(len(t) for t in texts) * 2)
        reply = self.complete(self.system_prompt(src, tgt), self.user_prompt(texts), max_tokens)
        out = self.parse(reply, len(texts))
        for o, t in zip(texts, out):
            if len(o) > 25:  # solo frases de diálogo como contexto (no botones)
                self._context.append((o, t))
        return out

    def _post(self, url: str, **kwargs):
        import requests

        if self._session is None:
            self._session = requests.Session()
        try:
            return self._session.post(url, **kwargs)
        except requests.RequestException as exc:
            raise TranslationError(f"IA: no se puede conectar con {url.split('/')[2]} "
                                   f"({exc.__class__.__name__})") from exc


@dataclass(frozen=True)
class Preset:
    label: str
    base_url: str
    model: str
    needs_key: bool
    local: bool
    help: str


PRESETS: dict[str, Preset] = {
    "ollama": Preset("Ollama (en tu PC, gratis)", "http://localhost:11434/v1", "gemma3:4b", False, True,
                     "Instala Ollama (ollama.com). La primera vez la app descarga el modelo (~3 GB)."),
    "lmstudio": Preset("LM Studio (en tu PC, gratis)", "http://localhost:1234/v1", "", False, True,
                       "Abre LM Studio, carga un modelo y activa el servidor local (pestaña Developer)."),
    "openrouter": Preset("OpenRouter (tiene modelos gratuitos)", "https://openrouter.ai/api/v1",
                         "meta-llama/llama-3.3-70b-instruct:free", True, False,
                         "Crea una clave en openrouter.ai. Los modelos acabados en «:free» no cuestan nada."),
    "groq": Preset("Groq (plan gratuito, muy rápido)", "https://api.groq.com/openai/v1",
                   "llama-3.3-70b-versatile", True, False, "Crea una clave gratuita en console.groq.com."),
    "mistral": Preset("Mistral", "https://api.mistral.ai/v1", "mistral-small-latest", True, False,
                      "Crea una clave en console.mistral.ai."),
    "openai": Preset("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini", True, False,
                     "Crea una clave en platform.openai.com."),
    "custom": Preset("Otro servidor compatible con OpenAI", "", "", False, False,
                     "Cualquier servicio con /v1/chat/completions."),
}


class OpenAICompatTranslator(LLMTranslator):
    name = "llm"
    label = "IA a elegir (Ollama gratis en tu PC, OpenRouter, Groq…)"

    def __init__(self, base_url: str, model: str, api_key: str = "", game: str = "", progress: Progress | None = None):
        super().__init__(game)
        self.base_url = (base_url or "").rstrip("/")
        self.model = model.strip()
        self.api_key = api_key.strip()
        self.progress = progress
        self._prepared = False
        # Un modelo en tu propio PC no tiene límites: no hace falta la reserva por bloqueo
        self.online = not self.is_local

    @property
    def is_local(self) -> bool:
        return any(h in self.base_url for h in ("localhost", "127.0.0.1", "[::1]"))

    @property
    def is_ollama(self) -> bool:
        return ":11434" in self.base_url

    # ----------------------------------------------------------- preparación
    def prepare(self, src: str = "", tgt: str = "") -> None:
        """Comprueba el servidor y, con Ollama, descarga el modelo si falta (con progreso)."""
        if self._prepared:
            return
        if not self.base_url:
            raise TranslationError("IA: falta la dirección del servidor (Ajustes → Traducción)")
        if not self.model and not self.is_local:
            raise TranslationError("IA: falta el nombre del modelo (Ajustes → Traducción)")
        if self.is_ollama:
            self._ensure_ollama_model()
        self._prepared = True

    def _ollama_root(self) -> str:
        return self.base_url[:-3] if self.base_url.endswith("/v1") else self.base_url

    def _ensure_ollama_model(self) -> None:
        import requests

        root = self._ollama_root()
        try:
            tags = requests.get(f"{root}/api/tags", timeout=5).json()
        except Exception as exc:
            raise TranslationError("IA: Ollama no está en marcha. Instálalo desde ollama.com y ábrelo "
                                   f"(o ejecuta «ollama serve»). Detalle: {exc.__class__.__name__}") from exc
        names = {m.get("name", "") for m in tags.get("models", [])} | {m.get("model", "") for m in tags.get("models", [])}
        wanted = self.model if ":" in self.model else f"{self.model}:latest"
        if self.model in names or wanted in names:
            return
        if self.progress:
            self.progress(f"Descargando el modelo de IA «{self.model}» en Ollama (solo la primera vez)…")
        try:
            with requests.post(f"{root}/api/pull", json={"model": self.model, "name": self.model, "stream": True},
                               stream=True, timeout=(10, 600)) as r:
                for raw in r.iter_lines():
                    if not raw:
                        continue
                    msg = json.loads(raw)
                    if msg.get("error"):
                        raise TranslationError(f"IA: Ollama no pudo descargar «{self.model}»: {msg['error']}")
                    total, done = msg.get("total"), msg.get("completed")
                    if self.progress and total and done:
                        self.progress(f"Descargando «{self.model}»: {done / 1e9:.1f}/{total / 1e9:.1f} GB "
                                      f"({done * 100 // total} %)")
        except requests.RequestException as exc:
            raise TranslationError(f"IA: fallo al descargar el modelo en Ollama ({exc})") from exc

    # ------------------------------------------------------------- petición
    def complete(self, system: str, user: str, max_tokens: int) -> str:
        if not self.api_key and not self.is_local and "localhost" not in self.base_url:
            preset_needs_key = any(p.base_url == self.base_url and p.needs_key for p in PRESETS.values())
            if preset_needs_key:
                raise TranslationError("IA: este servicio necesita tu clave (Ajustes → Traducción)")
        self.prepare()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "temperature": 0.2, "max_tokens": max_tokens, "stream": False}
        if self.model:
            body["model"] = self.model
        # Un modelo local tarda más la primera vez (se carga en memoria)
        r = self._post(f"{self.base_url}/chat/completions", json=body, headers=headers,
                       timeout=120 if self.is_local else 30)
        if r.status_code == 429:
            raise TranslationError("IA: límite de uso del servicio; se reintentará", rate_limited=True)
        if r.status_code in (401, 403):
            raise TranslationError("IA: clave no válida o sin permiso para este modelo")
        if r.status_code == 404:
            raise TranslationError(f"IA: el servidor no encuentra el modelo «{self.model}»")
        if r.status_code != 200:
            raise TranslationError(f"IA: error HTTP {r.status_code} {r.text[:200]}")
        try:
            return r.json()["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, ValueError) as exc:
            raise TranslationError("IA: respuesta inesperada del servidor") from exc
