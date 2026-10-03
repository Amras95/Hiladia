"""Detección de candidatos a término propio del juego (nombres, lugares, conceptos).

Heurística para alfabetos latinos:
- Una palabra (o secuencia de palabras) en Mayúscula *en mitad de una frase* es
  una pista fuerte de nombre propio: "...open the Somnium with Kaname Date."
- Al principio de frase la mayúscula no dice nada, salvo si la secuencia tiene
  varias palabras ("Kaname Date said...") o es un rótulo de nombre aislado.
- Las palabras funcionales y el vocabulario típico de interfaz nunca cuentan.
- La contraevidencia (ver el término en minúscula, "date") se cuenta aparte.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Palabras que aparecen con mayúscula por razones gramaticales o de interfaz.
STOPWORDS = {w.lower() for w in """
a an the and or but nor so yet for of in on at to from by with without into onto upon about above below over
under after before between through during against among around behind beyond near off out up down via per
i i'm i've i'll i'd me my mine myself we us our ours you your yours he him his she her hers it its they them their
theirs this that these those who whom whose which what when where why how there here
is are was were be been being am do does did done have has had having will would shall should can could may
might must let let's not no yes ok okay oh ah hey hi hello well now then just also too very really still even
only all any some none each every both either neither other another such same own more most less least many much
few several one two three four five six seven eight nine ten first second third last next new old good great
mr mrs ms dr sir madam lord lady
if else because since unless until while though although as than like
press hold tap click select choose confirm cancel back return exit quit start continue resume pause play
new load save saved saving loading options settings menu main game controls control audio video sound music
graphics display language subtitles subtitle difficulty easy normal hard yes no accept decline equip use drop
inventory items item map quest quests journal skills skill status stats level lv hp mp sp xp exp gold money
attack defend defense magic skip auto log history system data chapter episode stage area day night
up down left right tutorial tip tips hint warning error note notice loading complete completed failed success
""".split()}

# Conectores permitidos dentro de un nombre: "Kingdom of Hyrule", "Juan de la Cruz"
CONNECTORS = {"of", "the", "de", "del", "la", "las", "los", "el", "von", "van", "der", "da", "di", "du", "le"}

# Partículas que forman parte del nombre cuando van en mayúscula: "Von Karma", "Van Zieks", "De la Cruz"
PARTICLES = {"von", "van", "der", "de", "del", "da", "di", "du", "le", "la", "el", "al", "mac", "mc"}

_WORD = re.compile(r"[^\W\d_][\w'’\-]*", re.UNICODE)
_SENTENCE_END = re.compile(r"[.!?…:;\"“”«»「」『』()\[\]—–]|^\s*-\s")


@dataclass
class Candidate:
    term: str
    strong: bool   # evidencia fuerte (mitad de frase / rótulo de varias palabras)


def _is_cap(word: str) -> bool:
    return word[:1].isupper() and not (len(word) > 1 and word.isupper())


def _strip_possessive(word: str) -> str:
    for suf in ("'s", "’s", "'", "’"):
        if word.endswith(suf) and len(word) > len(suf) + 1:
            return word[: -len(suf)]
    return word


def is_mostly_upper(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) / len(letters) > 0.7


def _add(found: dict[str, "Candidate"], words: list[str], strong: bool) -> None:
    if len(words[0]) < 2:
        return
    term = " ".join(words)
    prev = found.get(term)
    if prev is None or (strong and not prev.strong):
        found[term] = Candidate(term, strong)


def is_title_case(text: str) -> bool:
    """"Winter Wing Photo", "Used Blowtorch": varias palabras casi todas en mayúscula y sin punto final."""
    if re.search(r"[.!?…。]\s*[\"'”»)]*\s*$", text.strip()):
        return False
    words = [w for w in _WORD.findall(text) if w.lower() not in CONNECTORS and len(w) > 1]
    if len(words) < 2:
        return False
    caps = sum(1 for w in words if w[:1].isupper())
    return caps / len(words) >= 0.75


def extract_candidates(text: str, max_words: int = 4) -> list[Candidate]:
    """Devuelve candidatos únicos del texto (sin duplicados)."""
    if is_mostly_upper(text) or is_title_case(text):
        # TODO EN MAYÚSCULAS o Mayúscula En Cada Palabra (títulos, nombres de objetos como
        # "Used Blowtorch" o "Winter Wing Photo"): ahí la mayúscula no indica nombre propio
        return []
    tokens: list[tuple[str, bool]] = []  # (palabra, empieza_frase)
    breaks: set[int] = set()             # índices de palabras precedidas de puntuación (",", "-"…)
    sentence_start = True
    pos = 0
    for m in _WORD.finditer(text):
        between = text[pos:m.start()]
        if _SENTENCE_END.search(between):
            sentence_start = True
        if between.strip():
            breaks.add(len(tokens))
        tokens.append((_strip_possessive(m.group()), sentence_start))
        sentence_start = False
        pos = m.end()

    found: dict[str, Candidate] = {}
    i = 0
    while i < len(tokens):
        word, starts = tokens[i]
        if not _is_cap(word):
            i += 1
            continue
        seq = [(word, starts)]
        j = i + 1
        while j < len(tokens) and len(seq) < max_words:
            w, s = tokens[j]
            if s or j in breaks:  # "Kaname Date, Agent…": la coma corta el nombre
                break
            if _is_cap(w):
                seq.append((w, s))
                j += 1
            elif (w.lower() in CONNECTORS and j + 1 < len(tokens) and _is_cap(tokens[j + 1][0])
                  and not tokens[j + 1][1]):
                seq.append((w, s))
                j += 1
            else:
                break
        i = j
        words = [w for w, _ in seq]
        at_start = seq[0][1]
        # Recortar palabras funcionales/interfaz al principio y al final
        while words and words[0].lower() in STOPWORDS | CONNECTORS and not (
                words[0].lower() in PARTICLES and words[0][:1].isupper() and len(words) > 1):
            words.pop(0)
            at_start = False if words else at_start
        while words and words[-1].lower() in STOPWORDS | CONNECTORS:
            words.pop()
        if not words or any(w.lower() in STOPWORDS for w in words if w.lower() not in CONNECTORS):
            # Si contiene vocabulario de interfaz en medio ("Press Start Button") se descarta
            continue
        if not at_start:
            _add(found, words, strong=True)
        else:
            # Al inicio de frase la mayúscula de la primera palabra es gramatical:
            # "Follow Kaname Date." -> "Follow Kaname Date" (débil) + "Kaname Date" (fuerte)
            _add(found, words, strong=False)
            tail = words[1:]
            while tail and tail[0].lower() in CONNECTORS:
                tail.pop(0)
            if tail:
                _add(found, tail, strong=True)
    return list(found.values())


_WF_LANGS = {"en", "es", "fr", "de", "it", "pt", "ru", "pl", "ca", "ja", "ko", "zh"}


def word_frequency(word: str, lang: str = "en") -> float | None:
    """Frecuencia Zipf de la palabra en el idioma (0 = inexistente, 7 = "the").

    Devuelve None si `wordfreq` no está instalado (entonces no se filtra por frecuencia).
    """
    try:
        from wordfreq import zipf_frequency
    except ImportError:
        return None
    code = (lang or "en").split("-")[0]
    try:
        return zipf_frequency(word, code if code in _WF_LANGS else "en")
    except Exception:  # p. ej. japonés sin MeCab instalado: no se filtra por frecuencia
        return None


COMMON_ZIPF = 3.3  # "potion" ≈ 3.3, "sword" ≈ 4.4, "Somnium" ≈ 1.5, "Kaname" ≈ 1.9


def is_common_word(word: str, lang: str = "en") -> bool:
    f = word_frequency(word, lang)
    return f is not None and f >= COMMON_ZIPF


def has_uncommon_word(term: str, lang: str = "en") -> bool:
    """Un nombre propio suele tener al menos una palabra rara ("Kaname Date", "Kingdom of Hyrule").
    "Iron Sword" o "Health Potion" son objetos con palabras comunes: mejor traducirlos."""
    words = [w for w in term.split() if w.lower() not in CONNECTORS]
    return any(not is_common_word(w, lang) for w in words)


def lowercase_occurs(term: str, text: str) -> bool:
    """¿Aparece el término escrito en minúscula (como palabra normal) dentro del texto?"""
    low = term.lower()
    if low == term:
        return False
    return re.search(rf"(?<![\w]){re.escape(low)}(?![\w])", text) is not None
