"""Avisos que no son del juego: notificaciones de Steam, Discord, Xbox, NVIDIA, EA, Ubisoft…

Steam (y otros) dibujan sus avisos DENTRO de la imagen del juego ("Fulano está jugando…", "¡Logro
desbloqueado!", "Pulsa Mayús+Tab…"), así que la captura los ve como si fueran texto del juego: se traducían, la
pantalla "cambiaba" mientras el aviso entraba y salía (se volvía a leer todo, las frases tardaban más en darse por
estables) y estropeaban las cinemáticas grabadas.

Cuando se reconoce uno, su recuadro (con el avatar y el nombre del amigo) se tapa durante unos segundos: no se lee,
no se traduce y no cuenta como cambio de pantalla.
"""
from __future__ import annotations

import re

HOLD = 7.0   # s que se ignora la zona de un aviso tras verlo por última vez

_PATTERNS = [
    # Steam (inglés / español)
    r"\bis now (?:playing|online|in[- ]game)\b", r"\bhas come online\b",
    r"\bachievement unlocked\b", r"\bsent you a (?:message|gift)\b", r"\bshift\s*\+\s*tab\b",
    r"\bsteam (?:overlay|input|deck)?\b.*\b(?:shift|tab|press)\b", r"\bpress\b.*\bshift\s*\+\s*tab\b",
    r"\best[áa] jugando\b", r"\bse ha conectado\b", r"\best[áa] (?:conectad[oa]|en l[íi]nea)\b",
    r"\blogro desbloqueado\b", r"\bte ha enviado un (?:mensaje|regalo)\b", r"\bmay[úu]s\s*\+\s*tab\b",
    r"\bahora juega a\b", r"^\W*jugando\s*(?:a\s*)?:", r"^\W*(?:now )?playing\s*:",
    # Xbox Game Bar / Windows
    r"\bwin\s*\+\s*(?:g|alt\s*\+\s*r)\b", r"\bgame bar\b", r"\bxbox game bar\b",
    # NVIDIA / AMD
    r"\balt\s*\+\s*z\b", r"\bgeforce experience\b", r"\bnvidia (?:app|overlay|share)\b", r"\balt\s*\+\s*r\b.*\bamd\b",
    r"\bradeon (?:software|overlay)\b",
    # Discord / Epic / EA / Ubisoft
    r"\bdiscord\b.*\b(?:overlay|shift|ctrl|press|pulsa)\b", r"\bshift\s*\+\s*`", r"\bshift\s*\+\s*f[123]\b", r"\bubisoft connect\b", r"\bea app\b",
    r"\bepic games\b.*\b(?:shift|overlay)\b",
]
_RE = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)


def is_overlay_text(text: str) -> bool:
    """¿Es el texto de un aviso de Steam, Discord, Xbox…? (no es del juego)"""
    return bool(_RE.search(text or ""))


def in_corner(rect: tuple, frame_rect: tuple) -> bool:
    """Los avisos salen en una esquina de la pantalla (Steam: abajo a la derecha por defecto)."""
    x, y, w, h = rect
    fx, fy, fw, fh = frame_rect
    if fw <= 0 or fh <= 0:
        return False
    cx, cy = (x + w / 2 - fx) / fw, (y + h / 2 - fy) / fh
    return (cx < 0.35 or cx > 0.65) and (cy < 0.3 or cy > 0.7)


def is_notification(text: str, rect: tuple, frame_rect: tuple) -> bool:
    """Aviso de Steam & co.: frase típica de esos avisos, corta y en una esquina de la pantalla."""
    return len(text.split()) <= 12 and in_corner(rect, frame_rect) and is_overlay_text(text)


def toast_box(rect: tuple, frame_rect: tuple) -> tuple:
    """El recuadro entero del aviso a partir de una de sus líneas: el avatar a la izquierda, el nombre del amigo
    encima o debajo y el nombre del juego."""
    x, y, w, h = rect
    fx, fy, fw, fh = frame_rect
    x0 = max(fx, int(x - 4.0 * h))
    y0 = max(fy, int(y - 2.5 * h))
    x1 = min(fx + fw, int(x + w + 2.0 * h))
    y1 = min(fy + fh, int(y + h + 2.5 * h))
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


class ToastRegions:
    """Zonas de la pantalla ocupadas por avisos que no son del juego, con hasta cuándo se ignoran."""

    def __init__(self):
        self.zones: list[list] = []   # [x, y, w, h, hasta]

    def add(self, box: tuple, until: float) -> None:
        for z in self.zones:
            if _overlap(z[:4], box) > 0.5:   # el mismo aviso: se amplía y se alarga
                x0, y0 = min(z[0], box[0]), min(z[1], box[1])
                x1, y1 = max(z[0] + z[2], box[0] + box[2]), max(z[1] + z[3], box[1] + box[3])
                z[:] = [x0, y0, x1 - x0, y1 - y0, max(z[4], until)]
                return
        self.zones.append([*box, until])

    def active(self, now: float) -> list[tuple]:
        self.zones = [z for z in self.zones if z[4] > now]
        return [tuple(z[:4]) for z in self.zones]

    def covers(self, rect: tuple, now: float) -> bool:
        return any(_overlap(z, rect) > 0.5 for z in self.active(now))


def _overlap(a, b) -> float:
    ax, ay, aw, ah = a[:4]
    bx, by, bw, bh = b[:4]
    iw = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    ih = max(0, min(ay + ah, by + bh) - max(ay, by))
    small = min(aw * ah, bw * bh)
    return iw * ih / small if small > 0 else 0.0
