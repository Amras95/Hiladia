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

    def restore(self, translated: str) -> str | None:
        if self.xml:
            out = re.sub(r"</?keep>", "", translated)
            out = re.sub(r"<hl>\s*", "{", re.sub(r"\s*</hl>", "}", out))
            out = out.replace("{}", "")
            return html.unescape(out).strip()
        out = translated
        for token, final in self.mapping.items():
            pattern = re.compile(re.escape(token), re.IGNORECASE)
            if not pattern.search(out):
                return None
            out = pattern.sub(lambda _m, f=final: f, out)
        return out


class TermProtector:
    def __init__(self, terms: dict[str, str | None]):
        """`terms`: término -> traducción fija (None = dejarlo igual)."""
        self.terms = {t: o for t, o in terms.items() if t.strip()}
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
        return "|".join(f"{t}={self.terms.get(t) or ''}" for t in self.terms_in(text))

    def prepare(self, text: str, xml: bool = False, skip_translated: bool = False) -> Prepared:
        """`skip_translated`: los términos con traducción fija ("Boss" → "Jefa") se dejan en el texto (el
        traductor los traduce con su glosario y ajusta la gramática: "a las órdenes de la jefa")."""
        found = self.terms_in(text)
        if skip_translated:
            found = [t for t in found if not self.terms.get(t)]
        if not found:
            return Prepared(text, _keep_keys(html.escape(text, quote=False)) if xml else text, xml=xml)
        if xml:
            parts, last = [], 0
            for m in self._regex.finditer(text):
                if skip_translated and self.terms.get(m.group()):
                    continue
                parts.append(html.escape(text[last:m.start()], quote=False))
                parts.append(f"<keep>{html.escape(self.output_for(m.group()), quote=False)}</keep>")
                last = m.end()
            parts.append(html.escape(text[last:], quote=False))
            return Prepared(text, _keep_keys("".join(parts)), xml=True)

        lowered = text.lower()
        pool = [p for p in PSEUDONYMS if p.lower() not in lowered]
        token_for = {term: pool[i % len(pool)] for i, term in enumerate(found)}
        replaced = self._regex.sub(lambda m: token_for[m.group()], text)
        mapping = {tok: self.output_for(term) for term, tok in token_for.items()}
        return Prepared(text, replaced, mapping)
