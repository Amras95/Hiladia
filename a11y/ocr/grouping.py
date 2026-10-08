"""Une líneas OCR en párrafos para traducir frases completas y no trozos sueltos."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .base import OcrLine

_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Clave estable para caché/comparación: NFC, espacios colapsados."""
    return _WS.sub(" ", unicodedata.normalize("NFC", text)).strip()


def letter_count(text: str) -> int:
    return sum(1 for c in text if c.isalpha())


@dataclass
class Paragraph:
    lines: list[OcrLine] = field(default_factory=list)
    cjk: bool = False

    @property
    def text(self) -> str:
        out = ""
        for line in self.lines:
            t = line.text.strip()
            if not out:
                out = t
            elif self.cjk:
                out += t
            elif out.endswith("-") and t[:1].islower():  # palabra partida con guion
                out = out[:-1] + t
            else:
                out += " " + t
        return normalize(out)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        x0 = min(l.x for l in self.lines)
        y0 = min(l.y for l in self.lines)
        x1 = max(l.x + l.w for l in self.lines)
        y1 = max(l.y + l.h for l in self.lines)
        return x0, y0, x1 - x0, y1 - y0

    @property
    def confidence(self) -> float:
        return sum(l.confidence for l in self.lines) / len(self.lines)


def _color_dist(a, b) -> float:
    return sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)) ** 0.5


_LABEL_END = ".,;!?…-—'\"”»)"


def _is_label(text: str) -> bool:
    """Texto de botón/menú/título: corto (≤ 3 palabras), empieza en mayúscula o número y no acaba en puntuación."""
    t = text.strip()
    if not t or t[-1] in _LABEL_END:
        return False
    return len(t.split()) <= 3 and len(t) <= 28 and (t[0].isupper() or t[0].isdigit())


_END = re.compile(r"[.!?…。！？][\"'”»)\]]*$")


def new_sentence(before: str, after: str) -> bool:
    """¿Lo de después empieza otra frase u otra cosa? ("This show..." | "Look"; "…question again?" | "BIE-TV"):
    lo de antes acaba en punto, interrogación, exclamación o puntos suspensivos y lo de después empieza en
    mayúscula o número. Dos trozos así, separados por un hueco o un icono, no son la misma frase partida."""
    a, b = before.rstrip(), after.lstrip()
    return bool(a) and bool(b) and _END.search(a) is not None and (b[0].isupper() or b[0].isdigit())


def name_column(lines: list[OcrLine]) -> tuple[set[int], set[int]]:
    """Historial de conversación (o lista con etiquetas): una columna de nombres cortos ("Host", "Boss",
    "Tutorial") con cada frase a su derecha. Devuelve (ids de los nombres, ids de las frases que empiezan junto a
    un nombre): ni el nombre se pega a su frase ni una frase se une a la de la entrada anterior."""
    labels = [l for l in lines if _is_label(l.text) and len(l.text.strip()) <= 18]
    names: set[int] = set()
    starts: set[int] = set()
    for a in labels:
        h = max(1.0, a.h)
        if not any(b is not a and abs(b.x - a.x) <= 0.6 * h and abs(b.y - a.y) > 0.8 * h for b in labels):
            continue  # un nombre suelto no es una columna
        right = [t for t in lines if t is not a and t.x >= a.x + a.w - 0.3 * h and t.x - (a.x + a.w) <= 5 * h
                 and min(t.y + t.h, a.y + a.h) - max(t.y, a.y) > 0.4 * min(h, t.h)]
        if not right:
            continue
        first = min(right, key=lambda t: t.x)
        names.add(id(a))
        starts.add(id(first))
    if len(names) < 2:
        return set(), set()
    return names, starts


def merge_row_segments(lines: list[OcrLine], names: set[int] | None = None,
                       starts: set[int] | None = None) -> list[OcrLine]:
    """El OCR a veces parte una línea en trozos ("…how things" + "went down."): se vuelven a unir.
    `names`/`starts`: ids de la columna de nombres y de las frases junto a ellos (ver `name_column`); las líneas
    resultantes que empiezan una entrada llevan `entry_start = True`."""
    names, starts = names or set(), starts or set()
    merged: list[OcrLine] = []
    keep_apart: set[int] = set()
    for line in sorted(lines, key=lambda l: l.x):
        target = None
        for m in merged:
            if id(m) in keep_apart or id(line) in names:
                continue  # el nombre de la columna de nombres va aparte de su frase
            h = max(1.0, min(m.h, line.h))
            v_overlap = min(m.y + m.h, line.y + line.h) - max(m.y, line.y)
            gap = line.x - (m.x + m.w)
            if v_overlap >= 0.5 * h and -0.5 * h <= gap <= 1.2 * h:
                if max(m.h, line.h) / h > 1.8:
                    continue  # letra de otro tamaño: otra cosa al lado (un aviso de Steam junto al copyright)
                if gap > 0.6 * h and new_sentence(m.text, line.text):
                    continue  # otra frase u otro rótulo ("…question again?" | "BIE-TV"), no una frase partida
                if gap > 0.25 * h and _is_label(m.text) and _is_label(line.text):
                    continue  # botones en fila ("History", "Autoplay", "Options"), no una frase partida
                if (gap > 0.5 * h and m.fg is not None and line.fg is not None and _color_dist(m.fg, line.fg) > 70
                        and line.text.lstrip()[:1].isupper()):
                    continue  # otro color: el nombre de quien habla junto a su frase (historial). Pero si lo de
                    # después sigue la frase ("By choosing" + "«Look», you can…": una palabra resaltada), se une
                target = m
                break
        if target is None:
            copy = OcrLine(line.text, line.x, line.y, line.w, line.h, line.confidence, line.bg, line.fg,
                           list(line.icons), list(line.highlights), line.skew, line.persp)
            if id(line) in names:
                keep_apart.add(id(copy))
            merged.append(copy)
            if id(line) in starts:
                copy.entry_start = True
            continue
        x1 = max(target.x + target.w, line.x + line.w)
        y0, y1 = min(target.y, line.y), max(target.y + target.h, line.y + line.h)
        total = max(1.0, target.w + line.w)
        target.confidence = (target.confidence * target.w + line.confidence * line.w) / total
        target.text = target.text.rstrip() + " " + line.text.strip()
        target.icons += line.icons
        target.highlights += line.highlights
        target.skew = target.skew if abs(target.skew) >= abs(line.skew) else line.skew
        target.persp = max(target.persp, line.persp)
        target.y, target.w, target.h = y0, x1 - target.x, y1 - y0
    return merged


# Línea de un chat o registro: "[Guild] Aldo: …", "<Party> Brina: …", "Cyrus: …". Cada una es un mensaje (de
# alguien distinto): no se une a la de arriba aunque tenga la misma letra y esté pegada
_CHAT_LINE = re.compile(r"^\s*(?:[\[<【(][^\]>】)]{1,20}[\]>】)]\s*\S|[A-Z][\w'.-]{1,15}(?: [A-Z][\w'.-]{1,15})?:\s+\S)")


def _belongs(par: Paragraph, line: OcrLine) -> bool:
    last = par.lines[-1]
    if _CHAT_LINE.match(line.text) and (_CHAT_LINE.match(par.lines[0].text)
                                        or last.text.rstrip()[-1:] in (".", "!", "?", "…")):
        return False   # mensajes de un chat: cada uno aparte
    h = max(1.0, min(last.h, line.h))
    if not 0.6 <= line.h / max(1.0, last.h) <= 1.6:
        return False  # tamaños de letra muy distintos -> elementos distintos
    if last.bg is not None and line.bg is not None and _color_dist(last.bg, line.bg) > 60:
        return False  # fondos distintos: p. ej. la placa del nombre y el cuadro de diálogo
    prev0 = last.text.rstrip()
    # la frase sigue en la línea de abajo (lo de arriba no acaba en punto y esto empieza en minúscula): el color
    # medido puede cambiar por una palabra resaltada ("{talk} to them."), pero es la misma frase
    first = line.text.lstrip()[:1]
    goes_on = bool(prev0) and prev0[-1] not in ".!?…:" and (first.islower() or first in "«\"“'(")
    if (not goes_on and last.fg is not None and line.fg is not None
            and _color_dist(last.fg, line.fg) > 90):
        return False  # letras de otro color: el nombre (dorado) encima de su frase (blanca)
    gap = line.y - (last.y + last.h)
    if not -0.35 * h <= gap <= 0.6 * h:
        return False
    prev = last.text.rstrip()
    if prev and prev[-1] not in ".,;:!?…-—'\"”»)" and line.text.lstrip()[:1].isupper():
        # Títulos apilados ("Episode 3" / "Turnabout Legacy"): sin puntuación, mayúscula y otro tamaño
        if max(line.h, last.h) / max(1.0, min(line.h, last.h)) > 1.2:
            return False
        # Opciones de menú una debajo de otra ("Load" / "Title Selection", "AAI2: …" / "Episode 3"):
        # líneas cortas, sin puntuación final, cada una empezando en mayúscula. Una frase partida en dos
        # líneas acaba en punto o es más larga.
        if len(par.lines) == 1 and _is_label(prev) and _is_label(line.text):
            return False
    overlap = min(last.x + last.w, line.x + line.w) - max(last.x, line.x)
    aligned_left = abs(last.x - line.x) <= 1.5 * h
    return overlap > 0.3 * min(last.w, line.w) or aligned_left


def group_lines(lines: list[OcrLine], cjk: bool = False) -> list[Paragraph]:
    paragraphs: list[Paragraph] = []
    names, starts = name_column(lines)
    merged = merge_row_segments(lines, names, starts)
    for line in sorted(merged, key=lambda l: (l.y, l.x)):
        if not line.text.strip():
            continue
        target = None
        for par in reversed(paragraphs):
            if getattr(line, "entry_start", False):
                break   # una entrada nueva del historial (con su nombre al lado): párrafo nuevo
            if _belongs(par, line):
                target = par
                break
        if target is None:
            paragraphs.append(Paragraph([line], cjk=cjk))
        else:
            target.lines.append(line)
    return paragraphs


def filter_lines(lines: list[OcrLine], min_confidence: float) -> list[OcrLine]:
    return [l for l in lines if l.confidence >= min_confidence and l.text.strip()]


def keep_paragraph(text: str, min_chars: int, ignore_numeric: bool) -> bool:
    letters = letter_count(text)
    if letters < min_chars:
        return False
    if ignore_numeric:
        # "HP 120/120", "x3", "Lv. 45": pocas letras frente a muchos dígitos/símbolos
        digits = sum(1 for c in text if c.isdigit())
        if digits and letters <= 3 and digits >= letters:
            return False
    return True


_KEYCAP_SPACED = re.compile(r"^([A-Z0-9])\s+([A-Z].*)$")       # "R History", "O Autoplay"
_KEYCAP_GLUED = re.compile(r"^([A-Z0-9])([A-Z][a-z]{2,}\S*)(.*)$")  # "GOptions", "RHistory"


def strip_keycap(text: str, lang: str = "en") -> tuple[str, bool]:
    """Quita el icono de tecla que el OCR lee pegado a un botón ("R History" -> "History").

    Muchos juegos muestran la tecla en un cuadradito delante de la acción; el OCR lo lee como una letra
    más, y entonces el traductor recibe "GOptions" y el parche tapa también el icono. Solo se aplica a
    etiquetas cortas. Devuelve (texto, se_quitó).
    """
    t = text.strip()
    if not _is_label(t):
        return text, False
    m = _KEYCAP_SPACED.match(t)
    if m and len(m.group(2).split()) <= 2:
        return m.group(2), True
    m = _KEYCAP_GLUED.match(t)
    if m:
        from ..glossary.extract import word_frequency

        whole, rest = word_frequency((m.group(1) + m.group(2)).lower(), lang), word_frequency(m.group(2).lower(), lang)
        if whole is not None and rest is not None and whole < 1.0 and rest >= 1.5:
            return (m.group(2) + m.group(3)).strip(), True
    return text, False


_SHORT_WORDS = {"a", "i", "to", "of", "in", "on", "at", "is", "it", "an", "or", "be", "do", "go", "up", "we", "me",
                "my", "so", "no", "by", "as", "if", "he", "us"}
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z][a-z])")


def _split_glued(word: str, lang: str) -> str | None:
    """"pressthe" -> "press the", "Optionsand" -> "Options and": palabras que el OCR pegó (sin el espacio)."""
    from ..glossary.extract import word_frequency

    low = word.lower()
    whole = word_frequency(low, lang)
    if whole is None or whole >= 2.0 or len(low) < 6 or not low.isalpha():
        return None

    def score(piece: str) -> float | None:
        f = word_frequency(piece, lang) or 0.0
        if piece in _SHORT_WORDS:
            return f
        return f if len(piece) >= 3 and f >= 3.5 else None

    # menos trozos; a igualdad, los más corrientes ("Options and", no "Option sand")
    best: dict[int, tuple[int, float, list[int]]] = {0: (0, 0.0, [])}
    for end in range(1, len(low) + 1):
        for start in range(max(0, end - 14), end):
            if start not in best:
                continue
            sc = score(low[start:end])
            if sc is None:
                continue
            n, tot, cuts0 = best[start]
            cand = (n + 1, tot + sc, cuts0 + [end])
            if end not in best or (cand[0], -cand[1]) < (best[end][0], -best[end][1]):
                best[end] = cand
    cuts = best[len(low)][2] if len(low) in best else None
    if not cuts or len(cuts) < 2 or len(cuts) > 3:
        return None
    out, prev = [], 0
    for c in cuts:
        out.append(word[prev:c])
        prev = c
    return " ".join(out)


def fix_glued_words(text: str, lang: str = "en") -> str:
    """Repara palabras pegadas por el OCR ("Just pressthe button", "SkipPage", "OptionsandLook") para que el
    traductor las entienda. Los nombres propios raros ("Kaname", "Somnium") no se tocan: solo se parte si todos
    los trozos son palabras corrientes."""
    if lang.split("-")[0] not in ("en", "es", "fr", "de", "it", "pt"):
        return text
    out = []
    for tok in text.split(" "):
        core = tok.strip(".,;:!?…'\"()[]{}«»")
        if len(core) >= 6 and core.isalpha():
            pieces = []
            for part in _CAMEL.split(core):
                pieces.append(_split_glued(part, lang) or part)
            fixed = " ".join(pieces)
            if fixed != core:
                from ..glossary.extract import word_frequency

                if all(p.lower() in _SHORT_WORDS or (word_frequency(p.lower(), lang) or 0) >= 3.0
                       for p in fixed.split()):
                    tok = tok.replace(core, fixed)
        out.append(tok)
    return " ".join(out)
