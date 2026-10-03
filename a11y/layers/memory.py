"""Memoria de los textos de cada juego: lo que ya salió otra vez no se vuelve a traducir en directo.

La caché de traducciones ya guarda cada frase traducida, pero solo sirve si el OCR lee exactamente lo mismo.
Esta memoria cubre los otros dos casos al volver a una pantalla:

- **El texto se está escribiendo** ("Well... we" de "Well... we lost. Von Karma…"): si es el principio de una
  frase que ya se vio, se pone su traducción guardada y se va mostrando al ritmo al que el juego escribe.
- **El OCR lee una letra distinta** ("Contlnue", "Von Karrna"): se reconoce la frase parecida ya vista.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from ..fan.pack import normalize_key

_NUM = re.compile(r"\d+")
PREFIX = 6          # letras con las que se agrupan las frases para buscarlas rápido
MIN_PARTIAL = 6     # un trozo más corto podría ser el principio de muchas frases
SIMILAR = 0.92


class LineMemory:
    def __init__(self, lines: list[str] | None = None):
        self._by_key: dict[str, str] = {}
        self._by_prefix: dict[str, list[str]] = {}
        self._by_len: dict[int, list[str]] = {}
        for line in lines or []:
            self.add(line)

    def __len__(self) -> int:
        return len(self._by_key)

    def add(self, text: str) -> None:
        k = normalize_key(text)
        if len(k) < 2 or k in self._by_key:
            return
        self._by_key[k] = text
        self._by_prefix.setdefault(k[:PREFIX], []).append(k)
        self._by_len.setdefault(len(k) // 8, []).append(k)

    def complete(self, partial: str) -> tuple[str, float] | None:
        """Frase ya vista que empieza por `partial` (y qué parte de ella se ha escrito ya), o None si no hay
        ninguna o si hay varias distintas posibles."""
        k = normalize_key(partial)
        if len(k) < MIN_PARTIAL:
            return None
        cands = [c for c in self._by_prefix.get(k[:PREFIX], ()) if c.startswith(k) and c != k]
        if not cands:
            return None
        longest = max(cands, key=len)
        if any(not longest.startswith(c) for c in cands):
            return None  # dos frases distintas empiezan igual: aún no se sabe cuál es
        return self._by_key[longest], len(k) / len(longest)

    def similar(self, text: str) -> str | None:
        """Frase ya vista casi igual (errores del OCR), con los mismos números."""
        k = normalize_key(text)
        if len(k) < 10:
            return None
        nums = _NUM.findall(text)
        best, best_r = None, SIMILAR
        b = len(k) // 8
        for bucket in (b - 1, b, b + 1):
            for c in self._by_len.get(bucket, ()):
                if c == k or abs(len(c) - len(k)) > max(2, len(k) // 12):
                    continue
                m = SequenceMatcher(None, c, k)
                if m.real_quick_ratio() < best_r or m.quick_ratio() < best_r:
                    continue
                r = m.ratio()
                if r >= best_r and _NUM.findall(self._by_key[c]) == nums:
                    best, best_r = c, r
        return self._by_key[best] if best else None
