"""Protege términos del glosario para que el traductor no los toque.

Dos estrategias:
- Marcadores: el término se sustituye por un pseudo-nombre inventado ("Zorbak").
  Los traductores conservan los nombres desconocidos tal cual, y la gramática de
  la frase sigue siendo natural ("el Zorbak" -> "el Somnium"). Funciona con
  cualquier traductor, incluido Google sin clave.
- XML (DeepL): <keep>término</keep> + ignore_tags, soportado de forma nativa.

Si un marcador se pierde en la traducción, `restore` devuelve None y el
servicio vuelve a traducir el texto sin protección (mejor eso que perder texto).
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

_PREFIX = ["Zor", "Vex", "Quil", "Brak", "Dov", "Jun", "Kel", "Mir", "Tav", "Xan", "Pol", "Gur"]
_SUFFIX = ["bak", "rix", "mot", "nel", "vor", "dun", "sik", "lom", "tar", "wen", "gip", "zut"]
PSEUDONYMS = [p + s for p in _PREFIX for s in _SUFFIX]
_KEY_MARK = re.compile(r"\[([A-Z0-9*]{1,2})\]")  # icono de tecla dentro de la frase ("Pulsa [Q] para…")

# Cargos usados como nombre ("Boss" → "Jefa"): al traductor le llega un nombre de persona del género del cargo, así
# la frase sale con la gramática bien ("fue invitada"), y luego se pone el cargo con su artículo donde toca
# ("trabajas para la Jefa", "Jefa, ¿me oyes?"). Nombres que DeepL deja tal cual y no tienen versión en español.
TITLE_NAMES = {"f": ["Lucinda", "Gwendolyn", "Kimberly", "Shirley"],
               "m": ["Reginald", "Wilbur", "Clifford", "Barnaby"]}
_DETERMINERS = {"la", "el", "las", "los", "una", "un", "esta", "este", "esa", "ese", "aquella", "aquel", "mi", "tu",
                "su", "nuestra", "nuestro", "vuestra", "vuestro", "otra", "otro", "lo"}


def title_gender(output: str | None, tgt: str) -> str | None:
    """"f"/"m" si la traducción fija es un cargo o nombre común en español ("Jefa", "Comandante") y no un nombre
    propio ("Kaname"); None si no."""
    if not output or not (tgt or "").lower().startswith("es") or " " in output.strip():
        return None
    word = output.strip()
    if not word.isalpha():
        return None
    low = word.lower()
    # verbos ("Check" → "Mirar", "Skip" → "Omitir") y plurales ("Controles", "Notas") no son cargos de una persona
    if low.endswith(("ar", "er", "ir", "ár", "ér", "ír")) or low.endswith("s"):
        return None
    try:
        from .extract import word_frequency
        f = word_frequency(word.lower(), "es")
    except Exception:
        f = None
    if f is None or f < 3.0:
        return None
    return "f" if word.lower().endswith("a") else "m"


def place_title(text: str, token: str, final: str, gender: str) -> str:
    """Pone el cargo en lugar del nombre de persona, con artículo si hace falta: "para Lucinda" → "para la Jefa",
    "Lucinda fue" → "La Jefa fue", "Lucinda, ¿me oyes?" → "Jefa, ¿me oyes?"."""
    art = "la" if gender == "f" else "el"
    matches = list(re.finditer(rf"(?<!\w){re.escape(token)}(?!\w)", text, re.IGNORECASE))
    for m in reversed(matches):
        s, e = m.start(), m.end()
        left = text[:s]
        brace = ""
        if left.endswith("{"):
            left, brace = left[:-1], "{"
        right = text[e:].lstrip("}").lstrip()
        nxt = right[:1]
        prev = re.search(r"(\w+)(\s+)$", left)
        if prev:
            w = prev.group(1).lower()
            if w in _DETERMINERS:
                new_left, pre = left, ""
            elif gender == "m" and w in ("de", "a"):
                joined = prev.group(1)[0] + ("l" if w == "a" else "el")      # "de el" → "del", "a el" → "al"
                new_left = left[:prev.start(1)] + joined + prev.group(2)
                pre = ""
            else:
                new_left, pre = left, f"{art} "
        else:
            last = left.rstrip()[-1:]
            if nxt in ("", ",", "!", "?", ".", "…", ";", ":") or last in ("«", '"', "“", "'", "‘"):
                new_left, pre = left, ""                # vocativo, suelto o entre comillas: sin artículo
            else:
                start = last in ("", ".", "!", "?", "¡", "¿", "…", "-", "—", ":")
                new_left, pre = left, f"{art.capitalize() if start else art} "
        text = new_left + pre + brace + final + text[e:]
    return text


def fix_title_fallback(text: str, final: str, gender: str) -> str:
    """Si el traductor no respetó el nombre y tradujo el cargo a su manera ("el jefe"), se corrige a la forma
    fija ("la Jefa")."""
    low = final.lower()
    stem = low[:-1] if low[-1:] in "aoe" else low
    if len(stem) < 3:
        return text
    forms = rf"{re.escape(stem)}[aoe]"
    if gender == "f":
        text = re.sub(rf"\b(D|d)el\s+{forms}\b", lambda m: f"{m.group(1)}e la {final}", text, flags=re.I)
        text = re.sub(rf"\b(A|a)l\s+{forms}\b", lambda m: f"{m.group(1)} la {final}", text, flags=re.I)
        text = re.sub(rf"\b(E|e)l\s+{forms}\b", lambda m: ("L" if m.group(1) == "E" else "l") + f"a {final}",
                      text, flags=re.I)
    return re.sub(rf"\b{forms}\b", final, text, flags=re.I)


def _keep_keys(xml_text: str) -> str:
    """Los iconos de tecla tampoco se traducen ni se pierden (DeepL), y las palabras {resaltadas} van como
    <hl>…</hl>: DeepL pone la marca alrededor de su traducción (para pintarla del mismo color)."""
    out = _KEY_MARK.sub(lambda m: f"<keep>{m.group()}</keep>", xml_text)
    return out.replace("{", "<hl>").replace("}", "</hl>") if out.count("{") == out.count("}") else out


def strip_highlights(text: str) -> str:
    """Sin las marcas de resaltado (para traductores que no entienden marcas)."""
    return text.replace("{", "").replace("}", "")


def _boundary_pattern(term: str) -> str:
    esc = re.escape(term)
    left = r"(?<![\w])" if term[:1].isascii() and term[:1].isalnum() else ""
    right = r"(?![\w])" if term[-1:].isascii() and term[-1:].isalnum() else ""
    return f"{left}{esc}{right}"


@dataclass
class Prepared:
    original: str
    text: str                                  # lo que se envía al traductor
    mapping: dict[str, str] = field(default_factory=dict)  # marcador -> salida final
    xml: bool = False
    titles: dict[str, str] = field(default_factory=dict)   # marcador de un cargo -> "f"/"m"

    def restore(self, translated: str) -> str | None:
        out = translated
        if self.xml:
            out = re.sub(r"</?keep>", "", out)
            out = re.sub(r"<hl>\s*", "{", re.sub(r"\s*</hl>", "}", out))
            out = html.unescape(out.replace("{}", "")).strip()
        for token, final in self.mapping.items():
            pattern = re.compile(re.escape(token), re.IGNORECASE)
            if not pattern.search(out):
                return None
            if token in self.titles:
                out = place_title(out, token, final, self.titles[token])
            else:
                out = pattern.sub(lambda _m, f=final: f, out)
        return out


class TermProtector:
    def __init__(self, terms: dict[str, str | None]):
        """`terms`: término -> traducción fija (None = dejarlo igual)."""
        self.terms = {t: o for t, o in terms.items() if t.strip()}
        self.tgt = ""          # idioma de destino (lo pone el servicio): decide qué términos son cargos
        ordered = sorted(self.terms, key=len, reverse=True)  # "Kaname Date" antes que "Date"
        self._regex = re.compile("|".join(_boundary_pattern(t) for t in ordered)) if ordered else None

    def __bool__(self) -> bool:
        return self._regex is not None

    def output_for(self, term: str) -> str:
        out = self.terms.get(term)
        return out if out else term

    def terms_in(self, text: str) -> list[str]:
        if self._regex is None:
            return []
        return list(dict.fromkeys(m.group() for m in self._regex.finditer(text)))

    def signature(self, text: str) -> str:
        """Parte de la clave de caché: cambia si cambian los términos protegidos de este texto."""
        return "|".join(f"{t}={self.terms.get(t) or ''}" + ("~c" if self.is_title(t) else "")
                        for t in self.terms_in(text))

    def is_title(self, term: str) -> bool:
        return title_gender(self.terms.get(term), self.tgt) is not None

    def titles(self) -> dict[str, str]:
        """Términos que son cargos ("Boss" → "Jefa") -> su traducción fija."""
        return {t: o for t, o in self.terms.items() if o and self.is_title(t)}

    def fix_fallback(self, source: str, translated: str) -> str:
        for t in self.terms_in(source):
            g = title_gender(self.terms.get(t), self.tgt)
            if g:
                translated = fix_title_fallback(translated, self.terms[t], g)
        return translated

    def prepare(self, text: str, xml: bool = False, skip_translated: bool = False) -> Prepared:
        """`skip_translated`: los términos con traducción fija ("Boss" → "Jefa") se dejan en el texto (el
        traductor los traduce con su glosario y ajusta la gramática: "a las órdenes de la jefa")."""
        found = self.terms_in(text)
        genders = {t: g for t in found if (g := title_gender(self.terms.get(t), self.tgt))}
        if skip_translated:
            found = [t for t in found if not self.terms.get(t) or t in genders]
        if not found:
            return Prepared(text, _keep_keys(html.escape(text, quote=False)) if xml else text, xml=xml)
        lowered = text.lower()
        names = {g: [n for n in TITLE_NAMES[g] if n.lower() not in lowered] for g in TITLE_NAMES}
        title_token = {}
        for t, g in genders.items():
            if t in found and names[g]:
                title_token[t] = names[g].pop(0)
        titles = {tok: genders[t] for t, tok in title_token.items()}
        if xml:
            parts, last = [], 0
            for m in self._regex.finditer(text):
                term = m.group()
                if term not in found:
                    continue
                parts.append(html.escape(text[last:m.start()], quote=False))
                if term in title_token:
                    parts.append(title_token[term])
                else:
                    parts.append(f"<keep>{html.escape(self.output_for(term), quote=False)}</keep>")
                last = m.end()
            parts.append(html.escape(text[last:], quote=False))
            mapping = {tok: self.terms[t] for t, tok in title_token.items()}
            return Prepared(text, _keep_keys("".join(parts)), mapping, xml=True, titles=titles)

        pool = [p for p in PSEUDONYMS if p.lower() not in lowered]
        token_for = {term: title_token.get(term) or pool[i % len(pool)] for i, term in enumerate(found)}
        replaced = self._regex.sub(lambda m: token_for.get(m.group(), m.group()), text)
        mapping = {tok: self.output_for(term) for term, tok in token_for.items()}
        return Prepared(text, replaced, mapping, titles=titles)
