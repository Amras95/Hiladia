"""Traductores. Cada uno recibe una lista de textos y devuelve otra del mismo tamaño."""
from __future__ import annotations

import importlib.util
import logging
import re
import time
from collections import deque
from abc import ABC, abstractmethod

log = logging.getLogger(__name__)


class TranslationError(RuntimeError):
    def __init__(self, message: str, rate_limited: bool = False):
        super().__init__(message)
        self.rate_limited = rate_limited  # el servicio pidió esperar (HTTP 429/456): reintentar más tarde


class Translator(ABC):
    name = "base"
    label = "Traductor"
    needs_key = False
    online = True

    @classmethod
    def available(cls) -> bool:
        return True

    @abstractmethod
    def translate_many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        """Devuelve una lista del mismo tamaño. Una cadena vacía = no traducido ahora (se reintenta luego)."""


def parse_gtx(data) -> str:
    """Respuesta de translate_a/single: [[["Hola\n","Hello\n",...],["mundo","world",...]], ...]."""
    if not isinstance(data, list) or not data or not isinstance(data[0], list):
        raise ValueError("formato de respuesta inesperado")
    return "".join(seg[0] for seg in data[0] if isinstance(seg, list) and seg and isinstance(seg[0], str))


class GoogleTranslator(Translator):
    """Google Translate gratuito (endpoint público "gtx"), sin clave ni cuenta.

    Todos los textos de un fotograma van en UNA sola petición separados por saltos de
    línea (Google los respeta en este endpoint). Hay un intervalo mínimo entre peticiones
    y, si Google responde 429, se avisa para esperar en vez de insistir.
    """

    name = "google"
    label = "Google Translate (gratis, en línea)"
    URL = "https://translate.googleapis.com/translate_a/single"
    MIN_INTERVAL = 1.5      # segundos entre peticiones
    MAX_PER_MINUTE = 20     # límite propio, por debajo del de Google, para no llegar a ser bloqueados
    MAX_CHARS = 4000        # por petición
    MAX_SINGLE = 6          # si el lote falla, como mucho tantas peticiones sueltas por paso

    def __init__(self):
        self._last_request = 0.0
        self._session = None
        self._history: deque[float] = deque()

    def requests_last_minute(self) -> int:
        now = time.monotonic()
        while self._history and now - self._history[0] > 60:
            self._history.popleft()
        return len(self._history)

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("requests") is not None

    def _request(self, text: str, src: str, tgt: str) -> str:
        import requests

        if self.requests_last_minute() >= self.MAX_PER_MINUTE:
            raise TranslationError(f"Pausa voluntaria: {self.MAX_PER_MINUTE} peticiones a Google en el último "
                                   "minuto (para que no te bloquee)", rate_limited=True)
        wait = self.MIN_INTERVAL - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        if self._session is None:
            self._session = requests.Session()
            self._session.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
        self._last_request = time.monotonic()
        self._history.append(self._last_request)
        log.info("Google: petición de %d caracteres (%d en el último minuto)", len(text), len(self._history))
        try:
            r = self._session.post(self.URL, timeout=10,
                                   params={"client": "gtx", "sl": src or "auto", "tl": tgt, "dt": "t"},
                                   data={"q": text})
        except requests.RequestException as exc:
            raise TranslationError(f"Google Translate: sin conexión ({exc.__class__.__name__})") from exc
        if r.status_code == 429:
            raise TranslationError("Google ha limitado las peticiones por exceso de uso; "
                                   "se reintentará en unos segundos", rate_limited=True)
        if r.status_code != 200:
            raise TranslationError(f"Google Translate: error HTTP {r.status_code}")
        try:
            return parse_gtx(r.json())
        except ValueError as exc:
            raise TranslationError(f"Google Translate: respuesta no válida ({exc})") from exc

    def _batches(self, texts: list[str]) -> list[list[int]]:
        batches, cur, size = [], [], 0
        for i, t in enumerate(texts):
            if cur and size + len(t) + 1 > self.MAX_CHARS:
                batches.append(cur)
                cur, size = [], 0
            cur.append(i)
            size += len(t) + 1
        if cur:
            batches.append(cur)
        return batches

    def translate_many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        clean = [t.replace("\n", " ").strip() for t in texts]
        out = [""] * len(texts)
        singles_left = self.MAX_SINGLE
        for idx in self._batches(clean):
            if len(idx) == 1:
                out[idx[0]] = self._request(clean[idx[0]], src, tgt).strip()
                continue
            parts = [p.strip() for p in self._request("\n".join(clean[i] for i in idx), src, tgt).split("\n")]
            if len(parts) == len(idx):
                for i, p in zip(idx, parts):
                    out[i] = p
                continue
            # Google fusionó o partió líneas: unos pocos sueltos ahora, el resto en el siguiente paso
            log.info("Lote de %d textos devolvió %d líneas; se traducen por separado", len(idx), len(parts))
            for i in idx:
                if singles_left <= 0:
                    break
                out[i] = self._request(clean[i], src, tgt).strip()
                singles_left -= 1
        return out


_DEEPL_TARGET = {"en": "EN-US", "pt": "PT-PT", "zh-CN": "ZH-HANS", "zh-TW": "ZH-HANT"}
_DEEPL_SOURCE = {"zh-CN": "ZH", "zh-TW": "ZH"}


# DeepL solo acepta instrucciones de estilo para estos idiomas de destino
_DEEPL_INSTRUCTION_LANGS = {"de", "en", "es", "fr", "it", "ja", "ko", "zh"}
DEEPL_INSTRUCTIONS = [
    "This is dialogue from a video game: translate idioms and expressions by their meaning, never literally.",
    "Use natural, colloquial language, as a professional game localizer would.",
]


class DeepLTranslator(Translator):
    """DeepL API (la cuenta Free da 500.000 caracteres/mes). Mejor calidad en idiomas europeos.

    Para que capte las expresiones ("his goose was cooked", "ace in the hole") se le pide su modelo de
    más calidad, se le dan instrucciones de localizador de juegos y, como contexto, las frases anteriores
    del diálogo (el contexto no se traduce ni se cobra). Si la cuenta o el idioma no admiten algo de esto,
    se desactiva solo y se sigue con lo básico.
    """

    name = "deepl"
    cache_name = "deepl-ctx"  # traducciones con contexto: no reutiliza las antiguas, más literales
    label = "DeepL (requiere clave API)"
    needs_key = True
    supports_xml_keep = True  # el servicio envía XML con <keep>término</keep> para el glosario

    LEVELS = ("full", "context", "plain")

    def __init__(self, api_key: str):
        self.api_key = api_key.strip()
        self._level = 0
        self._context: deque[str] = deque(maxlen=3)  # últimas frases de diálogo (originales)
        self._session = None
        self._glossary: tuple[str, str] | None = None   # (huella de las entradas, id del glosario en DeepL)
        self._glossary_failed: str = ""                 # huella con la que DeepL no aceptó el glosario

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("requests") is not None

    def glossary_ready(self, terms: dict[str, str], src: str, tgt: str) -> bool:
        """Glosario de DeepL con las traducciones fijas del jugador ("Boss" → "Jefa"): DeepL las usa ajustando la
        gramática de la frase (artículo, género), cosa que no puede hacer con el término "congelado" en <keep>.
        Se crea una vez por conjunto de términos. Devuelve False si no se puede (y se usa <keep>)."""
        import hashlib

        import requests

        terms = {k.strip(): v.strip() for k, v in terms.items() if k and v and "\t" not in k + v and "\n" not in k + v}
        if not terms or not self.api_key or not src or src == "auto":
            self._active_glossary = None
            return False
        entries = {}
        for k, v in terms.items():
            entries[k] = v
            if k.lower() != k:
                entries.setdefault(k.lower(), v.lower() if v[:1].isupper() and v[1:].islower() else v)
        tsv = "\n".join(f"{k}\t{v}" for k, v in sorted(entries.items()))
        mark = hashlib.sha1(f"{src}>{tgt}\n{tsv}".encode("utf-8")).hexdigest()
        if self._glossary is not None and self._glossary[0] == mark:
            self._active_glossary = self._glossary[1]
            return True
        if mark == self._glossary_failed:
            self._active_glossary = None
            return False
        host = "api-free.deepl.com" if self.api_key.endswith(":fx") else "api.deepl.com"
        if self._session is None:
            self._session = requests.Session()
        try:
            r = self._session.post(f"https://{host}/v2/glossaries", timeout=10,
                                   headers={"Authorization": f"DeepL-Auth-Key {self.api_key}"},
                                   json={"name": "Ariadna Guide", "entries_format": "tsv", "entries": tsv,
                                         "source_lang": src.split("-")[0].lower(),
                                         "target_lang": tgt.split("-")[0].lower()})
            ok = r.status_code in (200, 201)
            gid = r.json().get("glossary_id") if ok else None
        except Exception as exc:   # sin red, respuesta rara…: se sigue con <keep>
            log.info("DeepL: no se pudo crear el glosario (%s)", exc)
            ok, gid = False, None
        if not gid:
            self._glossary_failed = mark
            self._active_glossary = None
            return False
        old = self._glossary
        self._glossary = (mark, gid)
        self._active_glossary = gid
        if old is not None:
            try:
                self._session.delete(f"https://{host}/v2/glossaries/{old[1]}", timeout=5,
                                     headers={"Authorization": f"DeepL-Auth-Key {self.api_key}"})
            except Exception:
                pass
        return True

    def _body(self, texts: list[str], src: str, tgt: str, level: str, context: bool = True) -> dict:
        body: dict = {"text": texts, "target_lang": _DEEPL_TARGET.get(tgt, tgt.upper()),
                      "tag_handling": "xml", "ignore_tags": ["keep"]}
        if src and src != "auto":
            body["source_lang"] = _DEEPL_SOURCE.get(src, src.split("-")[0].upper())
            if getattr(self, "_active_glossary", None):
                body["glossary_id"] = self._active_glossary
        if context and level in ("full", "context") and self._context:
            body["context"] = " ".join(self._context)
        if level == "full":
            body["model_type"] = "prefer_quality_optimized"
            if tgt.split("-")[0].lower() in _DEEPL_INSTRUCTION_LANGS:
                body["custom_instructions"] = DEEPL_INSTRUCTIONS
        return body

    @staticmethod
    def _is_label(text: str) -> bool:
        """Botón, rótulo o acción ("Check", "Investigation", "Skip Page"): sin el diálogo como contexto, porque
        el modelo lo mezcla con la frase de antes ("Space" → "¡Responde!", "Investigation" → "¿Quieres ver la
        guía? Investigación")."""
        plain = re.sub(r"</?keep>", "", text).strip()
        return len(plain.split()) <= 3 and not re.search(r"[.!?…]$", plain)

    def translate_many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        labels = [i for i, t in enumerate(texts) if self._is_label(t)]
        if not labels or not self._context:
            return self._request(texts, src, tgt, context=not labels)
        rest = [i for i in range(len(texts)) if i not in set(labels)]
        out: list[str] = [""] * len(texts)
        if rest:
            for i, t in zip(rest, self._request([texts[i] for i in rest], src, tgt, context=True)):
                out[i] = t
        for i, t in zip(labels, self._request([texts[i] for i in labels], src, tgt, context=False)):
            out[i] = t
        return out

    def _request(self, texts: list[str], src: str, tgt: str, context: bool) -> list[str]:
        import requests

        if not self.api_key:
            raise TranslationError("DeepL: falta la clave API (Ajustes → Traducción)")
        host = "api-free.deepl.com" if self.api_key.endswith(":fx") else "api.deepl.com"
        if self._session is None:
            self._session = requests.Session()
        while True:
            level = self.LEVELS[self._level]
            try:
                r = self._session.post(f"https://{host}/v2/translate", json=self._body(texts, src, tgt, level, context),
                                       timeout=10, headers={"Authorization": f"DeepL-Auth-Key {self.api_key}"})
            except requests.RequestException as exc:
                raise TranslationError(f"DeepL: {exc}") from exc
            if r.status_code == 400 and self._level < len(self.LEVELS) - 1:
                # la cuenta o el idioma no admite el modelo/instrucciones/contexto: se prueba sin ello
                log.info("DeepL no acepta el modo «%s» (%s); se usa uno más sencillo", level, r.text[:200])
                self._level += 1
                continue
            break
        if r.status_code == 456:
            raise TranslationError("DeepL: cuota mensual agotada", rate_limited=True)
        if r.status_code == 429:
            raise TranslationError("DeepL: demasiadas peticiones; se reintentará", rate_limited=True)
        if r.status_code in (401, 403):
            raise TranslationError("DeepL: clave API no válida")
        if r.status_code != 200:
            raise TranslationError(f"DeepL: error HTTP {r.status_code}")
        out = [t["text"] for t in r.json()["translations"]]
        for t in texts:
            if len(t) > 25:  # solo frases de diálogo como contexto (no botones)
                self._context.append(re.sub(r"</?keep>", "", t))
        return out


class ArgosTranslator(Translator):
    """Traducción 100 % local con Argos Translate (hay que instalar los paquetes de idioma)."""

    name = "argos"
    label = "Argos Translate (offline, opcional)"
    online = False

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("argostranslate") is not None

    def translate_many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        from argostranslate import translate

        s = "en" if src in ("auto", "") else src.split("-")[0]
        t = tgt.split("-")[0]
        try:
            return [translate.translate(x, s, t) for x in texts]
        except Exception as exc:
            raise TranslationError(f"Argos: ¿está instalado el paquete {s}→{t}? ({exc})") from exc


class NoTranslator(Translator):
    """Solo OCR: muestra el texto detectado tal cual (útil para comprobar la zona o leer texto pequeño)."""

    name = "none"
    label = "Sin traducir (solo leer en voz alta o ampliar el texto)"
    online = False

    def translate_many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        return list(texts)


_MS_CODE = {"zh-CN": "zh-Hans", "zh-TW": "zh-Hant", "pt": "pt-pt"}


class MicrosoftTranslator(Translator):
    """Microsoft Translator (Azure). El plan gratuito F0 da 2 millones de caracteres al mes."""

    name = "microsoft"
    label = "Microsoft Translator (clave gratuita de Azure)"
    needs_key = True
    URL = "https://api.cognitive.microsofttranslator.com/translate"

    def __init__(self, api_key: str, region: str = ""):
        self.api_key = api_key.strip()
        self.region = region.strip()

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("requests") is not None

    def translate_many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        import requests

        if not self.api_key:
            raise TranslationError("Microsoft: falta la clave (Ajustes → Traducción)")
        params = {"api-version": "3.0", "to": _MS_CODE.get(tgt, tgt), "textType": "plain"}
        if src and src != "auto":
            params["from"] = _MS_CODE.get(src, src)
        headers = {"Ocp-Apim-Subscription-Key": self.api_key, "Content-Type": "application/json"}
        if self.region:
            headers["Ocp-Apim-Subscription-Region"] = self.region
        try:
            r = requests.post(self.URL, params=params, headers=headers, timeout=10,
                              json=[{"Text": t} for t in texts])
        except requests.RequestException as exc:
            raise TranslationError(f"Microsoft: sin conexión ({exc.__class__.__name__})") from exc
        if r.status_code == 429:
            raise TranslationError("Microsoft: demasiadas peticiones; se reintentará", rate_limited=True)
        if r.status_code == 403 and "quota" in r.text.lower():
            raise TranslationError("Microsoft: cuota mensual agotada", rate_limited=True)
        if r.status_code in (401, 403):
            raise TranslationError("Microsoft: clave o región no válidas")
        if r.status_code != 200:
            raise TranslationError(f"Microsoft: error HTTP {r.status_code}")
        return [item["translations"][0]["text"] for item in r.json()]


def _local_cls():
    from .local import LocalTranslator

    return LocalTranslator


def _claude_cls():
    from .claude import ClaudeTranslator

    return ClaudeTranslator


def _llm_cls():
    from .llm import OpenAICompatTranslator

    return OpenAICompatTranslator


TRANSLATORS: dict[str, type[Translator]] = {
    c.name: c for c in (GoogleTranslator, DeepLTranslator, MicrosoftTranslator, ArgosTranslator, NoTranslator)
}
TRANSLATORS = {"local": _local_cls(), "llm": _llm_cls(), "claude": _claude_cls(), **TRANSLATORS}


def missing_key(cfg) -> str:
    """Si el traductor elegido necesita una clave y no la tiene, devuelve su nombre ("DeepL"); si no, ""."""
    name = getattr(cfg, "translator", "")
    if name == "deepl" and not getattr(cfg, "deepl_api_key", "").strip():
        return "DeepL"
    if name == "microsoft" and not getattr(cfg, "microsoft_api_key", "").strip():
        return "Microsoft Translator"
    if name == "claude" and not getattr(cfg, "claude_api_key", "").strip():
        return "Claude"
    if name == "llm" and not getattr(cfg, "llm_api_key", "").strip():
        from .llm import PRESETS

        preset = PRESETS.get(getattr(cfg, "llm_preset", ""))
        if preset is not None and preset.needs_key:
            return preset.label.split(" (")[0]
    return ""


def create_translator(name: str, cfg=None, models_dir=None, progress=None, game: str = "") -> Translator:
    """`cfg` es la TranslationConfig (claves, hilos); `progress` recibe mensajes de descarga."""
    cls = TRANSLATORS.get(name)
    if cls is None or not cls.available():
        raise TranslationError(f"El traductor '{name}' no está disponible en este equipo")
    if name == "local":
        from .local import ModelStore

        if models_dir is None:
            from ..config import app_data_dir

            models_dir = app_data_dir() / "models"
        return cls(ModelStore(models_dir), threads=getattr(cfg, "local_threads", 2), progress=progress)
    if cls is DeepLTranslator:
        return DeepLTranslator(getattr(cfg, "deepl_api_key", "") if cfg is not None else "")
    if name == "llm":
        return cls(getattr(cfg, "llm_base_url", ""), getattr(cfg, "llm_model", ""),
                   getattr(cfg, "llm_api_key", ""), game=game, progress=progress)
    if name == "claude":
        return cls(getattr(cfg, "claude_api_key", ""), getattr(cfg, "claude_model", ""), game=game)
    if cls is MicrosoftTranslator:
        return MicrosoftTranslator(getattr(cfg, "microsoft_api_key", ""), getattr(cfg, "microsoft_region", ""))
    return cls()
