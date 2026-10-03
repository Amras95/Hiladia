"""Fondo "limpio" detrás de un texto del juego: se borran las letras y se reconstruye lo que había debajo.

En vez de tapar el texto original con un recuadro de color liso, la traducción se pinta sobre una copia del
propio fondo del juego (degradados, texturas, bordes del cuadro de diálogo…) en la que las letras originales
se han rellenado con lo que las rodea (inpainting). Fuera de las letras, la copia es idéntica al juego, así que
no se nota dónde empieza ni dónde acaba.
"""
from __future__ import annotations

import numpy as np

Rect = tuple[int, int, int, int]


def text_mask(crop_bgr: np.ndarray, fg_rgb, bg_rgb, line_h: float) -> np.ndarray | None:
    """Píxeles de las letras (y su borde suavizado/sombra cercana), ensanchados un poco."""
    import cv2

    fg = np.array(fg_rgb[::-1], np.float32)
    bg = np.array(bg_rgb[::-1], np.float32)
    span = float(np.linalg.norm(fg - bg))
    if span < 40:
        return None
    px = crop_bgr.astype(np.float32)
    # posición de cada píxel entre el color del fondo (0) y el de las letras (1)
    t = ((px - bg) @ (fg - bg)) / (span * span)
    off_axis = np.linalg.norm(px - bg - t[..., None] * (fg - bg), axis=2) / span
    mask = ((t > 0.3) & (off_axis < 0.6)).astype(np.uint8) * 255
    if not mask.any():
        return None
    grow = max(2, int(round(line_h * 0.07)))  # borde suavizado y sombra pegada a la letra
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))
    return cv2.dilate(mask, kernel)


def clean_plate(img_bgr: np.ndarray, rect: Rect, fg_rgb, bg_rgb, line_h: float) -> tuple[np.ndarray, Rect] | None:
    """Copia del fondo de `rect` (coordenadas de la imagen) sin las letras, con un margen alrededor.

    Devuelve (imagen BGR, rectángulo que cubre) o None si no se puede (poco contraste, zona vacía…).
    """
    import cv2

    H, W = img_bgr.shape[:2]
    x, y, w, h = (int(v) for v in rect)
    mx, my = max(4, int(line_h * 0.3)), max(3, int(line_h * 0.2))
    x0, y0 = max(0, x - mx), max(0, y - my)
    x1, y1 = min(W, x + w + mx), min(H, y + h + my)
    if x1 - x0 < 8 or y1 - y0 < 6:
        return None
    crop = np.ascontiguousarray(img_bgr[y0:y1, x0:x1, :3])
    mask = text_mask(crop, fg_rgb, bg_rgb, line_h)
    if mask is None:
        return None
    if mask.mean() > 255 * 0.6:
        return None  # casi todo "parece letra": el fondo no se puede reconstruir bien
    # A media resolución es igual de bueno (el fondo es suave) y mucho más rápido
    scale = 0.5 if line_h >= 24 else 1.0
    if scale != 1.0:
        small = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        small_mask = cv2.resize(mask, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
        filled = cv2.inpaint(small, small_mask, 3, cv2.INPAINT_TELEA)
        filled = cv2.resize(filled, (crop.shape[1], crop.shape[0]), interpolation=cv2.INTER_LINEAR)
    else:
        filled = cv2.inpaint(crop, mask, 3, cv2.INPAINT_TELEA)
    # Solo se cambian las letras: el resto queda exactamente como en el juego (bordes invisibles).
    # La transición entre lo rellenado y lo original se suaviza un poco.
    alpha = cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (0, 0), max(1.0, line_h * 0.04))
    alpha = np.clip(np.maximum(alpha, mask / 255.0), 0, 1)[..., None]
    plate = (filled.astype(np.float32) * alpha + crop.astype(np.float32) * (1 - alpha)).astype(np.uint8)
    return plate, (x0, y0, x1 - x0, y1 - y0)


def busy(plate: np.ndarray) -> float:
    """Cuánto "dibujo" tiene el fondo (0 = liso). Con mucho, la letra necesita un contorno para leerse."""
    import cv2

    gray = cv2.cvtColor(plate, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return float(cv2.Laplacian(gray, cv2.CV_32F).std())
