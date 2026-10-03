"""Fondo "limpio" detrás de un texto del juego: se borran las letras y se reconstruye lo que había debajo.

En vez de tapar el texto original con un recuadro de color liso, la traducción se pinta sobre una copia del
propio fondo del juego (degradados, texturas, bordes del cuadro de diálogo…) en la que las letras originales
se han rellenado con lo que las rodea (inpainting). Fuera de las letras, la copia es idéntica al juego, así que
no se nota dónde empieza ni dónde acaba.
"""
from __future__ import annotations

import numpy as np

Rect = tuple[int, int, int, int]


def text_mask(crop_bgr: np.ndarray, fg_rgb, bg_rgb, line_h: float,
              inner: tuple[int, int, int, int] | None = None) -> np.ndarray | None:
    """Píxeles de las letras (y su borde suavizado), ensanchados un poco.

    Se compara cada píxel con el fondo QUE TIENE ALREDEDOR (mediana local, más ancha que un trazo de letra),
    no con un único color: así los degradados, brillos y texturas de botones y menús no se confunden con letras.
    `inner`: rectángulo del texto dentro del recorte; fuera de él no se borra nada (bordes del botón, flechas…).
    """
    import cv2

    k = int(max(7, round(line_h * 0.9))) | 1                      # más ancho que el trazo, impar
    k = min(k, 2 * (min(crop_bgr.shape[:2]) // 2) - 1) if min(crop_bgr.shape[:2]) > 7 else 3
    local = cv2.medianBlur(np.ascontiguousarray(crop_bgr[..., :3]), max(3, k)).astype(np.float32)
    px = crop_bgr[..., :3].astype(np.float32)
    keep = np.ones(px.shape[:2], bool)
    if inner is not None:
        x, y, w, h = inner
        pad = max(2, int(line_h * 0.15))
        keep[:] = False
        keep[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad] = True
    # Las letras son lo que más se aparta de su alrededor (los degradados y brillos del botón, poco), y todas
    # hacia el mismo lado (más claras o más oscuras que el fondo). El lado se deduce de los propios píxeles:
    # los colores de letra y fondo detectados pueden fallar con texto atenuado o un botón resaltado.
    dev = np.linalg.norm(px - local, axis=2)
    strong = float(np.percentile(dev[keep], 98)) if keep.any() else 0.0
    if strong < 12:
        return None
    lum = (px - local) @ np.array([0.114, 0.587, 0.299], np.float32)   # BGR -> luminancia
    thr = max(12.0, 0.35 * strong)
    big = (dev > thr) & keep
    side = 1.0 if float(lum[big].sum()) >= 0 else -1.0
    mask = big & (lum * side > 0)
    # Contorno y sombra de las letras (más oscuros si la letra es clara, o al revés): pegados a la letra,
    # también se borran; si no, quedan "fantasmas" (rayas, manchas) donde estaba el texto original
    if mask.any():
        reach = max(2, int(round(line_h * 0.12)))
        near = cv2.dilate(mask.astype(np.uint8), cv2.getStructuringElement(
            cv2.MORPH_ELLIPSE, (2 * reach + 1, 2 * reach + 1))).astype(bool)
        mask |= near & (dev > 0.5 * thr)
    mask = ((mask & keep).astype(np.uint8)) * 255
    if not mask.any():
        return None
    grow = max(2, int(round(line_h * 0.09)))  # borde suavizado de la letra
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))
    return cv2.dilate(mask, kernel)


def clean_plate(img_bgr: np.ndarray, rect: Rect, fg_rgb, bg_rgb, line_h: float, with_alpha: bool = False,
                erase: list[Rect] | None = None, extra: tuple | None = None):
    """Copia del fondo de `rect` (coordenadas de la imagen) sin las letras, con un margen alrededor.

    Devuelve (imagen BGR, rectángulo que cubre) o None si no se puede (poco contraste, zona vacía…).
    Con `with_alpha`, también la máscara de lo rellenado (0 = fondo copiado tal cual, 255 = donde había letras).
    `erase`: zonas (en coordenadas de la imagen) que se borran enteras, p. ej. el icono de la tecla.
    `extra`: (máscara, x, y) de letras que hay que borrar aunque aún no estén (frase de una cinemática ya vista
    que se está escribiendo: se borra ya donde van a salir sus letras, para que no se vean ni un momento).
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
    mask = text_mask(crop, fg_rgb, bg_rgb, line_h, (x - x0, y - y0, w, h))
    if erase:
        mask = np.zeros(crop.shape[:2], np.uint8) if mask is None else mask
        pad = max(2, int(line_h * 0.08))
        for ex, ey, ew, eh in erase:
            mask[max(0, ey - y0 - pad):max(0, ey - y0 + eh + pad), max(0, ex - x0 - pad):max(0, ex - x0 + ew + pad)] = 255
    if extra is not None:
        em, ex, ey = extra
        mask = np.zeros(crop.shape[:2], np.uint8) if mask is None else mask
        ox, oy = int(ex) - x0, int(ey) - y0
        eh, ew = em.shape[:2]
        a0, b0 = max(0, oy), max(0, ox)
        a1, b1 = min(mask.shape[0], oy + eh), min(mask.shape[1], ox + ew)
        if a1 > a0 and b1 > b0:
            mask[a0:a1, b0:b1] = np.maximum(mask[a0:a1, b0:b1], em[a0 - oy:a1 - oy, b0 - ox:b1 - ox])
    if mask is None or not mask.any():
        return None
    if mask.mean() > 255 * 0.75:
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
    if with_alpha:
        return plate, (x0, y0, x1 - x0, y1 - y0), (alpha[..., 0] * 255).astype(np.uint8)
    return plate, (x0, y0, x1 - x0, y1 - y0)


def animate_plate(plate: np.ndarray, alpha: np.ndarray, current: np.ndarray) -> np.ndarray | None:
    """El fondo del juego se está animando (un botón que se ilumina y se apaga…): fondo "limpio" al momento.

    Fuera de las letras se usa la imagen ACTUAL del juego (idéntica, con su animación). Donde estaban las letras,
    el relleno guardado se recolorea con el mismo cambio de color que ha tenido lo de alrededor.
    Devuelve None si el fondo sigue como cuando se copió (no hace falta nada).
    """
    if current.shape[:2] != plate.shape[:2] or alpha.shape[:2] != plate.shape[:2]:
        return None
    ring = alpha < 13
    if int(ring.sum()) < 20:
        return None
    cur = current[..., :3]
    p = plate[ring].astype(np.float32)
    c = cur[ring].astype(np.float32)
    if float(np.abs(c - p).mean()) < 2.5:
        return None
    mp, mc = p.mean(axis=0), c.mean(axis=0)
    gain = np.clip((c.std(axis=0) + 1.0) / (p.std(axis=0) + 1.0), 0.6, 1.6)
    fill = np.clip(plate.astype(np.float32) * gain + (mc - gain * mp), 0, 255)
    a = (alpha.astype(np.float32) / 255.0)[..., None]
    return (cur.astype(np.float32) * (1 - a) + fill * a).astype(np.uint8)


def busy(plate: np.ndarray) -> float:
    """Cuánto "dibujo" tiene el fondo (0 = liso). Con mucho, la letra necesita un contorno para leerse."""
    import cv2

    gray = cv2.cvtColor(plate, cv2.COLOR_BGR2GRAY).astype(np.float32)
    return float(cv2.Laplacian(gray, cv2.CV_32F).std())
