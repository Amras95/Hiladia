"""¿Qué tecla es? La letra dentro del icono de una tecla ("[Q]", "[T]"…).

El OCR no lee una letra suelta y pequeña dentro de un cuadradito, pero la frase traducida (y la voz) necesitan
saber qué tecla es: «Pulsa Q» y no «Pulsa». Se compara la forma de la letra con las de A-Z y 0-9 escritas con
una fuente sin remates (las teclas de los juegos casi siempre usan una así).
"""
from __future__ import annotations

import functools

import numpy as np

CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_FONTS = ("DejaVuSans-Bold.ttf", "arialbd.ttf", "segoeuib.ttf", "DejaVuSans.ttf", "arial.ttf", "segoeui.ttf")
_SIZE = (16, 20)          # (ancho, alto) normalizado de cada letra
MIN_SCORE = 0.7


def _norm(mask: np.ndarray):
    import cv2

    ys, xs = np.where(mask)
    if xs.size == 0:
        return None
    m = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    return cv2.resize(m, _SIZE, interpolation=cv2.INTER_AREA), (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)


@functools.lru_cache(maxsize=1)
def _templates() -> list:
    from PIL import Image, ImageDraw, ImageFont

    fonts = []
    for name in _FONTS:
        try:
            fonts.append(ImageFont.truetype(name, 48))
        except OSError:
            continue
        if len(fonts) == 2:
            break
    out = []
    for f in fonts:
        for ch in CHARS:
            img = Image.new("L", (80, 80), 0)
            ImageDraw.Draw(img).text((10, 5), ch, font=f, fill=255)
            got = _norm(np.array(img) > 128)
            if got is not None:
                out.append((ch, got[0], got[1]))
    return out


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))


def key_letter(icon_bgr: np.ndarray) -> str | None:
    """Letra o número del icono de una tecla (imagen BGR del icono), o None si no se distingue."""
    import cv2

    if icon_bgr is None or icon_bgr.size == 0 or min(icon_bgr.shape[:2]) < 8:
        return None
    g = cv2.cvtColor(np.ascontiguousarray(icon_bgr[..., :3]), cv2.COLOR_BGR2GRAY).astype(np.float32)
    light = g > 150
    if light.mean() >= 0.4:      # tecla clara con la letra oscura (lo normal)
        base = float(np.median(g[light]))
        ink = g < base - 90
    else:                        # tecla oscura con la letra clara
        dark = g[g < 110]
        base = float(np.median(dark)) if dark.size else float(np.median(g))
        ink = g > base + 90
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8))
    keep = np.zeros_like(ink)
    H, W = ink.shape
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if x > 0 and y > 0 and x + w < W and y + h < H and area >= 4:   # lo que toca el borde es el icono
            keep |= lab == i
    got = _norm(keep)
    tpls = _templates()
    if got is None or not tpls:
        return None
    shape, ratio = got
    score, ch = max((_corr(shape, t) - 0.3 * abs(float(np.log(ratio / r))), c) for c, t, r in tpls)
    return ch if score >= MIN_SCORE else None
