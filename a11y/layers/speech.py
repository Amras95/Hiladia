"""Quién habla: qué textos son diálogo (y no menús), de quién es y si se ve a alguien mover la boca.

- Diálogo: frases (no etiquetas cortas de botón o menú).
- Personaje: la placa con su nombre que suele haber justo encima del cuadro de diálogo ("Fender").
- Boca que se mueve: mientras el juego escribe una frase, se mira si cambia una zona pequeña de la pantalla
  fuera de los textos (la boca animada del personaje). Si cambia todo (cámara, fundido) no cuenta; si no cambia
  nada, es narración o un pensamiento.
"""
from __future__ import annotations

import time
from collections import deque

import numpy as np

from ..ocr.grouping import _is_label

Rect = tuple[int, int, int, int]


def is_dialogue(text: str, lines: int) -> bool:
    letters = sum(c.isalpha() for c in text)
    if letters < 10 or _is_label(text):
        return False
    return lines >= 2 or len(text.split()) >= 4


def find_speaker(dialogue_rect: Rect, labels: list[tuple[str, Rect]]) -> str:
    """La etiqueta corta justo encima (o arriba a la izquierda) del cuadro de diálogo: la placa del nombre."""
    dx, dy, dw, dh = dialogue_rect
    best, best_d = "", 1e9
    for text, (x, y, w, h) in labels:
        bottom = y + h
        if not (dy - 3.5 * h <= bottom <= dy + 0.3 * h):
            continue  # ni pegada encima ni en la primera línea
        if x + w < dx - 2 * h or x > dx + 0.6 * dw:
            continue  # tiene que estar sobre la parte izquierda del cuadro
        words = text.split()
        if not (1 <= len(words) <= 3) or not text[:1].isupper():
            continue
        d = abs(dy - bottom) + 0.3 * abs(x - dx)
        if d < best_d:
            best, best_d = text.strip(), d
    return best


class MouthWatcher:
    """¿Hay alguien hablando en pantalla? Movimiento pequeño y localizado fuera de los textos."""

    CELL = 16
    ACTIVE = 6.0          # diferencia media de una zona para contar como "se mueve"
    MAX_SHARE = 0.05      # si se mueve más del 5 % de la pantalla, es la cámara o un fundido: no cuenta

    def __init__(self):
        self._prev: np.ndarray | None = None
        self.samples: deque[tuple[float, bool]] = deque(maxlen=200)

    def observe(self, small: np.ndarray, exclude: list[tuple[int, int, int, int]], cut_y: int | None,
                now: float | None = None) -> bool | None:
        """`small`: miniatura en grises; `exclude`: rectángulos (en la miniatura) de los textos; `cut_y`: a partir
        de esa fila empieza el cuadro de diálogo (no se mira)."""
        now = time.monotonic() if now is None else now
        prev, self._prev = self._prev, small
        if prev is None or prev.shape != small.shape:
            return None
        diff = np.abs(small.astype(np.int16) - prev.astype(np.int16)).astype(np.float32)
        h, w = diff.shape
        valid = np.ones_like(diff, dtype=bool)
        if cut_y is not None:
            valid[max(0, cut_y):, :] = False
        for x, y, ew, eh in exclude:
            valid[max(0, y):max(0, y + eh), max(0, x):max(0, x + ew)] = False
        c = self.CELL
        hc, wc = h // c, w // c
        if hc == 0 or wc == 0:
            return None
        d = (diff * valid)[: hc * c, : wc * c].reshape(hc, c, wc, c).sum(axis=(1, 3))
        n = valid[: hc * c, : wc * c].reshape(hc, c, wc, c).sum(axis=(1, 3))
        usable = n > c * c * 0.5
        if not usable.any():
            return None
        mean = np.where(usable, d / np.maximum(n, 1), 0)
        active = int((mean > self.ACTIVE).sum())
        moving = 1 <= active <= max(2, int(usable.sum() * self.MAX_SHARE))
        self.samples.append((now, moving))
        return moving

    def talking_between(self, t0: float, t1: float) -> bool | None:
        """¿Se movía alguna boca mientras se escribía la frase? None si no hay datos suficientes."""
        got = [m for t, m in self.samples if t0 - 0.05 <= t <= t1 + 0.05]
        if len(got) < 3:
            return None
        return sum(got) / len(got) >= 0.3


class DialogueRoots:
    """Sigue una misma frase mientras se escribe ("Well" -> "Well, we" -> …): cuándo empezó y cuándo dejó
    de crecer (las bocas solo se mueven mientras se escribe)."""

    def __init__(self):
        self.started: dict[str, float] = {}
        self.last_key: dict[str, str] = {}
        self.last_change: dict[str, float] = {}

    def root(self, key: str, now: float) -> str:
        for r in self.started:
            stem = r[:-2] if len(r) > 6 else r
            if key.startswith(stem):
                if self.last_key.get(r) != key:
                    self.last_key[r], self.last_change[r] = key, now
                return r
        self.started[key] = self.last_change[key] = now
        self.last_key[key] = key
        if len(self.started) > 50:
            for old in list(self.started)[:-30]:
                for d in (self.started, self.last_key, self.last_change):
                    d.pop(old, None)
        return key
