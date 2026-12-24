"""Capas de accesibilidad, ordenadas de menos a más intrusiva.

Cada capa nueva se añade aquí con su nivel; la interfaz las pinta en orden.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LayerInfo:
    id: str
    level: int
    name: str
    description: str
    intrusiveness: str
    available: bool


LAYERS: list[LayerInfo] = [
    LayerInfo("translation", 1, "Traducción en pantalla",
              "Lee el texto del juego y muestra la traducción en un panel que no recibe clics.",
              "Mínima · solo mira la pantalla", True),
    LayerInfo("patterns", 2, "Avisos de ataques",
              "Patrones de enemigos guardados en local y avisos de la zona que hay que esquivar.",
              "Baja · solo avisa, juegas tú", False),
    LayerInfo("one_hand", 3, "Juego a una mano",
              "Lleva los controles a las teclas que mejor te vengan: con pocas teclas, sin mantener ni combinar.",
              "Media · cambia las entradas si eliges reasignar; en modo guía no toca nada", True),
    LayerInfo("gaze", 4, "Control con la mirada",
              "Botones grandes en pantalla que se eligen mirándolos. Con la cámara o con el puntero.",
              "Alta · controla el juego", False),
]
