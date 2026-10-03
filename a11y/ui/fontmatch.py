"""Imita la letra del juego: busca, entre las fuentes instaladas, la que más se parece al texto que se ve.

Cómo funciona:
1. El pipeline recorta una línea de texto del juego y la convierte en una "silueta" de tinta (máscara en
   blanco y negro) usando los colores de letra y de fondo que ya detecta.
2. Aquí se escribe ese mismo texto (el que leyó el OCR) con cada fuente instalada —normal y negrita— y se
   compara su silueta con la del juego: forma de las letras (serifa o no, redondez, grosor del trazo) y
   proporción ancho/alto (fuentes estrechas o anchas).
3. La más parecida se usa para los parches de ese estilo de texto (mismo tamaño y color), con el tamaño
   en píxeles que hace que la altura de las letras coincida y un ajuste de espaciado para igualar el ancho.

El resultado se guarda por juego (fonts.json), así que la búsqueda solo se hace la primera vez.

¿Por qué no "fabricar" una fuente con las letras del juego? Porque la traducción usa letras que casi nunca
aparecen en el texto original (á, é, ñ, ¿, ¡…), y una fuente hecha a trozos de capturas mezclaría letras
nítidas con letras inventadas y tamaños distintos: queda peor que una fuente real parecida.
"""
from __future__ import annotations

import json
import logging
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

RENDER_PX = 64          # tamaño al que se dibuja cada candidata para compararla
MIN_SCORE = 0.3         # por debajo, ninguna se parece lo suficiente: se usa la letra normal de la app
SAMPLE_H = 48           # altura de la silueta del juego que se compara


@dataclass
class FontMatch:
    family: str
    bold: bool
    px_per_line: float   # tamaño de letra (px) por cada píxel de alto de línea del juego
    spacing: float       # espaciado entre letras en % (100 = normal)
    score: float


def ink_sample(img_bgr: np.ndarray, rect: tuple[int, int, int, int], fg_rgb, bg_rgb,
               max_h: int = SAMPLE_H) -> tuple[np.ndarray, float] | None:
    """Silueta de tinta de una línea de texto del juego (255 = letra) y la altura real de la tinta en px."""
    import cv2

    H, W = img_bgr.shape[:2]
    x, y, w, h = (int(v) for v in rect)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 - x0 < 12 or y1 - y0 < 8:
        return None
    fg = np.array(fg_rgb[::-1], np.float32)
    bg = np.array(bg_rgb[::-1], np.float32)
    if float(np.linalg.norm(fg - bg)) < 60:
        return None  # poco contraste: la silueta saldría mal
    crop = img_bgr[y0:y1, x0:x1].astype(np.float32)
    ink = np.linalg.norm(crop - fg, axis=2) < np.linalg.norm(crop - bg, axis=2)
    rows, cols = np.where(ink.any(axis=1))[0], np.where(ink.any(axis=0))[0]
    if rows.size < 4 or cols.size < 8:
        return None
    ink = ink[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    ink_h = float(ink.shape[0])
    mask = ink.astype(np.uint8) * 255
    if mask.shape[0] > max_h:
        f = max_h / mask.shape[0]
        mask = cv2.resize(mask, (max(1, int(mask.shape[1] * f)), max_h), interpolation=cv2.INTER_AREA)
    return mask, ink_h


def _crop_ink(mask: np.ndarray) -> np.ndarray | None:
    rows, cols = np.where((mask > 96).any(axis=1))[0], np.where((mask > 96).any(axis=0))[0]
    if rows.size < 2 or cols.size < 2:
        return None
    return mask[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


def score_masks(target: np.ndarray, rendered: np.ndarray) -> tuple[float, float]:
    """Parecido entre dos siluetas (0..1) y relación de anchos (juego / candidata) a igual altura."""
    import cv2

    t, r = _crop_ink(target), _crop_ink(rendered)
    if t is None or r is None:
        return 0.0, 1.0
    # las dos en tinta sí/no con el mismo umbral (si no, el borde suavizado engorda una de ellas)
    t = np.where(t >= 128, 255, 0).astype(np.uint8)
    r = np.where(r >= 128, 255, 0).astype(np.uint8)
    if t is None or r is None:
        return 0.0, 1.0
    th, tw = t.shape
    rh, rw = r.shape
    width_ratio = (tw / th) / max(1e-6, rw / rh)
    r_fit = cv2.resize(r, (tw, th), interpolation=cv2.INTER_AREA)
    a = cv2.GaussianBlur(t.astype(np.float32) / 255.0, (3, 3), 0)
    b = cv2.GaussianBlur(r_fit.astype(np.float32) / 255.0, (3, 3), 0)
    a -= a.mean()
    b -= b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    corr = float((a * b).sum() / den) if den > 0 else 0.0
    penalty = 0.6 * abs(float(np.log(max(1e-6, width_ratio))))  # más ancha o más estrecha de la cuenta
    # Grosor del trazo: la correlación premia las letras gruesas (tapan más), así que se compara aparte
    d_t = float((t >= 128).mean())
    d_r = float((r_fit >= 128).mean())
    if d_t > 0 and d_r > 0:
        penalty += 1.2 * abs(float(np.log(d_r / d_t)))
    return corr - penalty, width_ratio


def render_mask(text: str, family: str, bold: bool, px: int = RENDER_PX) -> tuple[np.ndarray, float] | None:
    """Silueta del texto escrito con esa fuente (y la altura de su tinta en px)."""
    from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter

    font = QFont(family)
    font.setPixelSize(px)
    font.setBold(bold)
    fm = QFontMetrics(font)
    w = fm.horizontalAdvance(text) + px
    h = fm.height() + px // 2
    if w <= 0 or w > 8000:
        return None
    img = QImage(w, h, QImage.Format_Grayscale8)
    img.fill(QColor(0, 0, 0))
    p = QPainter(img)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.setFont(font)
    p.setPen(QColor(255, 255, 255))
    p.drawText(px // 2, fm.ascent() + px // 4, text)
    p.end()
    ptr = img.constBits()
    arr = np.frombuffer(ptr, np.uint8, count=img.bytesPerLine() * h).reshape(h, img.bytesPerLine())[:, :w].copy()
    cropped = _crop_ink(arr)
    if cropped is None:
        return None
    return arr, float(cropped.shape[0])


def candidate_families(limit: int = 300) -> list[str]:
    """Fuentes instaladas que sirven para traducir al español (tienen á, ñ, ¿…) y se pueden escalar."""
    from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics

    out = []
    for fam in QFontDatabase.families(QFontDatabase.Latin):
        if fam.startswith("@") or QFontDatabase.isPrivateFamily(fam) or not QFontDatabase.isSmoothlyScalable(fam):
            continue
        if any(w in fam.lower() for w in ("math", "symbol", "emoji", "dingbat", "wingding", "webding", "marlett")):
            continue
        fm = QFontMetrics(QFont(fam))
        if not all(fm.inFontUcs4(ord(c)) for c in "aáñ¿Ég"):
            continue
        out.append(fam)
        if len(out) >= limit:
            break
    return out


def best_match(sample: np.ndarray, ink_h: float, line_h: float, text: str,
               candidates: list[tuple[str, bool]]) -> FontMatch | None:
    """Prueba todas las candidatas de golpe (para tests y uso sin interfaz)."""
    job = _Job("", sample, ink_h, line_h, text, deque(candidates))
    while job.queue:
        job.step()
    return job.result()


class _Job:
    def __init__(self, sig: str, sample: np.ndarray, ink_h: float, line_h: float, text: str, queue: deque):
        self.sig, self.sample, self.ink_h, self.line_h, self.text = sig, sample, ink_h, line_h, text
        self.queue = queue
        self.best: tuple[float, str, bool, float, float] | None = None  # score, family, bold, px, spacing

    def step(self) -> None:
        family, bold = self.queue.popleft()
        rendered = render_mask(self.text, family, bold)
        if rendered is None:
            return
        mask, ink_px = rendered
        score, ratio = score_masks(self.sample, mask)
        if self.best is None or score > self.best[0]:
            px = RENDER_PX * self.ink_h / max(1.0, ink_px)       # misma altura de letra que el juego
            spacing = float(np.clip(100.0 * ratio, 85.0, 120.0))  # mismo ancho de línea
            self.best = (score, family, bold, px, spacing)

    def result(self) -> FontMatch | None:
        if self.best is None or self.best[0] < MIN_SCORE:
            return None
        score, family, bold, px, spacing = self.best
        return FontMatch(family, bold, px / max(1.0, self.line_h), spacing, round(score, 3))


try:
    from PySide6.QtCore import QObject, QTimer, Signal
except ImportError:  # pragma: no cover
    QObject = object  # type: ignore[assignment,misc]
    Signal = None  # type: ignore[assignment]

if Signal is not None:
    class FontMatcher(QObject):
        """Busca en segundo plano (a ratos, sin congelar la interfaz) la fuente de cada estilo del juego."""

        matched = Signal(str, object)  # firma del estilo, FontMatch | None

        def __init__(self, game: str, store: Path | None = None, budget_ms: float = 6.0):
            super().__init__()
            self.game = game or "General"
            self.store = store
            self.budget = budget_ms / 1000.0
            self.matches: dict[str, FontMatch | None] = {}
            self._jobs: deque[_Job] = deque()
            self._candidates: list[tuple[str, bool]] | None = None
            self._failed: dict[str, int] = {}
            self._timer = QTimer(self, interval=15, timeout=self._work)
            self._load()

        def _load(self) -> None:
            if not self.store or not self.store.exists():
                return
            try:
                data = json.loads(self.store.read_text(encoding="utf-8")).get(self.game, {})
                self.matches = {k: (FontMatch(**v) if v else None) for k, v in data.items()}
            except Exception:
                log.warning("No se pudieron leer las fuentes guardadas", exc_info=True)

        def _save(self) -> None:
            if not self.store:
                return
            try:
                data = json.loads(self.store.read_text(encoding="utf-8")) if self.store.exists() else {}
                data[self.game] = {k: (asdict(v) if v else None) for k, v in self.matches.items()}
                self.store.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception:
                log.warning("No se pudieron guardar las fuentes", exc_info=True)

        def get(self, sig: str) -> FontMatch | None:
            return self.matches.get(sig) if sig else None

        def offer(self, sig: str, sample, ink_h: float, line_h: float, text: str) -> None:
            """Una muestra de un estilo de texto del juego. Solo se busca una vez por estilo."""
            if not sig or sample is None or sig in self.matches or any(j.sig == sig for j in self._jobs):
                return
            if sum(c.isalpha() for c in text) < 6:
                return  # muy poco texto para distinguir fuentes
            if self._candidates is None:
                fams = candidate_families()
                self._candidates = [(f, b) for f in fams for b in (False, True)]
                log.info("Imitar la letra del juego: %d fuentes candidatas", len(fams))
            self._jobs.append(_Job(sig, sample, ink_h, line_h, text, deque(self._candidates)))
            if not self._timer.isActive():
                self._timer.start()

        def _work(self) -> None:
            end = time.perf_counter() + self.budget
            while self._jobs and time.perf_counter() < end:
                job = self._jobs[0]
                if job.queue:
                    job.step()
                    continue
                self._jobs.popleft()
                m = job.result()
                if m is None:
                    self._failed[job.sig] = self._failed.get(job.sig, 0) + 1
                    if self._failed[job.sig] < 3:
                        continue  # se probará con otra muestra de ese estilo (otro texto)
                self.matches[job.sig] = m
                log.info("Letra del juego (%s): %s", job.sig,
                         f"{m.family}{' negrita' if m.bold else ''} ({m.score:.2f})" if m else "ninguna parecida")
                self._save()
                self.matched.emit(job.sig, m)
            if not self._jobs:
                self._timer.stop()
