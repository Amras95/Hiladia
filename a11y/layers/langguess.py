"""¿Está ya este texto en el idioma al que se traduce?

Si el OCR lee un texto que ya está en español (el juego lo trae así, o la captura está viendo nuestra propia
traducción), no hay que traducirlo otra vez ni taparlo con otra letra: se dejaría tal cual. Se mira, palabra a
palabra, en qué idioma es frecuente cada una (wordfreq).
"""
from __future__ import annotations

import functools
import re

_WORD = re.compile(r"[^\W\d_]{2,}", re.UNICODE)


@functools.lru_cache(maxsize=20000)
def _zipf(word: str, lang: str) -> float:
    from ..glossary.extract import word_frequency

    f = word_frequency(word, lang)
    return float(f) if f is not None else -1.0


def already_in(text: str, target: str, source: str = "en") -> bool:
    """True si el texto parece estar ya en `target` (y no en `source`)."""
    tgt = (target or "").split("-")[0].lower()
    src = (source or "en").split("-")[0].lower()
    if src == "auto":
        src = "en"
    if not tgt or tgt == src:
        return False
    words = [w.lower() for w in _WORD.findall(text)]
    if len(words) < 3:
        return False
    in_tgt = in_src = 0
    for w in words:
        zt, zs = _zipf(w, tgt), _zipf(w, src)
        if zt < 0 or zs < 0:
            return False   # sin wordfreq no se puede saber
        if zt >= 2.5 and zt - zs >= 1.0:
            in_tgt += 1
        elif zs >= 2.5 and zs - zt >= 1.0:
            in_src += 1
    return in_tgt >= 0.6 * len(words) and in_src <= 0.15 * len(words)
