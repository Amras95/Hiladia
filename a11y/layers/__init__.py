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
              "Reasigna y simplifica controles para poder jugar con una sola mano.",
              "Media · cambia las entradas", False),
    LayerInfo("gaze", 4, "Control con la mirada",
              "Webcam para mover al personaje hacia donde miras y controles en pantalla.",
              "Alta · controla el juego", False),
]
