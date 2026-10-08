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
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

RENDER_PX = 64          # tamaño al que se dibuja cada candidata para compararla
MIN_SCORE = 0.7         # por debajo, ninguna se parece lo suficiente (Rockwell 0,49 o Bahnschrift 0,32 para una letra
                        # normal salían raras): se usa la letra principal del juego o la normal de la app
SURE_SCORE = 0.8        # por debajo, si el juego usa sobre todo otra letra, se usa esa (un juego usa una o dos)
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


PROBE_PX = 24     # primera pasada: todas las fuentes, pequeñas y solo normales (rápido)
PROBE_H = 20
FINALISTS = 8     # segunda pasada: las mejores, grandes y también en negrita


def best_match(sample: np.ndarray, ink_h: float, line_h: float, text: str,
               families: list[str]) -> FontMatch | None:
    """La fuente instalada más parecida, en dos pasadas para que tarde poco (~0,3-0,5 s con 300 fuentes).

    1. Todas las fuentes a tamaño pequeño, comparadas con la silueta del juego reducida: descarta las que no
       se parecen nada (sin serifa vs. con serifa, anchas vs. estrechas…).
    2. Las mejores, a tamaño grande y en normal y negrita, con la silueta completa: elige la buena y calcula
       su tamaño y espaciado.
    """
    import cv2

    if isinstance(families, list) and families and isinstance(families[0], tuple):
        families = list(dict.fromkeys(f for f, _ in families))  # compatibilidad: pares (familia, negrita)
    small = sample
    if sample.shape[0] > PROBE_H:
        f = PROBE_H / sample.shape[0]
        small = cv2.resize(sample, (max(1, int(sample.shape[1] * f)), PROBE_H), interpolation=cv2.INTER_AREA)
    ranked = []
    for fam in families:
        r = render_mask(text, fam, False, PROBE_PX)
        if r is not None:
            ranked.append((score_masks(small, r[0])[0], fam))
    ranked.sort(reverse=True)
    best: tuple[float, str, bool, float, float] | None = None
    for _, fam in ranked[:FINALISTS]:
        for bold in (False, True):
            r = render_mask(text, fam, bold)
            if r is None:
                continue
            mask, ink_px = r
            score, ratio = score_masks(sample, mask)
            if best is None or score > best[0]:
                px = RENDER_PX * ink_h / max(1.0, ink_px)          # misma altura de letra que el juego
                spacing = float(np.clip(100.0 * ratio, 85.0, 120.0))  # mismo ancho de línea
                best = (score, fam, bold, px, spacing)
    if best is None or best[0] < MIN_SCORE:
        return None
    score, fam, bold, px, spacing = best
    return FontMatch(fam, bold, px / max(1.0, line_h), spacing, round(score, 3))


def _sig_parts(sig: str) -> tuple[int, str]:
    """"h11-fg444-bgd" -> (11, "fg444-bgd")"""
    head, _, rest = sig.partition("-")
    try:
        return int(head[1:]), rest
    except ValueError:
        return 0, rest


try:
    from PySide6.QtCore import QObject, QThread, Signal
except ImportError:  # pragma: no cover
    QObject = object  # type: ignore[assignment,misc]
    Signal = None  # type: ignore[assignment]

_RETIRED: list = []
_MATCH_LOCK = threading.Lock()  # las búsquedas de letra no se solapan entre hilos

if Signal is not None:
    class _MatchThread(QThread):
        """Busca las fuentes en otro hilo: la interfaz y las traducciones no esperan."""

        done = Signal(str, object)  # firma, FontMatch | None

        def __init__(self, families: list[str]):
            super().__init__()
            self.families = families
            self._jobs: deque = deque()
            self._cond = threading.Condition()
            self._stop = False

        def submit(self, job: tuple) -> None:
            with self._cond:
                self._jobs.append(job)
                self._cond.notify()

        def stop(self) -> None:
            with self._cond:
                self._stop = True
                self._cond.notify()

        def run(self) -> None:
            while True:
                with self._cond:
                    while not self._jobs and not self._stop:
                        self._cond.wait(0.5)
                    if self._stop:
                        return
                    sig, sample, ink_h, line_h, text = self._jobs.popleft()
                t0 = time.perf_counter()
                try:
                    with _MATCH_LOCK:  # una búsqueda a la vez (otra partida aún cerrándose, por ejemplo)
                        m = best_match(sample, ink_h, line_h, text, self.families)
                except Exception:
                    log.exception("Error buscando la letra del juego")
                    m = None
                log.info("Letra del juego (%s): %s en %.2f s", sig,
                         f"{m.family}{' negrita' if m.bold else ''} ({m.score:.2f})" if m else "ninguna parecida",
                         time.perf_counter() - t0)
                self.done.emit(sig, m)

    class FontMatcher(QObject):
        """Fuente del juego para cada estilo de texto: la guardada, una ya encontrada para un estilo
        parecido (al instante) o la que se busca en segundo plano."""

        matched = Signal(str, object)  # firma del estilo, FontMatch | None

        def __init__(self, game: str, store: Path | None = None):
            super().__init__()
            self.game = game or "General"
            self.store = store
            self.matches: dict[str, FontMatch | None] = {}
            self._failed: dict[str, int] = {}
            self._busy: set[str] = set()
            self._thread: _MatchThread | None = None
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

        def get(self, sig: str, allow_any: bool = True) -> FontMatch | None:
            """La de ese estilo o, mientras se busca, la de un estilo del mismo color y tamaño parecido."""
            if not sig:
                return None
            good = {k: m for k, m in self.matches.items() if m is not None and m.score >= MIN_SCORE}
            main = self._main(good)
            if sig in self.matches:
                m = good.get(sig)
                if m is None:   # ninguna se parecía de verdad: la principal del juego (en frases) o la normal
                    return main if allow_any else None
                if m.score < SURE_SCORE and main is not None and (m.family, m.bold) != (main.family, main.bold):
                    return main   # parecido flojo a otra letra: mejor la que usa el juego en casi todo
                return m
            h, rest = _sig_parts(sig)
            near = [(abs(h2 - h), m) for k, m in good.items() for h2, rest2 in [_sig_parts(k)]
                    if rest2 == rest and abs(h2 - h) <= 3]
            if near:
                return min(near, key=lambda x: x[0])[1]
            if not allow_any:
                return None
            # Ningún estilo parecido aún: la letra que más usa este juego (mejor eso que la de Windows, que
            # desentona: los juegos suelen usar una o dos fuentes para todo)
            return main

        @staticmethod
        def _main(good: dict) -> FontMatch | None:
            """La letra que más usa el juego (con al menos dos estilos que se le parezcan de verdad)."""
            if not good:
                return None
            from collections import Counter

            (fam, n), = Counter((m.family, m.bold) for m in good.values()).most_common(1)
            if n < 2 and len(good) > 1:
                return None
            return max((m for m in good.values() if (m.family, m.bold) == fam), key=lambda m: m.score)

        def offer(self, sig: str, sample, ink_h: float, line_h: float, text: str) -> None:
            """Una muestra de un estilo de texto del juego. Solo se busca una vez por estilo."""
            if not sig or sample is None or sig in self.matches or sig in self._busy:
                return
            if sum(c.isalpha() for c in text) < 6:
                return  # muy poco texto para distinguir fuentes
            if self._thread is None:
                fams = candidate_families()  # QFontDatabase: mejor en el hilo de la interfaz
                log.info("Imitar la letra del juego: %d fuentes candidatas", len(fams))
                self._thread = _MatchThread(fams)
                self._thread.done.connect(self._on_done)
                self._thread.start()
            self._busy.add(sig)
            self._thread.submit((sig, sample, ink_h, line_h, text))

        def _on_done(self, sig: str, m) -> None:
            self._busy.discard(sig)
            if m is None:
                self._failed[sig] = self._failed.get(sig, 0) + 1
                if self._failed[sig] < 3:
                    return  # se probará con otra muestra de ese estilo (otro texto)
            self.matches[sig] = m
            self._save()
            self.matched.emit(sig, m)

        def close(self) -> QThread | None:
            """Para la búsqueda sin esperar; devuelve el hilo (si sigue vivo) para esperarlo al salir."""
            t, self._thread = self._thread, None
            if t is not None:
                try:
                    t.done.disconnect(self._on_done)
                except (RuntimeError, TypeError):
                    pass
                t.stop()
                # que Python no destruya el hilo mientras aún termina (Qt abortaría la app)
                _RETIRED.append(t)
                t.finished.connect(lambda: _RETIRED.remove(t) if t in _RETIRED else None)
            return t
