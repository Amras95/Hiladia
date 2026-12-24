"""De los números de la cara al punto de la pantalla: calibración, aciertos y suavizado."""
from __future__ import annotations

import json
import logging
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .face import FEATURES

log = logging.getLogger(__name__)
# Cuánto tiene que variar cada número para tomarlo en serio. Al calibrar la cabeza casi no se mueve: sin este mínimo, su
# temblor pesaría tanto como los ojos. Orden: ojo izq. (x, y, abertura), ojo der., nariz (x, y), sitio (x, y), distancia
_FLOOR = np.array([.03, .02, .04, .03, .02, .04, .05, .03, .08, .08, .05])
_PENALTY = 0.02
SMOOTH = 0.35         # segundos de lecturas con los que se calcula cada punto
SMOOTH_READS = 7      # las que caben, aunque la cámara vaya a 20 por segundo
FAR = 0.45            # más allá del borde de la pantalla: se está mirando a otro sitio


@dataclass
class Calibration:
    mean: np.ndarray
    scale: np.ndarray
    weights: np.ndarray           # (FEATURES + 1, 2)
    openness: float               # ojos abiertos normales de esta persona
    screen: tuple[int, int, int, int]
    hits: int = 0                 # puntos acertados con lecturas que no se usaron para calibrar
    total: int = 0

    def point(self, features: np.ndarray) -> tuple[float, float] | None:
        """Punto de la pantalla (0 a 1), o None si se mira fuera."""
        x, y = np.append((features - self.mean) / self.scale, 1.0) @ self.weights
        return (float(x), float(y)) if -FAR < x < 1 + FAR and -FAR < y < 1 + FAR else None

    def blinking(self, openness: float) -> bool:
        return openness < self.openness * 0.55

    @property
    def quality(self) -> str:
        r = self.hits / self.total if self.total else 0
        return "good" if r >= 0.85 else "fair" if r >= 0.6 else "poor"

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mean": self.mean.tolist(), "scale": self.scale.tolist(), "weights": self.weights.tolist(),
                                    "openness": self.openness, "screen": list(self.screen), "hits": self.hits,
                                    "total": self.total}), encoding="utf-8")


def load(path: Path) -> Calibration | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        c = Calibration(np.array(d["mean"], float), np.array(d["scale"], float), np.array(d["weights"], float),
                        float(d["openness"]), tuple(map(int, d["screen"])), int(d["hits"]), int(d["total"]))
        ok = c.mean.shape == c.scale.shape == (FEATURES,) and c.weights.shape == (FEATURES + 1, 2) and len(c.screen) == 4
        return c if ok and np.isfinite(c.weights).all() and (c.scale > 0).all() else None
    except FileNotFoundError:
        return None
    except Exception:
        log.warning("Calibración dañada: hay que repetirla")
        return None


def _solve(xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mean, scale = xs.mean(0), np.maximum(xs.std(0), _FLOOR)
    a = np.column_stack([(xs - mean) / scale, np.ones(len(xs))])
    ridge = np.eye(a.shape[1]) * _PENALTY * len(xs)
    ridge[-1, -1] = 0
    return mean, scale, np.linalg.solve(a.T @ a + ridge, a.T @ ys)


def fit(samples: list[tuple[tuple[float, float], list[tuple[np.ndarray, float]]]], screen) -> Calibration:
    """`samples`: cada punto mirado (0 a 1) con sus lecturas (números, abertura de los ojos)."""
    spots = np.array([s for s, _ in samples])
    groups = [np.array([f for f, _ in reads]) for _, reads in samples]

    def train(parts):
        return _solve(np.concatenate(parts), np.concatenate([np.repeat(spots[i:i + 1], len(p), 0) for i, p in enumerate(parts)]))
    # Examen: se calibra con la primera mitad de cada mirada y se prueba con la segunda, suavizada como en el uso
    half = [max(1, len(g) // 2) for g in groups]
    mean, scale, w = train([g[:n] for g, n in zip(groups, half)])
    hits = 0
    for i, (g, n) in enumerate(zip(groups, half)):
        rest = g[n:] if len(g) > n else g
        guess = np.column_stack([(rest - mean) / scale, np.ones(len(rest))]) @ w
        n = min(SMOOTH_READS, len(guess))
        guess = np.median(np.lib.stride_tricks.sliding_window_view(guess, n, axis=0), axis=2)
        near = np.linalg.norm(guess[:, None] - spots[None], axis=2).argmin(1)
        hits += bool(np.mean(near == i) >= 0.7)
    mean, scale, w = train(groups)
    opened = float(np.median([o for _, reads in samples for _, o in reads]))
    return Calibration(mean, scale, w, opened, tuple(screen), hits, len(samples))


class Smoother:
    """Mediana de las últimas lecturas: quita el temblor y los saltos sueltos sin arrastrar la mirada."""

    def __init__(self, window: float = SMOOTH):
        self.window = window
        self._last: deque = deque()

    def add(self, point: tuple[float, float], now: float) -> tuple[float, float]:
        self._last.append((now, point))
        while now - self._last[0][0] > self.window:
            self._last.popleft()
        x, y = np.median([p for _, p in self._last], axis=0)
        return float(x), float(y)

    def clear(self) -> None:
        self._last.clear()
