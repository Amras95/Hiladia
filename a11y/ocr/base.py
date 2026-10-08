from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np

CJK_LANGS = {"ja", "zh-CN", "zh-TW", "ko"}


@dataclass
class OcrLine:
    text: str
    x: float
    y: float
    w: float
    h: float
    confidence: float = 1.0
    bg: tuple[int, int, int] | None = None  # color de fondo alrededor (para separar bloques distintos)
    fg: tuple[int, int, int] | None = None  # color de las letras (el nombre del personaje suele ir en otro)
    # Iconos de tecla en mitad de la frase ("Pulsa [Q] para…"): (x, y, w, h) en la imagen, en orden;
    # en el texto van como «[Q]» (o «[*]» si no se leyó la letra)
    icons: list = field(default_factory=list)
    # Palabras de otro color dentro de la frase (pistas, términos clave): en el texto van entre {llaves};
    # aquí, el color (RGB) de cada tramo, en orden
    highlights: list = field(default_factory=list)
    # Inclinación (grados) y perspectiva (0 = rectángulo perfecto) de la caja: el texto de la interfaz está siempre
    # recto; el de los carteles del escenario suele estar torcido o en perspectiva
    skew: float = 0.0
    persp: float = 0.0


class OcrEngine(ABC):
    name: str = "base"
    label: str = "OCR"
    # ¿Lee bien un trozo de la pantalla? (lectura por zonas: solo lo que ha cambiado). Los motores de verdad sí.
    reads_regions: bool = False

    @classmethod
    def available(cls) -> bool:
        return True

    def supports(self, lang: str) -> bool:
        return True

    def warmup(self) -> None:
        """Carga modelos por adelantado (evita que el primer fotograma tarde mucho)."""

    @abstractmethod
    def recognize(self, image_bgr: np.ndarray) -> list[OcrLine]:
        ...
