"""Encuentra la cara y los iris en una imagen y saca los números de los que depende hacia dónde se mira.

Usa tres modelos de MediaPipe (Google, licencia Apache 2.0, ver models/LEEME.md) con OpenCV. Todo en este PC.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

MODELS = Path(__file__).with_name("models")
MIN_SCORE = 0.5
FEATURES = 11
# puntos de la malla de la cara (468): comisuras de cada ojo (de fuera adentro), párpados, frente, nariz, barbilla
_EYES = ((33, 133, 159, 145), (263, 362, 386, 374))
_NOSE, _TOP, _CHIN = 1, 10, 152


def _anchors() -> np.ndarray:
    out = []
    for cells, each in ((16, 2), (8, 6)):
        c = (np.arange(cells) + 0.5) / cells
        y, x = np.meshgrid(c, c, indexing="ij")
        out.append(np.repeat(np.stack([x.ravel(), y.ravel()], 1), each, axis=0))
    return np.concatenate(out).astype(np.float32)


@dataclass
class Face:
    points: np.ndarray            # 468 puntos (x, y) en píxeles de la imagen
    irises: np.ndarray            # centro de cada iris, en píxeles: ojo de la izquierda de la imagen y el de la derecha
    features: np.ndarray
    openness: float               # cuánto están abiertos los ojos respecto a su ancho


class FaceReader:
    """Busca la cara en toda la imagen solo cuando no la tiene; después la sigue."""

    def __init__(self, folder: Path = MODELS):
        def load(name):               # desde memoria: OpenCV no abre rutas con tildes o eñes
            return cv2.dnn.readNetFromTFLite(np.fromfile(folder / f"{name}.tflite", np.uint8))
        self._detector, self._mesh, self._iris = map(load, ("face_detection_short_range", "face_landmark", "iris_landmark"))
        self._grid = _anchors()
        self._roi: tuple | None = None        # centro, lado y ángulo del recuadro de la cara

    def read(self, bgr: np.ndarray) -> Face | None:
        roi = self._roi or self._find(bgr)
        self._roi = None
        if roi is None:
            return None
        crop, back = _crop(bgr, *roi, 192)
        mesh, score = _run(self._mesh, crop, ("conv2d_21", "conv2d_31"))
        if float(score.ravel()[0]) < MIN_SCORE:
            return None
        pts = _apply(back, mesh.reshape(468, 3)[:, :2])
        a, b = pts[33], pts[263]
        size = np.ptp(pts, axis=0).max()
        if size < 40:
            return None
        self._roi = ((pts.min(0) + pts.max(0)) / 2, size * 1.5, _angle(a, b))
        irises = np.stack([self._iris_center(bgr, pts, i) for i in (0, 1)])
        f, openness = features(pts, irises, bgr.shape)
        return Face(pts, irises, f, openness)

    def _find(self, bgr: np.ndarray) -> tuple | None:
        h, w = bgr.shape[:2]
        side = max(h, w)
        crop, back = _crop(bgr, np.array([w / 2, h / 2]), side, 0.0, 128)
        boxes, scores = _run(self._detector, crop * 2 - 1, ("regressors", "classificators"))
        s = scores.ravel()
        i = int(s.argmax())
        if 1 / (1 + np.exp(-np.clip(s[i], -50, 50))) < MIN_SCORE:
            return None
        r = boxes.reshape(896, 16)[i]
        spots = _apply(back, (r.reshape(8, 2)[[0, 2, 3]] / 128 + self._grid[i]) * 128)     # centro y los dos ojos
        return spots[0], max(r[2], r[3]) / 128 * side * 1.5, _angle(spots[1], spots[2])

    def _iris_center(self, bgr: np.ndarray, pts: np.ndarray, eye: int) -> np.ndarray:
        outer, inner = pts[_EYES[eye][0]], pts[_EYES[eye][1]]
        left, right = (outer, inner) if eye == 0 else (inner, outer)
        crop, back = _crop(bgr, (outer + inner) / 2, np.linalg.norm(outer - inner) * 2.3, _angle(left, right), 64)
        if eye == 1:                       # el modelo solo conoce uno de los ojos: el otro se le da en espejo
            crop = crop[:, ::-1]
        x, y = _run(self._iris, crop, ("output_iris",))[0].ravel()[:2]
        return _apply(back, np.array([[63 - x if eye == 1 else x, y]]))[0]


def features(pts: np.ndarray, irises: np.ndarray, shape) -> tuple[np.ndarray, float]:
    """Dónde está cada iris dentro de su ojo, y hacia dónde apunta y dónde está la cabeza."""
    h, w = shape[:2]
    across = pts[263] - pts[33]
    span = float(np.linalg.norm(across))
    ux = across / span
    uy = np.array([-ux[1], ux[0]])
    out, opened = [], []
    for (outer, inner, up, down), iris in zip(_EYES, irises):
        width = float(np.linalg.norm(pts[outer] - pts[inner]))
        d = iris - (pts[outer] + pts[inner]) / 2
        gap = float((pts[down] - pts[up]) @ uy) / width
        out += [d @ ux / width, d @ uy / width, gap]
        opened.append(gap)
    mid = (pts[33] + pts[263]) / 2
    nose = pts[_NOSE] - mid
    out += [nose @ ux / span, nose @ uy / span / max(0.1, float((pts[_CHIN] - pts[_TOP]) @ uy) / span),
            mid[0] / w - 0.5, mid[1] / h - 0.5, span / w]
    return np.array(out, np.float64), max(opened)


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.arctan2(b[1] - a[1], b[0] - a[0]))


def _crop(bgr: np.ndarray, center, side: float, angle: float, n: int) -> tuple[np.ndarray, np.ndarray]:
    """Recuadro girado, en RGB de 0 a 1, y la matriz para volver de sus píxeles a los de la imagen."""
    k = side / n
    c, s = np.cos(angle) * k, np.sin(angle) * k
    back = np.array([[c, -s, 0], [s, c, 0]])
    back[:, 2] = np.asarray(center) - back[:, :2] @ [n / 2, n / 2]
    crop = cv2.warpAffine(bgr, back, (n, n), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    return crop[:, :, ::-1].astype(np.float32) / 255, back


def _apply(m: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return pts @ m[:, :2].T + m[:, 2]


def _run(net, img: np.ndarray, names: tuple[str, ...]) -> list[np.ndarray]:
    net.setInput(np.ascontiguousarray(img.transpose(2, 0, 1)[None]))
    return [np.array(net.forward(n)) for n in names]      # de una en una: OpenCV 5 no las da juntas
