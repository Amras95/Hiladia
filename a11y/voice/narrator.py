"""Lee en voz alta las frases traducidas (solo diálogos: los menús y botones no).

- Cada frase se lee una vez, cuando su traducción ya no cambia (espera un poco a la traducción buena si está
  llegando en segundo plano).
- Si el jugador pasa a la frase siguiente, se corta la anterior.
- Voz: femenina si habla una chica, masculina si habla un chico (por el nombre del personaje) y neutra si no se
  ve a nadie mover la boca (narración, pensamientos) o no se sabe quién habla.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass

from .speakers import SpeakerBook
from .tts import Player, TtsEngine, Voice, create_engine, pick_defaults, voices_for

log = logging.getLogger(__name__)

_KEY_MARK = re.compile(r"\s*\[([A-Za-z0-9*]{1,2})\]\s*")  # icono de tecla dentro de la frase


def speakable(text: str) -> str:
    """«Pulsa [Q] para…» se lee «Pulsa Q para…» (sin corchetes; sin nada si no se sabe la tecla)."""
    text = text.replace("{", "").replace("}", "")   # palabras resaltadas: se leen igual
    return re.sub(r"\s+([,.;:!?])", r"\1", _KEY_MARK.sub(
        lambda m: f" {m.group(1)} " if m.group(1) != "*" else " ", text)).strip()


STABLE = 0.7           # s que la traducción tiene que estar quieta antes de leerla
STABLE_IMPROVING = 1.6  # … si aún está llegando la traducción buena en segundo plano


@dataclass
class Line:
    dialog_id: str
    text: str
    gender: str
    since: float


def choose_gender(speaker_gender: str | None, talking: bool | None, by_character: bool,
                  neutral_if_still: bool) -> str:
    """f / m / n según quién habla y si se le ve mover la boca."""
    if not by_character:
        return "n"
    if talking is False and neutral_if_still:
        return "n"  # nadie mueve la boca: narración o pensamiento
    return speaker_gender if speaker_gender in ("f", "m") else "n"


class Narrator:
    """Decide qué leer y con qué voz; la síntesis y el audio van en su propio hilo."""

    def __init__(self, cfg, book: SpeakerBook, game: str, lang: str, wikis: list[str] | None = None,
                 engine: TtsEngine | None = None, player: Player | None = None, source_lang: str = "en",
                 translating: bool = True):
        self.cfg = cfg                  # VoiceConfig
        self.book = book
        self.game = game
        self.target_lang = lang
        self.source_lang = "en" if source_lang in ("", "auto") else source_lang
        self.translating = translating  # False con el traductor «Sin traducir»
        self.wikis = wikis or []
        self.engine = engine if engine is not None else create_engine()
        self.player = player or Player()
        self._voices: list[Voice] | None = None
        self._pending: dict[str, Line] = {}
        self._spoken: dict[str, str] = {}   # dialog_id -> texto ya leído
        self._req: tuple | None = None
        self._cond = threading.Condition()
        self._stop = False
        self._thread = threading.Thread(target=self._loop, name="narrator", daemon=True)
        self._thread.start()
        self.error = ""

    @property
    def reads_original(self) -> bool:
        return getattr(self.cfg, "read", "translation") == "original" or not self.translating

    @property
    def lang(self) -> str:
        """Idioma de lo que se lee: el del juego si se lee el texto original, si no el de la traducción."""
        return self.source_lang if self.reads_original else self.target_lang

    # --------------------------------------------------------------- voces
    def voices(self) -> list[Voice]:
        if self._voices is None:
            try:
                self._voices = self.engine.voices() if self.engine else []
            except Exception as exc:
                log.warning("No se pudieron leer las voces de Windows: %s", exc)
                self.error = f"No se pudieron leer las voces de Windows ({exc})"
                self._voices = []
        return self._voices

    def voice_for(self, gender: str) -> Voice | None:
        voices = self.voices()
        wanted = {"f": self.cfg.female, "m": self.cfg.male, "n": self.cfg.neutral}.get(gender, "")
        base = self.lang.split("-")[0].lower()
        if wanted:
            v = next((v for v in voices if v.id == wanted or v.name == wanted), None)
            if v is not None and v.lang.lower().split("-")[0] == base:
                return v  # la elegida, si habla el idioma que toca leer (si no, leería con acento)
        defaults = pick_defaults(voices, self.lang)
        return defaults.get(gender) or defaults.get("n") or (voices_for(voices, self.lang) or voices or [None])[0]

    # ----------------------------------------------------------- resultados
    def feed(self, result) -> None:
        """Cada resultado del pipeline: busca la frase de diálogo que hay que leer."""
        if result.paused:
            self.stop()
            return
        now = time.monotonic()
        need = STABLE_IMPROVING if getattr(result, "improving", 0) else STABLE
        seen = set()
        original = self.reads_original
        for it in result.items:
            if it.role != "dialogue" or not it.translation or it.live or it.stuck:
                continue  # (la traducción también marca que el texto ya terminó de escribirse)
            if original and it.progress is not None:
                continue  # el texto original aún se está escribiendo
            text = speakable(it.original if original else it.translation)
            did = it.dialog_id or it.key
            seen.add(did)
            if self._spoken.get(did) == text:
                continue
            g = choose_gender(self.book.gender(self.game, it.speaker), it.talking,
                              self.cfg.by_character, self.cfg.neutral_if_still)
            if it.speaker and self.book.gender(self.game, it.speaker) is None:
                self.book.seen(self.game, it.speaker)
                self.book.lookup_async(self.game, it.speaker, self.wikis)
            line = self._pending.get(did)
            if line is None or line.text != text:
                self._pending[did] = Line(did, text, g, now)
                continue
            line.gender = g
            wait = STABLE if original else need  # el original no espera a ninguna traducción
            if now - line.since >= wait and did not in self._spoken:
                self._spoken[did] = text
                self.say(text, g)
        for did in [d for d in self._pending if d not in seen]:
            del self._pending[did]
        if len(self._spoken) > 300:
            for k in list(self._spoken)[:100]:
                del self._spoken[k]

    def say(self, text: str, gender: str) -> None:
        with self._cond:
            self._req = (text, gender)
            self._cond.notify()

    def stop(self) -> None:
        """Calla ya (cambio de ventana, «Detener»…)."""
        with self._cond:
            self._req = None
        try:
            self.player.stop()
        except Exception:
            pass

    def close(self) -> None:
        self.stop()
        with self._cond:
            self._stop = True
            self._cond.notify()

    def _loop(self) -> None:
        while True:
            with self._cond:
                while self._req is None and not self._stop:
                    self._cond.wait(0.5)
                if self._stop:
                    return
                (text, gender), self._req = self._req, None
            if self.engine is None:
                self.error = "No hay voces de Windows disponibles"
                continue
            try:
                voice = self.voice_for(gender)
                wav = self.engine.synthesize(text, voice, self.cfg.rate)
                with self._cond:
                    stale = self._req is not None  # ya hay otra frase: esta no se reproduce
                if not stale:
                    self.player.play(wav)
                    log.debug("Leyendo (%s, %s): %s", gender, voice.name if voice else "?", text[:60])
                self.error = ""
            except Exception as exc:
                log.warning("No se pudo leer en voz alta: %s", exc)
                self.error = f"No se pudo leer en voz alta ({exc})"
