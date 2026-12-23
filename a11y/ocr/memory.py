"""Memoria de lo ya leído: el mismo texto, en otra imagen, no se vuelve a reconocer.

Con el mundo del juego en movimiento cambia toda la pantalla, pero casi todo el texto (misiones, menús, chat) es el
mismo. Encontrar dónde hay texto es rápido; reconocer qué pone es lo que cuesta (~80 % del tiempo). El juego dibuja la
misma letra con los mismos píxeles, así que se comparan a tamaño real y sin reescalar: el mismo texto da 0 aunque
detrás se mueva el fondo, y un solo carácter distinto ("3/12" → "4/12") ya se nota. Ante la duda, se lee de nuevo.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

Box = tuple[int, int, int, int]   # x, y, ancho, alto

PAD_X, PAD_Y = 8, 2    # margen alrededor del texto que también se compara (un carácter añadido al final se nota)
SHIFT = 5              # cuánto puede bailar la caja del detector
MAX_DIFF = 1.0         # diferencia máxima en una franja del ancho de una letra (el mismo texto da ~0; otro, casi 2 o más)
MIN_CONTRAST = 40.0    # letra y fondo demasiado parecidos: no se puede comparar con seguridad


def _patch(gray: np.ndarray, x: int, y: int, w: int, h: int, px: int, py: int) -> np.ndarray:
    """Recorte con margen; lo que se sale de la imagen se rellena con el borde."""
    H, W = gray.shape[:2]
    x0, y0, x1, y1 = x - px, y - py, x + w + px, y + h + py
    cut = gray[max(0, y0):min(H, y1), max(0, x0):min(W, x1)]
    if cut.size == 0:
        return np.zeros((0, 0), np.float32)
    sides = max(0, -y0), max(0, y1 - H), max(0, -x0), max(0, x1 - W)
    if any(sides):
        cut = cv2.copyMakeBorder(cut, *sides, cv2.BORDER_REPLICATE)
    return cut.astype(np.float32)


@dataclass(eq=False)   # (se distinguen por identidad: comparar las imágenes no tiene sentido)
class Look:
    """Aspecto de un texto: cuánta "tinta" tiene cada píxel, y con qué tonos se calculó."""

    ink: np.ndarray
    ink_tone: float
    back_tone: float
    w: int
    h: int

    @classmethod
    def of(cls, gray: np.ndarray, box: Box) -> "Look | None":
        x, y, w, h = box
        core = _patch(gray, x, y, w, h, 0, 0)
        if core.shape[0] < 6 or core.shape[1] < 6:
            return None
        back = float(np.median(core))
        hi, lo = float(np.percentile(core, 97)) - back, back - float(np.percentile(core, 3))
        tone = back + hi if hi >= lo else back - lo
        if abs(tone - back) < MIN_CONTRAST:
            return None
        return cls(_ink(_patch(gray, x, y, w, h, PAD_X, PAD_Y), tone, back), tone, back, w, h)

    def find(self, gray: np.ndarray, box: Box, shift: int = SHIFT) -> tuple[int, int] | None:
        """¿Está este mismo texto en `box` (o a unos píxeles)? Devuelve la esquina exacta, o None."""
        x, y, w, h = box
        area = _patch(gray, x, y, w, h, PAD_X + shift, PAD_Y + shift)
        th, tw = self.ink.shape
        if area.shape[0] < th or area.shape[1] < tw:
            return None
        area = _ink(area, self.ink_tone, self.back_tone)
        _, _, (dx, dy), _ = cv2.minMaxLoc(cv2.matchTemplate(area, self.ink, cv2.TM_SQDIFF))
        diff = np.abs(area[dy:dy + th, dx:dx + tw] - self.ink)
        columns = np.where(diff > 0.35, diff, 0.0).sum(axis=0)
        if np.convolve(columns, np.ones(max(4, self.h // 3)), "same").max() > MAX_DIFF:
            return None
        return x - shift + dx, y - shift + dy


def _ink(gray: np.ndarray, tone: float, back: float) -> np.ndarray:
    return np.clip(((gray - back) / (tone - back) - 0.2) / 0.4, 0.0, 1.0).astype(np.float32)


def same_text(before: np.ndarray, box: Box, now: np.ndarray, new_box: Box) -> bool | None:
    """¿Lo que ponía en `box` en la imagen de antes es lo que pone ahora en `new_box`? None = no se puede saber."""
    look = Look.of(before, box)
    return None if look is None else look.find(now, new_box, shift=1) is not None


@dataclass(eq=False)   # (se distinguen por identidad: comparar las imágenes no tiene sentido)
class Reading:
    text: str
    score: float
    box: Box
    look: Look
    read_at: float
    seen_at: float
    sure: bool = True   # False: puntuación baja; hasta que no se lea igual otra vez, no vale


class ReadMemory:
    MIN_SCORE = 0.85     # con menos, la lectura es dudosa: vale cuando sale igual dos veces
    MAX_AGE = 20.0       # s: pasado este tiempo se vuelve a leer, por si se leyó mal
    RECHECKS = 3         # ... pero pocas en cada imagen, para que no caduquen todas a la vez
    FORGET = 60.0        # s sin verse
    MAX_ITEMS = 400
    CANDIDATES = 12

    def __init__(self) -> None:
        self._items: list[Reading] = []
        self._rechecks = 0

    def new_image(self, now: float) -> None:
        self._rechecks = 0
        self._items = [r for r in self._items if now - r.seen_at < self.FORGET][-self.MAX_ITEMS:]

    def find(self, gray: np.ndarray, box: Box, now: float) -> Reading | None:
        for r in self._near(box, sure=True):
            at = r.look.find(gray, box)
            if at is None:
                continue
            age = now - r.read_at
            if age > self.MAX_AGE * 2 or (age > self.MAX_AGE and self._rechecks < self.RECHECKS):
                self._rechecks += 1
                self._items.remove(r)
                return None
            r.box, r.seen_at = (at[0], at[1], r.look.w, r.look.h), now
            return r
        return None

    def add(self, gray: np.ndarray, box: Box, text: str, score: float, now: float) -> None:
        sure = score >= self.MIN_SCORE
        if not sure:
            for r in self._near(box, sure=False):
                if r.look.find(gray, box) is not None:
                    self._items.remove(r)
                    sure = r.text == text   # leído igual otra vez; si no, se queda con lo último y sigue en duda
                    break
        look = Look.of(gray, box)
        if look is not None:
            self._items.append(Reading(text, score, box, look, now, now, sure))

    def _near(self, box: Box, sure: bool) -> list[Reading]:
        """Lecturas de un tamaño parecido, primero las que estaban más cerca."""
        x, y, w, h = box
        near = [r for r in self._items if r.sure == sure
                and abs(r.look.w - w) <= 2 * SHIFT and abs(r.look.h - h) <= 2 * SHIFT]
        near.sort(key=lambda r: abs(r.box[0] - x) + abs(r.box[1] - y))
        return near[:self.CANDIDATES]
