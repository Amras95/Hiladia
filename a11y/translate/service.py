from __future__ import annotations


import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass

from ..glossary import GlossaryView, TermProtector
from ..glossary.protect import strip_highlights
from .cache import TranslationCache
from .engines import Translator, TranslationError

log = logging.getLogger(__name__)

FALLBACK_SECONDS = 180


_SENT_END = ".!?…"


def _follows_glossary(prot: TermProtector, src: str, tgt: str) -> bool:
    """Una traducción guardada que no lleva la traducción fija de un término del glosario ("Jefa") es de antes
    de ponerla o salió mal ("Jefae"): se vuelve a traducir."""
    for term in prot.terms_in(src) if prot else ():
        out = prot.terms.get(term)
        if out and not re.search(rf"(?<!\w){re.escape(out)}(?!\w)", tgt, re.IGNORECASE):
            return False
    return True


def implausible(src: str, tr: str) -> bool:
    """¿Traducción claramente mala de un botón o rótulo? ("Check" → "¡A ver!", "Space" → "¡Responde!",
    "Investigation" → "¿Quieres ver la guía? Investigación", "Move Camera" → "/ l Mover cámara"): el traductor
    mezcló el botón con la frase de al lado o con basura del OCR. Solo se juzgan textos cortos sin puntuación."""
    import re

    s, t = src.strip(), (tr or "").strip()
    if not s or not t:
        return False
    if "(" in t and "(" not in s:
        return True   # "Inspecting (los personajes y los objetos…)": el traductor se lió con las marcas
    if len(t.split()) >= 3:
        from .book import _garbled

        if _garbled(t, "es") >= 0.25:
            return True   # "Los Inspecting y los pbjects ganan)progresstory": traducción de una lectura rota
    if re.search(r"\b\d{1,2} de (enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|"
                 r"diciembre)\b", t) and re.search(r"\d+\s*/\s*\d+", s) and len(s.split()) <= 4:
        return True   # "3/12" (página 3 de 12) -> "3 de diciembre"
    if len(s.split()) > 3 or s[-1] in _SENT_END:
        return False
    if any(c in t for c in "?¿!¡") and not any(c in s for c in "?¿!¡"):
        return True
    if len(t.split()) > 2 * len(s.split()) + 2:
        return True
    lead = re.match(r"^[^\w«\"'(\[{]+", t)
    return bool(lead) and not re.match(r"^[^\w«\"'(\[{]+", s)


def _cache_name(engine: Translator) -> str:
    """Nombre en la caché: cambia cuando un motor mejora, para no seguir mostrando sus traducciones viejas."""
    return getattr(engine, "cache_name", "") or engine.name  # tras un bloqueo, cuánto tiempo se usa el traductor de reserva


@dataclass
class ServiceStats:
    cache_hits: int = 0
    requests: int = 0
    translated: int = 0
    protected: int = 0       # textos traducidos con términos del glosario protegidos
    unprotected_fallback: int = 0
    fallback_used: int = 0   # lotes traducidos con el traductor de reserva
    upgraded: int = 0        # textos mejorados en segundo plano (rápida -> la mejor)
    fan_hits: int = 0        # textos sustituidos por una fan-traducción
    last_error: str = ""


class TranslationService:
    """Traductor + glosario + caché (+ traductor de reserva).

    Solo consulta la red para lo que nunca se ha traducido. Si el traductor principal
    se bloquea por límite de uso y hay uno de reserva (el local), se usa ese durante
    unos minutos en vez de dejar al jugador sin traducción.
    """

    def __init__(self, translator: Translator, cache: TranslationCache | None, src: str, tgt: str,
                 glossary: GlossaryView | None = None, fallback: Translator | None = None,
                 fast: Translator | None = None, fan=None):
        self.translator = translator
        self.fan = fan  # FanIndex: líneas de fan-traducciones activas (prioridad absoluta)
        self.book = None  # TranslationBook: libro de traducciones del juego (lo ya traducido, con tus correcciones)
        self.fallback = fallback if fallback is not None and fallback.name != translator.name else None
        # Dos velocidades: "fast" (local) responde al instante y "translator" (la mejor) la sustituye
        # en segundo plano; la buena queda en caché para la próxima vez.
        self.fast = fast if fast is not None and fast.name != translator.name else None
        # "De golpe" (el overlay no enseña la provisional): la rápida no se calcula, va directo a la buena.
        # Con mucho texto, traducirlo todo antes con el motor local costaba segundos de CPU que no se veían.
        self.defer_fast = False
        self._queue: deque[str] = deque()
        self._queued: set[str] = set()
        self._upgraded: dict[str, str] = {}
        self._cond = threading.Condition()
        self._stop = False
        self._thread: threading.Thread | None = None
        self._upgrade_blocked_until = 0.0
        self._upgrade_backoff = 0.0
        self.upgrade_error = ""   # por qué no llega la traducción buena (vacío = todo bien)
        self.cache = cache
        self.src = src
        self.tgt = tgt
        self.glossary = glossary
        self.stats = ServiceStats()
        self._primary_blocked_until = 0.0

    @property
    def using_fallback(self) -> bool:
        return self.fallback is not None and time.monotonic() < self._primary_blocked_until

    # ------------------------------------------------------------------ keys
    def _protector(self) -> TermProtector:
        if self.glossary is None or self.translator.name == "none":
            return TermProtector({})
        prot = self.glossary.protector()
        prot.tgt = self.tgt   # decide qué traducciones fijas son cargos ("Boss" → "Jefa")
        return prot

    def _cache_key(self, text: str, prot: TermProtector) -> str:
        """La clave incluye los términos protegidos presentes: si el glosario cambia, se retraduce."""
        sig = prot.signature(text) if prot else ""
        return f"{text}\x1f{sig}" if sig else text

    def _engines(self) -> list[Translator]:
        engines = [self.translator, self.fallback, self.fast]
        return [t for t in dict.fromkeys(e for e in engines if e is not None) if t.name != "none"]

    # ----------------------------------------------------------------- api
    def fan_lookup(self, texts: list[str]) -> dict[str, str]:
        if not self.fan:
            return {}
        out = {}
        for t in texts:
            hit = self.fan.lookup(t)
            if hit:
                out[t] = hit[0]
        self.stats.fan_hits += len(out)
        return out

    def book_lookup(self, texts: list[str]) -> dict[str, str]:
        """Del libro de traducciones del juego: lo que corregiste tú (siempre) y lo ya traducido otras veces
        (aunque el OCR lo lea ahora con alguna letra distinta)."""
        if self.book is None or not texts:
            return {}
        out = {}
        prot = self._protector()
        for t in texts:
            e = self.book.lookup(t)
            if e is not None and (e.mine or (not implausible(t, e.tgt) and _follows_glossary(prot, t, e.tgt))):
                out[t] = e.tgt
        self.stats.cache_hits += len(out)
        return out

    def cached(self, texts: list[str]) -> dict[str, str]:
        mine = {}
        if self.book is not None:
            for t in texts:   # tus correcciones mandan sobre todo, incluso sobre una fan-traducción
                e = self.book.lookup(t)
                if e is not None and e.mine:
                    mine[t] = e.tgt
        rest = [t for t in texts if t not in mine]
        fan = self.fan_lookup(rest)
        rest = [t for t in rest if t not in fan]
        book = self.book_lookup(rest)
        rest = [t for t in rest if t not in book]
        return {**mine, **fan, **book, **self._cached(rest)}

    def _cached(self, texts: list[str]) -> dict[str, str]:
        if self.cache is None or not texts:
            return {}
        prot = self._protector()
        keys = {self._cache_key(t, prot): t for t in texts}
        result: dict[str, str] = {}
        for engine in self._engines():  # primero el principal; lo que falte, de la reserva o la rápida
            pending = [k for k, t in keys.items() if t not in result]
            if not pending:
                break
            found = self.cache.get_many(_cache_name(engine), self.src, self.tgt, pending)
            # las malas que se guardaron con versiones anteriores (botón mezclado con la frase de al lado): se piden
            # otra vez
            found = {k: v for k, v in found.items() if not implausible(keys[k], v)}
            result.update({keys[k]: v for k, v in found.items()})
            if engine is self.fast and found:
                self._enqueue([keys[k] for k in found])  # solo había la rápida: pedir la buena
        self.stats.cache_hits += len(result)
        return result

    def best_cached(self, texts: list[str]) -> dict[str, tuple[str, str]]:
        """Mejor traducción guardada de cada texto y con qué motor se hizo (para compartirla con la comunidad).
        No incluye lo que viene de una fan-traducción instalada (eso ya es de otros)."""
        if self.cache is None or not texts:
            return {}
        texts = [t for t in texts if not (self.fan and self.fan.lookup(t))]
        prot = self._protector()
        keys = {self._cache_key(t, prot): t for t in texts}
        out: dict[str, tuple[str, str]] = {}
        for engine in self._engines():  # en orden: el principal (el mejor) primero
            pending = [k for k, t in keys.items() if t not in out]
            if not pending:
                break
            name = _cache_name(engine)
            for k, v in self.cache.get_many(name, self.src, self.tgt, pending).items():
                out[keys[k]] = (v, name)
        return out

    def translate(self, texts: list[str]) -> dict[str, str]:
        """Devuelve {texto: traducción}. Si falla y no hay reserva, lanza TranslationError."""
        texts = list(dict.fromkeys(t for t in texts if t))
        if not texts:
            return {}
        result = self.cached(texts)
        missing = [t for t in texts if t not in result]
        if not missing:
            return result

        if self.fast is not None:
            if self.defer_fast and time.monotonic() >= self._upgrade_blocked_until:
                self._enqueue(missing)        # solo la buena (llega en segundo plano); mientras, el original
                return result
            pairs = self._translate_with(self.fast, missing)  # al instante
            self._enqueue(missing)                             # la buena llegará en segundo plano
            result.update(pairs)
            return result

        engine = self.fallback if self.using_fallback else self.translator
        try:
            pairs = self._translate_with(engine, missing)
        except TranslationError as exc:
            if not (exc.rate_limited and self.fallback is not None and engine is self.translator):
                raise
            log.warning("%s bloqueado (%s); se usa %s durante %d s", self.translator.name, exc,
                        self.fallback.name, FALLBACK_SECONDS)
            self._primary_blocked_until = time.monotonic() + FALLBACK_SECONDS
            engine = self.fallback
            pairs = self._translate_with(engine, missing)
        if engine is self.fallback:
            self.stats.fallback_used += 1
        result.update(pairs)
        return result

    # ------------------------------------------------------------- internals
    # ------------------------------------------------------------- en vivo
    def live_engine(self) -> Translator | None:
        """Motor para traducir texto mientras se escribe: solo el local (rápido, gratis, sin límites)."""
        if self.fast is not None:
            return self.fast
        return self.translator if self.translator.name == "local" else None

    def translate_live(self, texts: list[str]) -> dict[str, str]:
        """Traducción provisional de texto a medio escribir: no se guarda en caché ni se mejora."""
        engine = self.live_engine()
        if engine is None or not texts:
            return {}
        fan = self.fan_lookup(texts)
        rest = [t for t in texts if t not in fan]
        return {**fan, **(self._translate_with(engine, rest, store=False) if rest else {})}

    def _translate_with(self, engine: Translator, missing: list[str], store: bool = True) -> dict[str, str]:
        prot = self._protector()
        xml = bool(getattr(engine, "supports_xml_keep", False))
        # traducciones fijas del jugador: con un glosario de verdad (DeepL) el traductor las aplica él mismo; si no,
        # se "congelan" en la frase. Los cargos usados como nombre ("Boss" → "Jefa") no van al glosario de DeepL: los sustituye a lo bruto
        # ("trabajas en Jefa", "Jefae"). Se mandan como nombre de persona y se pone el cargo con su artículo.
        titles = prot.titles() if prot else {}
        fixed = {t: o for t, o in getattr(prot, "terms", {}).items() if o and t not in titles} if prot else {}
        with_glossary = False
        if hasattr(engine, "glossary_ready"):   # (sin términos: quita el glosario que hubiera)
            try:
                with_glossary = engine.glossary_ready(fixed, self.src, self.tgt)
            except Exception:
                with_glossary = False
        prepared = [prot.prepare(t, xml=xml, skip_translated=with_glossary) if (prot or xml) else None
                    for t in missing]
        to_send = [p.text if p else t for p, t in zip(prepared, missing)]
        if not xml:  # las marcas de resaltado ({palabra}) solo las entiende un traductor con XML (DeepL)
            to_send = [strip_highlights(t) for t in to_send]
        translated = self._call(engine, to_send)

        pairs: dict[str, str] = {}
        retry: list[str] = []
        for text, prep, out in zip(missing, prepared, translated):
            if not out:
                continue
            if prep is not None and (prep.mapping or prep.xml):
                restored = prep.restore(out)
                if restored is None:
                    retry.append(text)  # el traductor se comió un marcador
                    continue
                if prep.mapping or "<keep>" in prep.text:
                    self.stats.protected += 1
                out = restored
            pairs[text] = out
        if retry:
            log.info("Marcadores perdidos en %d textos; se traducen sin proteger", len(retry))
            self.stats.unprotected_fallback += len(retry)
            pairs.update({t: prot.fix_fallback(t, o) for t, o in zip(retry, self._call(engine, retry)) if o})

        self.stats.translated += len(pairs)
        self.stats.last_error = ""
        if self.book is not None and engine is self.translator and engine.name != "none":
            for t, tr in pairs.items():   # al libro, solo lo del traductor principal (no la rápida provisional)
                if t not in retry and not implausible(t, tr):
                    self.book.add(t, tr)
        if store and self.cache is not None and engine.name != "none":
            self.cache.put_many(_cache_name(engine), self.src, self.tgt,
                                {self._cache_key(t, prot): tr for t, tr in pairs.items() if t not in retry})
        return pairs

    def _call(self, engine: Translator, texts: list[str]) -> list[str]:
        self.stats.requests += 1
        try:
            return engine.translate_many(texts, self.src, self.tgt)
        except TranslationError as exc:
            self.stats.last_error = str(exc)
            raise

    # -------------------------------------------------------- segundo plano
    @property
    def pending_upgrades(self) -> int:
        with self._cond:
            return len(self._queue)

    def upgrading(self, text: str) -> bool:
        """¿Se está esperando la traducción buena de este texto? (ahora hay la rápida, provisional)"""
        with self._cond:
            return text in self._queued

    def pop_upgrades(self) -> dict[str, str]:
        """Traducciones mejoradas desde la última llamada (para cambiar las de pantalla)."""
        with self._cond:
            out, self._upgraded = self._upgraded, {}
        return out

    def _enqueue(self, texts: list[str]) -> None:
        if self.fast is None:
            return
        with self._cond:
            # se sacan del final: al revés para que lo de arriba de la pantalla (lo primero que se lee) salga antes
            for t in reversed(texts):
                if t not in self._queued:
                    self._queued.add(t)
                    self._queue.append(t)
            self._cond.notify_all()
        if self._thread is None:
            # dos peticiones a la vez: con frases que pasan rápido, la buena llega antes de que se vayan
            self._thread = threading.Thread(target=self._upgrade_loop, name="upgrade", daemon=True)
            self._thread.start()
            self._thread2 = threading.Thread(target=self._upgrade_loop, name="upgrade2", daemon=True)
            self._thread2.start()

    def _upgrade_loop(self) -> None:
        while True:
            with self._cond:
                while not self._stop and (not self._queue or time.monotonic() < self._upgrade_blocked_until):
                    self._cond.wait(0.5)
                if self._stop:
                    return
                # lo más nuevo primero (lo que está ahora en pantalla) y en tandas pequeñas (llega antes); lo viejo
                # (trozos que ya no se ven) espera. Con mucho pendiente (una pantalla llena de texto), tandas
                # grandes: cada petición cuesta casi lo mismo con 6 frases que con 20.
                size = 6 if len(self._queue) <= 12 else 20
                batch = [self._queue.pop() for _ in range(min(size, len(self._queue)))]
            try:
                pairs = self._translate_with(self.translator, batch)
                self._upgrade_backoff = 0.0
                self.upgrade_error = ""
            except TranslationError as exc:
                self.upgrade_error = str(exc)
                self._upgrade_backoff = min(120.0, max(10.0, self._upgrade_backoff * 2))
                self._upgrade_blocked_until = time.monotonic() + self._upgrade_backoff
                log.info("Mejora en segundo plano en pausa %.0f s: %s", self._upgrade_backoff, exc)
                with self._cond:
                    self._queue.extend(reversed(batch))
                continue
            except Exception:
                log.exception("Error mejorando traducciones")
                pairs = {}
            with self._cond:
                self._upgraded.update(pairs)
                self._queued.difference_update(batch)
            self.stats.upgraded += len(pairs)

    def close(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(2.0)
        t2 = getattr(self, "_thread2", None)
        if t2 is not None:
            t2.join(2.0)
