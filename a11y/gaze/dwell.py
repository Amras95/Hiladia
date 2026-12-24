"""Elegir un botón manteniendo la mirada encima.

Se le da en cada momento el botón que se mira («» si ninguno o si no se ve la cara) y la hora en segundos.
Mirar una vez elige una vez: para repetir hay que apartar la mirada y volver.
"""
from __future__ import annotations

GRACE = 0.2           # la mirada tiembla y parpadea: salirse menos que esto no cuenta


class Dwell:
    def __init__(self, seconds: float = 0.9):
        self.seconds = seconds
        self.reset()

    def reset(self) -> None:
        self.target = ""                 # botón que se está mirando
        self.fired = False               # ya se ha elegido y no se ha apartado la mirada
        self._time = 0.0                 # tiempo mirándolo, sin contar las salidas
        self._last: float | None = None
        self._seen = 0.0                 # última vez que se miraba de verdad

    @property
    def progress(self) -> float:
        return 1.0 if self.fired else min(1.0, self._time / self.seconds) if self.target else 0.0

    def update(self, looked: str, now: float, factor: float = 1.0) -> tuple[str, str]:
        """(botón recién elegido, botón que se acaba de dejar tras elegirlo). `factor` alarga la espera de este botón."""
        dt = 0.0 if self._last is None else max(0.0, min(0.1, now - self._last))   # un parón no elige nada
        self._last = now
        left = ""
        if looked != self.target:
            if self.target and now - self._seen < GRACE:
                return "", ""
            left = self.target if self.fired else ""
            self.target, self.fired, self._time, self._seen = looked, False, 0.0, now
            return "", left
        if not looked:
            return "", ""
        self._seen = now
        if self.fired:
            return "", ""
        self._time += dt / factor
        if self._time < self.seconds:
            return "", ""
        self.fired = True
        return looked, ""
