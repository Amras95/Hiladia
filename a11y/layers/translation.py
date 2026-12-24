"""Capa 1: captura → OCR → agrupación → (estabilidad) → caché/traducción.

`TranslationPipeline.step()` es puro Python (testeable sin interfaz);
`PipelineWorker` lo ejecuta en bucle en un hilo de Qt.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from ..capture import Frame, Grabber
from ..config import TranslationConfig
from ..ocr.memory import same_text
from ..ocr import CJK_LANGS, OcrEngine, filter_lines, group_lines, keep_paragraph, normalize
from ..ocr.grouping import _is_label as is_label, fix_glued_words, new_sentence, strip_keycap
from .langguess import already_in, foreign_script, unknown_ratio
from .speech import is_dialogue
from ..translate import TranslationError, TranslationService
from ..translate.book import _garbled

log = logging.getLogger(__name__)


@dataclass
class TextStyle:
    """Aspecto del texto original, para que la traducción lo sustituya sin desentonar."""
    bg: tuple[int, int, int]   # color de fondo alrededor del texto (RGB)
    fg: tuple[int, int, int]   # color de las letras (RGB)
    line_h: float              # altura de una línea en píxeles físicos
    lines: int = 1
    sig: str = ""              # "firma" del estilo (tamaño + color): textos con la misma letra del juego
    # Muestra para buscar la fuente del juego (solo las primeras veces que aparece cada estilo)
    sample: object = field(default=None, compare=False, repr=False)
    sample_ink_h: float = field(default=0.0, compare=False, repr=False)
    sample_text: str = field(default="", compare=False, repr=False)
    # Fondo "limpio" (el del juego sin las letras), para que la traducción no lleve un recuadro liso
    plate: object = field(default=None, compare=False, repr=False)
    plate_rect: tuple = field(default=(), compare=False, repr=False)    # dónde va, en el escritorio
    plate_anchor: tuple = field(default=(), compare=False, repr=False)  # posición del texto al sacarlo
    plate_busy: float = field(default=0.0, compare=False, repr=False)   # cuánto dibujo tiene ese fondo
    plate_alpha: object = field(default=None, compare=False, repr=False)  # dónde estaban las letras (0-255)
    # Icono de la tecla delante del botón ("[R] History"): dónde está y su imagen, para recolocarlo si la
    # traducción es más larga y no cabe ("Reproducción automática")
    icon_rect: tuple = field(default=(), compare=False, repr=False)
    icon_img: object = field(default=None, compare=False, repr=False)
    # Iconos de tecla dentro de la frase ("Pulsa [Q] para…"): dónde estaban y su imagen, en orden;
    # la traducción los lleva marcados como «[Q]» y se dibujan en ese punto
    inline_rects: list = field(default_factory=list, compare=False, repr=False)
    inline_imgs: list = field(default_factory=list, compare=False, repr=False)
    # "Foto" del texto para el rastreador, de la misma imagen que leyó el OCR (grises, a su escala)
    track_tpl: object = field(default=None, compare=False, repr=False)
    # Colores (RGB) de los tramos {resaltados} de la frase: palabras clave en otro color
    highlights: list = field(default_factory=list, compare=False, repr=False)
    # Texto girado (títulos, carteles en diagonal): ángulo en grados y tamaño real (largo, alto) de la línea en
    # píxeles físicos, para dibujar la traducción en la misma dirección
    angle: float = field(default=0.0, compare=False)
    rot_size: tuple = field(default=(), compare=False, repr=False)
    # Letras de la frase entera (cinemática ya vista), a tamaño real: se borran ya aunque aún no hayan salido
    erase_mask: object = field(default=None, compare=False, repr=False)

    def contrast(self) -> float:
        """Contraste WCAG entre letras y fondo (1 = invisible, 21 = negro sobre blanco)."""
        def lum(c):
            def ch(v):
                v /= 255.0
                return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
            r, g, b = c
            return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)
        a, b = sorted((lum(self.bg), lum(self.fg)), reverse=True)
        return (a + 0.05) / (b + 0.05)

    def dimmed(self) -> bool:
        """¿Texto atenuado (el fondo detrás de un menú, un logotipo apagado)? Poco contraste de luz Y de color:
        unas letras rosas o rojas sobre gris oscuro tienen poco contraste de luz, pero se leen perfectamente."""
        if self.contrast() >= 2.5:
            return False
        fg, bg = (float(v) for v in self.fg), (float(v) for v in self.bg)
        dist = sum((x - y) ** 2 for x, y in zip(fg, bg)) ** 0.5
        chroma = max(self.fg) - min(self.fg)
        return not (dist >= 110 and chroma >= 80)


@dataclass
class TranslatedItem:
    key: str                  # texto original normalizado
    original: str
    translation: str | None   # None = aún pendiente (texto inestable o error de red)
    rect: tuple[int, int, int, int]  # x, y, w, h físicos en el escritorio
    style: TextStyle | None = None
    live: bool = False        # traducción provisional de un texto que aún se está escribiendo
    stuck: bool = False       # el traductor no supo traducirlo: no se espera traducción (no es "pendiente")
    role: str = ""            # "dialogue" (frase), "name" (placa del personaje) o "" (menús, botones…)
    speaker: str = ""         # nombre del personaje que dice esta frase (si se ve su placa)
    talking: bool | None = None  # ¿se veía a alguien mover la boca mientras se escribía? None = no se sabe
    dialog_id: str = ""       # la misma frase mientras se escribe tiene el mismo id (para leerla una vez)
    started: float = 0.0      # cuándo empezó a escribirse
    progress: float | None = None  # texto a medio escribir de una frase ya vista: parte escrita (0..1)
    instant: bool = False     # se pone entera de golpe (frase de una cinemática ya vista)
    provisional: bool = False  # traducción rápida; la buena está llegando (se espera un momento a ponerla)
    aside: tuple | None = None  # dónde dibujarla SIN tapar el original (cinemática grabándose y la captura nos ve)


_TITLE_TOKEN = re.compile(r"[^\W_]+")
# Palabras que acompañan al título en la ventana o en la tienda pero no forman parte del logotipo
_TITLE_EXTRAS = {"collection", "remastered", "hd", "remaster", "edition", "deluxe", "definitive", "trilogy",
                 "anniversary", "remake", "complete", "goty", "steam", "windows", "pc", "launcher"}


class GameTitle:
    """El nombre del juego (título de la ventana, nombre en Wikidata…): su logotipo no se traduce."""

    def __init__(self, titles: list[str], lang: str = "en"):
        self.lang = lang
        self.words: set[str] = set()
        self.phrases: list[str] = []
        for t in titles:
            t = (t or "").strip()
            toks = _TITLE_TOKEN.findall(t.casefold())
            if not toks or len(toks) > 12:
                continue
            self.words.update(toks)
            self.phrases.append(t)
            core = [w for w in t.split() if w.casefold().strip(":-–") not in _TITLE_EXTRAS]
            if 2 <= len(core) < len(t.split()):
                self.phrases.append(" ".join(core))  # "Ace Attorney Investigations" (sin "Collection")
        self.phrases = list(dict.fromkeys(self.phrases))

    def __bool__(self) -> bool:
        return bool(self.words)

    def _known(self, tok: str) -> bool:
        if tok in self.words:
            return True
        if len(tok) < 6:
            return False
        # el OCR lee mal las letras adornadas del logotipo ("NESTTGATIONS" por "INVESTIGATIONS")
        return any(abs(len(w) - len(tok)) <= 3 and SequenceMatcher(None, w, tok).ratio() >= 0.75
                   for w in self.words if len(w) >= 6)

    def matches(self, text: str) -> bool:
        """¿Es (un trozo de) el logotipo? Todas sus palabras son del título: "Ace", "INVESTIGATIONS"…"""
        toks = _TITLE_TOKEN.findall(text.casefold())
        if not toks or len(toks) > 8 or not all(self._known(t) for t in toks):
            return False
        if len(toks) == 1:
            # una palabra suelta: solo si no es una palabra corriente ("New", "Game", "The"…)
            from ..glossary.extract import word_frequency

            f = word_frequency(toks[0], self.lang)
            return len(toks[0]) >= 3 and (f is None or f < 5.0)
        return True


def looks_like_logo(text: str, line_h: float, median_h: float) -> bool:
    """Letras grandes, en mayúsculas y pocas palabras, mucho más altas que el resto del texto en pantalla:
    parte de un logotipo (subtítulo del juego), no un texto que haya que traducir."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 4 or len(text.split()) > 4:
        return False
    upper = sum(c.isupper() for c in letters) / len(letters)
    if line_h >= 2.2 * median_h:
        return True  # enorme: el logotipo ("Ace Miles Edgeworth")
    return upper >= 0.85 and line_h >= 1.3 * median_h


def style_signature(st: TextStyle) -> str:
    """Textos del mismo tamaño y color suelen usar la misma letra (diálogos, nombres, menús…)."""
    q = lambda c: "".join(f"{v // 48:x}" for c_ in [c] for v in c_)  # noqa: E731 - color en 6 niveles
    return f"h{int(round(st.line_h / 6.0))}-fg{q(st.fg)}-bg{'d' if sum(st.bg) < 384 else 'l'}"


def sample_style(img: np.ndarray, x: float, y: float, w: float, h: float, lines: int) -> TextStyle:
    """Toma el color de fondo del borde que rodea al texto y el de las letras (lo más distinto al fondo)."""
    H, W = img.shape[:2]
    x, y, w, h = int(x), int(y), max(1, int(w)), max(1, int(h))
    line_h = h / max(1, lines)
    pad = max(3, int(line_h * 0.3))
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(W, x + w + pad), min(H, y + h + pad)
    xi0, yi0, xi1, yi1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    strips = [img[y0:yi0, x0:x1], img[yi1:y1, x0:x1], img[yi0:yi1, x0:xi0], img[yi0:yi1, xi1:x1]]
    ring = np.concatenate([s_.reshape(-1, 3) for s_ in strips if s_.size]) if any(s_.size for s_ in strips) \
        else img[yi0:yi1, xi0:xi1].reshape(-1, 3)
    if ring.size == 0:
        return TextStyle((16, 16, 16), (255, 255, 255), line_h, lines)
    bg = np.median(ring.astype(np.float32), axis=0)
    inner = img[yi0:yi1, xi0:xi1].reshape(-1, 3).astype(np.float32)
    if inner.shape[0] > 20000:
        inner = inner[:: inner.shape[0] // 20000 + 1]
    fg = 255 - bg
    if inner.size:
        dist = np.linalg.norm(inner - bg, axis=1)
        strong = inner[dist >= np.percentile(dist, 90)]
        if strong.size and float(np.max(dist)) > 40:
            fg = np.median(strong, axis=0)
    to_rgb = lambda c: (int(c[2]), int(c[1]), int(c[0]))  # noqa: E731 - la imagen está en BGR
    return TextStyle(to_rgb(bg), to_rgb(fg), line_h, lines)


@dataclass
class StepResult:
    items: list[TranslatedItem] = field(default_factory=list)
    source_rect: tuple[int, int, int, int] | None = None
    frame_rect: tuple[int, int, int, int] | None = None
    changed: bool = True
    ocr_ms: float = 0.0
    translate_ms: float = 0.0
    error: str = ""
    status: str = ""
    learned: list[str] = field(default_factory=list)  # términos del glosario aprendidos en este paso
    notice: str = ""   # aviso informativo (p. ej. "usando el traductor local porque Google bloqueó")
    requests: int = 0  # peticiones al traductor en esta sesión
    improving: int = 0  # textos esperando la traducción buena (dos velocidades)
    paused: bool = False  # el juego no está en primer plano
    capture_method: str = ""  # cómo se leyó el juego: "wgc", "screen", "printwindow"
    live_note: str = ""       # por qué no hay traducción en directo (vacío = disponible o desactivada)
    upgrade_error: str = ""   # por qué no llega la traducción del traductor elegido (se ve la rápida)
    drop: list[str] = field(default_factory=list)  # traducciones que hay que quitar YA (aunque la imagen no cambie)
    debug_seq: int | None = None  # número de la imagen en la grabación de depuración (para ponerle el overlay)
    grab_t: float = 0.0  # cuándo se capturó la imagen leída (time.monotonic): más nueva que un "ya no está"?
    # frases de diálogo que desaparecieron antes de traducirse y cuya traducción acaba de llegar:
    # (clave, traducción, personaje), para dejarlas a un lado el tiempo de leerlas
    late: list = field(default_factory=list)


# Números sueltos ("3 keys") cambian el sentido; un dígito dentro de una palabra ("Ga1lery") es ruido del OCR
GROW_QUIET = 0.9   # s sin crecer para dar por terminada una frase que se estaba escribiendo
RECALL_WHOLE = 0.7  # parte de una frase ya conocida que hay que leer para poner su traducción entera
TYPE_HOLD = 0.35   # s sin crecer para enseñar la traducción de un texto del cuadro de diálogo que no acaba en punto
TYPE_HOLD_MAX = 1.2   # ... como mucho (con un fondo que se mueve nunca parecería quieto)
TYPE_HOLD_OPEN = 1.5  # ... y si abrió un paréntesis que aún no ha cerrado ("(Hm...?" sigue seguro)
BLINK_EVERY = 2.0    # s como mucho entre dos parpadeos de la flecha de «sigue» del cuadro de diálogo
TYPE_HOLD_END = 0.2   # ... y si acaba en punto ("Hmph." puede seguir: "Hmph. You've got some nerve…")
INK_READ = 0.12    # s sin letras nuevas en el cuadro de diálogo para leerlo
INK_DONE = 0.65    # s sin letras nuevas para dar por terminada una frase que acaba en punto (. ! ? …)
NEW_QUIET = 0.5    # s que tiene que llevar una frase nueva en pantalla (texto que pasa solo) antes de traducirla
QUIET_INPUT = 2.5  # s sin pulsar nada: el texto que se escribe ahora no lo ha pedido el jugador (cinemática)
LIVE_EVERY = 1.2   # s: como mucho una traducción provisional así de a menudo por frase que se escribe
PLATE_KEEP = 30.0  # s que se guarda el fondo limpio de un texto que ha dejado de verse (por si vuelve)
OWN_KEEP = 8.0     # s que se mantiene una traducción que la captura ve encima de su frase sin volver a ver la frase
_NUMBERS = re.compile(r"(?<![^\W\d_])\d+(?![^\W\d_])")


def _small_gray(img: np.ndarray) -> np.ndarray:
    import cv2

    h, w = img.shape[:2]
    target_w = 320
    scale = target_w / float(w) if w > target_w else 1.0
    small = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.int16)


def _gap_after_icon(img: np.ndarray, x: float, y: float, w: float, h: float,
                    need_filled: bool = False) -> float | None:
    """Distancia desde `x` hasta donde empieza el texto tras el icono de una tecla ("[R] History").

    Busca, en la primera mitad de la caja, el primer hueco vertical sin tinta tras un bloque de tinta (el
    icono). Con `need_filled`, el bloque tiene que parecer un icono (cuadrado relleno, no letras).
    Devuelve None si no hay un hueco claro.
    """
    H, W = img.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(W, int(x + w)), min(H, int(y + h))
    bh = y1 - y0
    if x1 - x0 < 8 or bh < 6:
        return None
    gray = img[y0:y1, x0:x1].astype(np.float32)
    gray = gray.mean(axis=2) if gray.ndim == 3 else gray
    bg = float(np.median(gray))
    ink = (np.abs(gray - bg) > 40).mean(axis=0)   # parte de cada columna que no es fondo
    min_gap = max(3, int(bh * (0.2 if need_filled else 0.12)))
    limit = int((x1 - x0) * 0.5)
    start, run = None, 0
    speck = 0.08 if need_filled else 0.04   # motas sueltas de una columna no son un icono
    for i in range(limit):
        if ink[i] > speck:
            if start is not None and run >= min_gap:
                block = ink[start:i - run]
                if need_filled and not (0.45 * bh <= len(block) <= 1.4 * bh and float(block.mean()) >= 0.5):
                    return None  # lo de la izquierda son letras, no un icono
                return float(max(0, i - 2))  # aquí empieza el texto (con un pelín de margen)
            if start is None:
                start = i
            run = 0
        elif start is not None:
            run += 1
    return None


def _locate_keycap(img: np.ndarray, x: float, y: float, w: float, h: float) -> tuple[float, float, float] | None:
    """Icono de tecla junto al principio de una etiqueta ("[R] History"), esté fuera de la caja del OCR, dentro
    o cortado por ella. Devuelve (izquierda, derecha, dónde empieza el texto) o None.

    Se buscan columnas de un solo color, distinto del fondo del texto, que formen un bloque del tamaño de una tecla
    con bordes claros a los dos lados (lo de la izquierda puede ser cualquier cosa: el dibujo del juego…)."""
    H, W = img.shape[:2]
    ya, yb = max(0, int(y)), min(H, int(y + h))
    bh = yb - ya
    if bh < 6:
        return None
    a = max(0, int(x - 3.0 * bh))
    b = min(W, int(x + min(w * 0.6, 2.8 * bh)))
    if b - a < 8:
        return None
    band = img[ya:yb].astype(np.float32)
    band = band.mean(axis=2) if band.ndim == 3 else band
    text = band[:, int(x + 0.5 * w):max(int(x + 0.5 * w) + 1, int(x + w))]
    if text.size == 0:
        return None
    ref = float(np.median(text))                       # fondo del texto (las letras son finas: minoría)
    g = band[:, a:b]
    med = np.median(g, axis=0)
    uni = (np.abs(g - med[None, :]) <= 40).mean(axis=0)
    nonbg = (np.abs(g - ref) > 60).mean(axis=0)
    # columnas de la tecla: de un color distinto del fondo del texto (o casi todo "no fondo": teclas anchas
    # con su nombre escrito, como "Space")
    cand = ((uni >= 0.55) & (np.abs(med - ref) > 60)) | (nonbg >= 0.65)
    runs, start, holes = [], None, 0
    for i in range(len(cand) + 1):
        on = i < len(cand) and bool(cand[i])
        prev = i - 1 - holes
        if (on and start is not None and uni[i] >= 0.55 and uni[prev] >= 0.55
                and abs(float(med[i]) - float(med[prev])) > 40):
            runs.append((start, i - holes))       # cambia de color: otro bloque
            start, holes = i, 0
        elif on:
            if start is None:
                start = i
            holes = 0
        elif start is not None:
            holes += 1
            if holes > 2 or i == len(cand):
                runs.append((start, i - holes + 1))
                start, holes = None, 0
    best = None
    for r0, r1 in runs:
        width = r1 - r0
        if not 0.4 * bh <= width <= 2.8 * bh or (r0 == 0 and a > 0):
            continue  # demasiado estrecho/ancho, o sigue más allá de lo mirado (no es un bloque suelto)
        right = a + r1
        if not x - 0.9 * bh <= right <= x + 2.6 * bh:
            continue
        if best is None or abs(right - x) < abs(best[1] - x):
            best = (a + r0, right)
    if best is None:
        return None
    left, right = best
    iy, ih = _keycap_rows(img, left, right, y, h)
    if not (_is_keycap(img, left, right, y, h) or _is_keycap(img, left, right, iy, ih)):
        return None
    # el texto empieza tras el hueco que sigue al icono
    ink = (np.abs(band[:, int(right):min(W, int(right + 1.2 * bh))] - ref) > 40).mean(axis=0) > 0.04
    tstart = right + 2
    seen_gap = False
    for i, v in enumerate(ink):
        if not v:
            seen_gap = True
        elif seen_gap:
            tstart = right + max(0, i - 1)
            break
    return float(left), float(right), float(tstart)


def _is_keycap(img: np.ndarray, x0: float, x1: float, y: float, h: float) -> bool:
    """¿Es [x0, x1) un icono de tecla (un cuadradito de un color, con su letra) y no el borde de un botón?

    El icono de una tecla es un bloque de un solo color, distinto del fondo del texto (el del hueco hasta el
    texto) y con un borde izquierdo claro: lo de su izquierda es otra cosa (el fondo, el dibujo del juego…).
    En los botones de menú, lo que parecía un "icono" era la flecha «<» del borde del botón más lo de fuera del
    botón: dos colores mezclados, o el mismo color que lo de su izquierda. Eso no se recoloca.
    """
    H, W = img.shape[:2]
    ya, yb = max(0, int(y)), min(H, int(y + h))
    a, b = max(0, int(x0)), min(W, int(round(x1)))
    if yb - ya < 4 or b - a < 3:
        return False
    gray = img[ya:yb].astype(np.float32)
    gray = gray.mean(axis=2) if gray.ndim == 3 else gray
    bh = yb - ya
    if not 0.4 * bh <= b - a <= 2.8 * bh:   # hasta teclas anchas ("Space", "Enter")
        return False
    gap = gray[:, b:min(W, b + max(2, int(0.3 * bh)))]
    if gap.size == 0:
        return False
    ref = float(np.median(gap))                        # el fondo del texto (el del hueco tras el icono)
    block = gray[:, a:b]
    off = np.abs(block - ref) > 40
    if float(off.mean()) < 0.35:
        return False                                   # no hay un bloque relleno: son letras o nada
    med = float(np.median(block[off]))                 # el color de la tecla (no el de su letra ni el fondo)
    if float((np.abs(block - med) <= 40).mean()) < 0.45:
        return False                                   # dos colores mezclados: borde de un botón y lo de fuera
    left = gray[:, max(0, a - max(3, int(0.25 * bh))):max(0, a - 1)]
    if left.size and abs(float(np.median(left)) - med) <= 40:
        return False                                   # sigue igual hacia la izquierda: no es un bloque suelto
    return True


def _find_keycap(img: np.ndarray, x0: float, x1: float, y: float, h: float) -> tuple[float, float] | None:
    """Icono de tecla dentro del hueco [x0, x1) de una línea (entre dos trozos de frase). (izq, der) o None."""
    H, W = img.shape[:2]
    ya, yb = max(0, int(y)), min(H, int(y + h))
    a, b = max(0, int(x0)), min(W, int(x1))
    if yb - ya < 4 or b - a < 4:
        return None
    gray = img[ya:yb, a:b].astype(np.float32)
    gray = gray.mean(axis=2) if gray.ndim == 3 else gray
    ref = float(np.median(np.concatenate([gray[:, :2].ravel(), gray[:, -2:].ravel()])))
    ink = (np.abs(gray - ref) > 40).mean(axis=0) > 0.3
    best, start = None, None
    for i, on in enumerate(list(ink) + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            if best is None or i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    if best is None:
        return None
    left, right = a + best[0], a + best[1]
    # el icono suele ser más bajo (o más alto) que la línea: se comprueba con su alto real
    iy, ih = _keycap_rows(img, left, right, y, h)
    ok = _is_keycap(img, left, right, iy, ih) or _is_keycap(img, left, right, y, h)
    return (float(left), float(right)) if ok else None


def _keycap_rows(img: np.ndarray, left: float, right: float, y: float, h: float) -> tuple[float, float]:
    """Alto real del icono (suele ser más bajo o más alto que las letras de la línea): (arriba, alto)."""
    H, W = img.shape[:2]
    a, b = max(0, int(left)), min(W, int(right))
    y0, y1 = max(0, int(y - 0.6 * h)), min(H, int(y + 1.6 * h))
    if b - a < 2 or y1 - y0 < 2:
        return y, h
    g = img[y0:y1, a:b].astype(np.float32)
    g = g.mean(axis=2) if g.ndim == 3 else g
    mid = g[max(0, int(y - y0)):int(y - y0 + h)]
    bg = float(np.median(img[max(0, int(y)):int(y + h), min(W - 1, b):min(W, b + 4)].astype(np.float32)))
    ink = mid[np.abs(mid - bg) > 40] if mid.size else mid
    if ink.size == 0:
        return y, h
    color = float(np.median(ink))                       # el color del icono (no el del fondo)
    rows = (np.abs(g - color) <= 40).mean(axis=1) >= 0.5
    best, start = None, None
    for i, on in enumerate(list(rows) + [False]):       # la franja más larga de filas del color del icono
        if on and start is None:
            start = i
        elif not on and start is not None:
            if best is None or i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    if best is None or best[1] - best[0] < 0.3 * h:
        return y, h
    return float(y0 + best[0]), float(best[1] - best[0])


_ASIAN_PUNCT = str.maketrans({"《": "«", "》": "»", "〈": "«", "〉": "»", "，": ", ", "：": ": ", "！": "!", "？": "?",
                              "（": "(", "）": ")", "「": "«", "」": "»"})
_CHEVRONS = " <>‹›«»"


def _strip_chevrons(line, img: np.ndarray | None = None):
    """Las flechas «<» «>» de los bordes de un botón de menú no son texto: fuera (y la caja empieza en la palabra,
    para no borrar la flecha del botón al pintar la traducción). El OCR a veces las lee como un espacio."""
    t = line.text
    body = t.strip(_CHEVRONS)
    if not body or body == t:
        return line
    lead = len(t) - len(t.lstrip(_CHEVRONS))
    tail = len(t) - len(t.rstrip(_CHEVRONS))
    per = line.w / max(1, len(t))
    x0, x1 = line.x, line.x + line.w
    start = x0 + per * lead
    if lead and img is not None:
        # donde empieza de verdad la palabra: tras el último hueco sin tinta antes de la estimación
        H, W = img.shape[:2]
        ya, yb = max(0, int(line.y)), min(H, int(line.y + line.h))
        a, b = max(0, int(x0)), min(W, int(start + per))
        if yb - ya >= 4 and b - a >= 4:
            g = img[ya:yb, a:b].astype(np.float32)
            g = g.mean(axis=2) if g.ndim == 3 else g
            empty = (np.abs(g - float(np.median(g))) > 40).mean(axis=0) < 0.04
            # el primer hueco ancho tras la flecha (entre letras de una palabra los huecos son estrechos)
            need = max(3, int(0.15 * (yb - ya)))
            run, inked = 0, False
            for i, e in enumerate(empty):
                if not e:
                    if inked and run >= need:
                        start = float(a + i - 1)
                        break
                    inked, run = True, 0
                else:
                    run += 1
    line.x = start
    line.w = max(1.0, x1 - start - per * tail)
    line.text = body
    return line


_LEAD_KEY = re.compile(r"^([A-Z0-9])\s+(\S.*)$")
_TAIL_KEY = re.compile(r"^(.*\S)\s+([A-Z0-9])$")


def _read_key(img: np.ndarray, left: float, right: float, y: float, h: float) -> str:
    """Letra de la tecla del icono ("Q"), o "*" si no se distingue."""
    from .keycaps import key_letter

    iy, ih = _keycap_rows(img, left, right, y, h)
    crop = img[max(0, int(iy)):int(iy + ih), max(0, int(left)):int(right)]
    try:
        return key_letter(crop) or "*"
    except Exception:
        return "*"


def join_inline_icons(img: np.ndarray, lines: list) -> list:
    """«(Ahora, para usar [Q] y recordar…)»: el OCR parte la frase en dos por el icono de la tecla (y cada trozo
    acabaría con su propia letra y tamaño). Se vuelven a unir en una línea con el icono marcado como «[Q]»,
    para traducir la frase entera y dibujar el icono en su sitio dentro de la traducción.

    No se unen botones en fila ("Auto Play [R] History"): solo si lo de antes no es una etiqueta corta o lo de
    después sigue la frase (empieza en minúscula o con puntuación).
    """
    out = sorted(lines, key=lambda l: (round(l.y / max(1.0, l.h)), l.x))
    changed = True
    while changed:
        changed = False
        for a in out:
            for b in out:
                if a is b or b.x <= a.x:
                    continue
                h = max(1.0, min(a.h, b.h))
                if min(a.y + a.h, b.y + b.h) - max(a.y, b.y) < 0.5 * h or max(a.h, b.h) / h > 1.35:
                    continue
                gap = b.x - (a.x + a.w)
                if not -0.3 * h <= gap <= 3.2 * h:
                    continue
                if any(o is not a and o is not b and len(o.text.strip()) > 2 and o.x > a.x and o.x < b.x
                       and min(o.y + o.h, a.y + a.h) - max(o.y, a.y) > 0.5 * h for o in out):
                    continue  # hay otro texto entre medias
                bt = b.text.strip()
                follows = bt[:1].islower() or bt[:1] in ",.;:!?)»”'"
                if is_label(a.text) and not follows:
                    continue  # botones en fila
                if new_sentence(a.text, bt):
                    continue  # opciones en fila ("This show... [A] Look [D] Can I hear…?"), no una frase con su icono
                letter, icon = "*", None
                tiny = next((o for o in out if o is not a and o is not b and len(o.text.strip()) <= 2
                             and o.x >= a.x + a.w - 0.3 * h and o.x + o.w <= b.x + 0.3 * h
                             and min(o.y + o.h, a.y + a.h) - max(o.y, a.y) > 0.4 * h), None)
                a_text, b_text = a.text.strip(), bt
                if gap >= 0.6 * h:
                    found = _find_keycap(img, a.x + a.w, b.x, min(a.y, b.y), max(a.h, b.h))
                    if found is not None:
                        icon = found
                        if tiny is not None and tiny.text.strip().isalnum():
                            letter = tiny.text.strip().upper()
                else:
                    # el OCR metió la letra de la tecla en uno de los trozos ("Q and recall…")
                    m = _LEAD_KEY.match(b_text)
                    if m and m.group(2)[:1].islower():
                        found = _find_keycap(img, b.x - 0.3 * h, b.x + 1.6 * h, b.y, b.h)
                        if found is not None:
                            icon, letter, b_text = found, m.group(1), m.group(2)
                    else:
                        m = _TAIL_KEY.match(a_text)
                        if m and follows:
                            found = _find_keycap(img, a.x + a.w - 1.6 * h, a.x + a.w + 0.3 * h, a.y, a.h)
                            if found is not None:
                                icon, letter, a_text = found, m.group(2), m.group(1)
                if icon is None:
                    continue
                y0, y1 = min(a.y, b.y), max(a.y + a.h, b.y + b.h)
                if letter == "*":
                    letter = _read_key(img, icon[0], icon[1], y0, y1 - y0)
                iy, ih = _keycap_rows(img, icon[0], icon[1], y0, y1 - y0)
                a.icons = list(a.icons) + [(icon[0], iy, icon[1] - icon[0], ih)] + list(b.icons)
                a.highlights = list(a.highlights) + list(b.highlights)
                a.text = f"{a_text} [{letter}] {b_text}"
                x1 = max(a.x + a.w, b.x + b.w)
                a.y, a.w, a.h = y0, x1 - a.x, y1 - y0
                a.confidence = min(a.confidence, b.confidence)
                out = [o for o in out if o is not b and o is not tiny]
                changed = True
                break
            if changed:
                break
    return out


def _punct_blob(img: np.ndarray, x0: float, x1: float, y: float, h: float) -> tuple[str, float] | None:
    """Signo suelto justo después de un icono (", " o "."), que el OCR no suele leer: (signo, dónde acaba)."""
    H, W = img.shape[:2]
    ya, yb = max(0, int(y)), min(H, int(y + h * 1.25))
    a, b = max(0, int(x0)), min(W, int(x1))
    if b - a < 2 or yb - ya < 4:
        return None
    g = img[ya:yb, a:b].astype(np.float32)
    g = g.mean(axis=2) if g.ndim == 3 else g
    ink = np.abs(g - float(np.median(g))) > 60
    cols = np.where(ink.any(axis=0))[0]
    rows = np.where(ink.any(axis=1))[0]
    if cols.size == 0 or cols[-1] - cols[0] > 0.45 * h or rows[0] < 0.45 * h:
        return None  # nada, o algo más grande que un signo (otra palabra), o no está abajo
    tall = rows[-1] - rows[0] + 1
    sign = "," if tall > 1.4 * (cols[-1] - cols[0] + 1) or rows[-1] > 0.95 * h else "."
    return sign, float(a + cols[-1] + 1)


def attach_edge_icons(img: np.ndarray, lines: list) -> list:
    """Iconos de tecla al final de una línea de diálogo ("…we've gathered with [Q],"): se añaden a la frase (con
    el signo que los sigue) para traducirla entera y que el icono no se quede suelto ni se borre sin más."""
    out = list(lines)
    for a in list(out):
        if a not in out:
            continue  # ya se unió a otra línea
        t = a.text.strip()
        if is_label(t) or len(t.split()) < 2:
            continue  # botones ("Options"), no frases
        h = max(1.0, a.h)
        x1 = a.x + a.w
        if any(o is not a and len(o.text.strip()) > 2 and x1 - 0.2 * h <= o.x <= x1 + 2.2 * h
               and min(o.y + o.h, a.y + a.h) - max(o.y, a.y) > 0.5 * h for o in out):
            continue  # sigue otro trozo de frase: eso ya lo une join_inline_icons
        found = _find_keycap(img, x1 + 1, x1 + 2.2 * h, a.y, a.h)
        if found is None:
            continue
        left, right = found
        tiny = [o for o in out if o is not a and len(o.text.strip()) <= 2 and left - 0.2 * h <= o.x <= right + 0.8 * h
                and min(o.y + o.h, a.y + a.h) - max(o.y, a.y) > 0.4 * h]
        letter = next((o.text.strip().upper() for o in tiny if o.text.strip().isalnum() and o.x < right), None) \
            or _read_key(img, left, right, a.y, a.h)
        if letter == "*" and re.search(r"[.!?…][\"'”»)]*$", t):
            continue  # tras una frase ya terminada, un icono sin letra es la flecha de "continuar", no una tecla
        punct = next((o.text.strip() for o in tiny if o.text.strip() and not o.text.strip().isalnum()
                      and o.x >= right - 2), "")
        end = right
        if punct:
            end = max(o.x + o.w for o in tiny if o.text.strip() == punct)
        else:
            blob = _punct_blob(img, right + 1, right + 0.8 * h, a.y, a.h)
            if blob is not None:
                punct, end = blob
        iy, ih = _keycap_rows(img, left, right, a.y, a.h)
        a.icons = list(a.icons) + [(left, iy, right - left, ih)]
        a.text = f"{t} [{letter}]{punct}"
        a.w = max(a.w, end - a.x)
        for o in tiny:
            out.remove(o)
    return out


_MARKER = re.compile(r"\[[A-Za-z0-9*]{1,2}\]")


def _markup(text: str) -> tuple:
    """Marcas de una clave (iconos de tecla y tramos resaltados): dos lecturas con distintas marcas no comparten
    traducción (la de una no llevaría el icono o el color de la otra)."""
    return len(_MARKER.findall(text)), text.count("{")


def plain_text(text: str) -> str:
    """El texto sin las marcas internas: {resaltado} -> resaltado (los iconos «[Q]» se quedan)."""
    return text.replace("{", "").replace("}", "")


def _word_segments(ink_cols: np.ndarray, min_gap: int) -> list[list[int]]:
    """Trozos de tinta separados por huecos de al menos `min_gap` columnas: [inicio, fin)."""
    segs, start, gap = [], None, 0
    for i, on in enumerate(list(ink_cols) + [False] * (min_gap + 1)):
        if on:
            if start is None:
                start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap >= min_gap:
                segs.append([start, i - gap + 1])
                start, gap = None, 0
    return segs


KEY_NAMES = {"space", "spacebar", "enter", "return", "esc", "escape", "tab", "shift", "ctrl", "control", "alt",
             "backspace", "del", "delete", "ins", "insert", "home", "end", "pgup", "pgdn", "pageup", "pagedown",
             "lmb", "rmb", "mmb", "caps", "capslock", "win", "cmd"} | {f"f{i}" for i in range(1, 13)}
_GLUED_KEY = re.compile(r"^(Space|Enter|Tab|Esc|Shift|Ctrl|Alt|Backspace|F1[0-2]|F[1-9])(?=[A-Z][a-z])")
_WASD = re.compile(r"^(?=.*[l1|i])[AWSDawsdlIi1|]{1,5}$")   # el icono de WASD leído como letras ("AlW", "AlsD")
_WASD_PLAIN = {"W", "AW", "Aw", "ASD", "WSD", "WASD", "AWSD"}
_ICON_MIX = re.compile(r"^[A-Z][a-z]?[A-Z][a-z]?$")   # "AlW", "AlSp", "AlS": mayúsculas y minúsculas sin sentido
_REAL_SHORT = {"a", "i", "ok", "no", "go", "up", "on", "tv", "hp", "mp", "sp", "ex", "vs", "pc", "me", "my", "it",
               "is", "be", "do", "we", "us", "to", "of", "in", "or", "an", "so", "id"}


_ICON_DIGIT = re.compile(r"^[-–—/|\\lI]+[0-9][-–—/|\\lI]*$|^[0-9][-–—/|\\]+$")
_COUNTER = re.compile(r"^\W*\d{1,3}\s*/\s*\d{1,3}\W*$")
_LEAD_COUNTER_TXT = re.compile(r"^\W*\d{1,3}\s*/\s*\d{1,3}\W*\s+(?=[A-Z])")


def is_key_name(text: str) -> bool:
    """¿Es solo el nombre de una tecla ("Space", "[Esc]", "Ctrl", "F1")? Eso no se traduce."""
    t = text.strip().strip("[]()<>").strip().lower()
    return t in KEY_NAMES


def _junk_token(tok: str) -> bool:
    """Lo que el OCR lee de un icono de tecla o de ratón en una barra de controles: "AlW", "O", "/", "--", la
    tecla "Space"... (no es una palabra que traducir)."""
    t = tok.strip()
    if not t:
        return True
    if any(c.isdigit() for c in t) and not _ICON_DIGIT.match(t):
        return False   # "Chapter 0", "[6 Years Ago]": los números son parte del texto (salvo "-1-", flechas de icono)
    if len(t) <= 2 and not t.isalnum():
        return True                              # "t-", "/l": trozos de un icono
    if len(t) == 1 and t.islower() and t not in "ai":
        return True                              # "p" suelto (el "Sp" de la tecla Espacio partido)
    if not any(c.isalpha() for c in t) or is_key_name(t):
        return True
    if len(t) <= 4 and (_WASD.match(t) or t in _WASD_PLAIN
                        or (_ICON_MIX.match(t) and any(c.islower() for c in t))):
        return True
    return len(t) <= 2 and t.isupper() and t.lower() not in _REAL_SHORT   # "O", "D": la letra de un icono


def split_columns(img: np.ndarray, line) -> list:
    """Dos cosas una al lado de otra que el OCR leyó como una sola línea: el final de una frase de la web y el
    chat de al lado ("…thanks collect. [World] Cyrus: Talk"), dos paneles de un MMO, columnas de una tabla. Se
    parte donde hay un hueco largo sin letras (o el borde de un panel en medio del hueco)."""
    if line.icons or line.highlights or line.h < 6 or line.w < 10 * line.h or " " not in line.text.strip():
        return [line]
    H, W = img.shape[:2]
    ya, yb = max(0, int(line.y)), min(H, int(line.y + line.h))
    xa, xb = max(0, int(line.x)), min(W, int(line.x + line.w))
    if yb - ya < 6 or xb - xa < 40:
        return [line]
    band = img[ya:yb, xa:xb]
    gray = band.mean(axis=2) if band.ndim == 3 else band.astype(np.float32)
    gx = np.abs(np.diff(gray.astype(np.float32), axis=1))
    ink = (gx > 40).sum(axis=0)
    hh = yb - ya
    edge = ink >= 0.8 * hh                       # raya vertical de arriba abajo: el borde de un panel, no letras
    blank = (ink <= 1) | edge
    gaps, start = [], None
    for i, b in enumerate(list(blank) + [False]):
        if b and start is None:
            start = i
        elif not b and start is not None:
            run = i - start
            if 0 < start and i < len(blank):     # (no en los extremos)
                panel = bool(edge[start:i].any())
                if run >= 2.5 * hh or (panel and run >= 1.0 * hh):
                    gaps.append((start, i))
            start = None
    if not gaps:
        return [line]
    text = line.text.strip()
    cuts, out_parts = [], []
    for a_, b_ in gaps:
        ratio = (a_ + b_) / 2.0 / max(1, xb - xa)
        target = ratio * len(text)
        spaces = [i for i, ch in enumerate(text) if ch == " "]
        best = min(spaces, key=lambda i: abs(i - target))
        if abs(best - target) <= 0.25 * len(text) and best not in cuts:
            cuts.append((best, xa + a_, xa + b_))
    if not cuts:
        return [line]
    cuts.sort()
    prev_i, prev_x = 0, line.x
    for i, gx0, gx1 in cuts:
        out_parts.append((text[prev_i:i].strip(), prev_x, gx0))
        prev_i, prev_x = i + 1, gx1
    out_parts.append((text[prev_i:].strip(), prev_x, line.x + line.w))
    if any(sum(c.isalpha() for c in t) < 2 for t, _, _ in out_parts):
        return [line]
    return [type(line)(t, x0, line.y, max(1.0, x1 - x0), line.h, line.confidence, line.bg, line.fg, [], [],
                       line.skew, line.persp) for t, x0, x1 in out_parts]


def split_hint_row(img: np.ndarray, line) -> list:
    """Barra de controles ("[F1] Controls [WASD] Move Cursor [ratón]/[flechas] Move Camera [Espacio] Check"): el
    OCR la lee como una sola línea con los iconos convertidos en letras sin sentido. Se parte en las acciones
    ("Controls", "Move Cursor", "Move Camera", "Check"), cada una en su sitio, y los iconos se quedan como están
    (ni se traducen ni se tapan). Si la línea no es una barra así, se devuelve tal cual."""
    if line.icons or line.highlights:
        return [line]
    text = _GLUED_KEY.sub(r"\1 ", line.text.strip())
    tokens = text.split()
    # el contador de páginas delante de un botón ("3/12? Skip Page"): va aparte, sin traducir
    lead_counter = len(tokens) >= 2 and bool(_COUNTER.match(tokens[0])) and tokens[1][:1].isupper()
    if len(tokens) < 2 or any(t[-1:] in ".!?…;," for t in tokens[1 if lead_counter else 0:]):
        return [line]
    junk = [_junk_token(t) for t in tokens]
    if lead_counter:
        junk[0] = True
    if not any(junk) or all(junk):
        return [line]
    groups, cur = [], []
    for i, j in enumerate(junk):
        if j:
            if cur:
                groups.append(cur)
            cur = []
        else:
            cur.append(i)
    if cur:
        groups.append(cur)
    if len(groups) < 2 and not any(j and any(c.isalpha() for c in t) for t, j in zip(tokens, junk)) \
            and not lead_counter:
        return [line]   # "HP 120/120": un número al lado, no iconos
    # cada acción: corta (≤ 3 palabras) y empezando en mayúscula; si no, es una frase normal
    if any(len(g) > 3 or not (tokens[g[0]][:1].isupper() or tokens[g[0]].isdigit()) for g in groups):
        return [line]
    # dónde está cada palabra: por los huecos de tinta si cuadran con las palabras; si no, por proporción
    pos = None
    H, W = img.shape[:2]
    ya, yb = max(0, int(line.y)), min(H, int(line.y + line.h))
    xa, xb = max(0, int(line.x)), min(W, int(line.x + line.w))
    if yb - ya >= 6 and xb - xa >= 20:
        band = img[ya:yb, xa:xb, :3].astype(np.float32)
        bg = np.median(band.reshape(-1, 3), axis=0)
        ink = np.linalg.norm(band - bg, axis=2) > 70
        segs = _word_segments(ink.mean(axis=0) > 0.02, max(3, int(0.22 * (yb - ya))))
        if len(segs) == len(tokens):
            pos = [(xa + a, xa + b) for a, b in segs]
    if pos is None:
        total, at, pos = max(1, len(text)), 0, []
        for t in tokens:
            i = text.index(t, at)
            pos.append((line.x + line.w * i / total, line.x + line.w * (i + len(t)) / total))
            at = i + len(t)
    out = []
    for g in groups:
        x0, x1 = pos[g[0]][0], pos[g[-1]][1]
        part = " ".join(tokens[i] for i in g)
        out.append(type(line)(part, x0, line.y, max(1.0, x1 - x0), line.h, line.confidence, line.bg, line.fg,
                              [], [], line.skew, line.persp))
    return out


_FILLER = {"the", "a", "an", "and", "or", "but", "of", "to", "in", "on", "at", "by", "for", "with", "from", "is",
           "am", "are", "was", "were", "be", "been", "will", "would", "can", "could", "do", "does", "did", "it", "its",
           "i", "you", "he", "she", "we", "they", "me", "him", "her", "us", "them", "my", "your", "this", "that",
           "these", "those", "there", "here", "what", "when", "where", "who", "how", "just", "so", "not", "no",
           "yes", "oh", "if", "as", "up", "out", "again", "now", "then", "too", "very", "all", "show", "okay"}


DUP = "\u2063"   # separador invisible: "Story" que sale dos veces en pantalla -> "Story", "Story\u20632"


def _unique_keys(items: list, slots: dict | None = None) -> list:
    """El mismo texto dos veces en pantalla ("Story / Easy / Standard" en dos filas de opciones): cada uno con su
    propia clave, para que el overlay los ponga a los dos (con una sola clave, la traducción saltaba de uno al otro
    y el otro se quedaba en inglés). Cada copia conserva su número aunque en una lectura falte la otra: se le da el
    del sitio donde estaba (`slots` guarda dónde estaba cada una)."""
    groups: dict[str, list] = {}
    for it in items:
        groups.setdefault(it.key, []).append(it)
    for key, group in groups.items():
        if slots is None:
            group.sort(key=lambda i: (i.rect[1], i.rect[0]))
            for n, it in enumerate(group[1:], 2):
                it.key = f"{key}{DUP}{n}"
            continue
        prev = slots.get(key, [])
        if len(group) == 1 and not prev:
            continue
        taken: dict[int, object] = {}
        for it in sorted(group, key=lambda i: (i.rect[1], i.rect[0])):
            best = min((j for j in range(len(prev)) if j not in taken),
                       key=lambda j: abs(prev[j][0] - it.rect[0]) + abs(prev[j][1] - it.rect[1]), default=None)
            if best is not None and abs(prev[best][0] - it.rect[0]) + abs(prev[best][1] - it.rect[1]) \
                    > 3 * max(it.rect[3], 20):
                best = None   # muy lejos de donde estaba cualquiera: es una copia nueva
            if best is None:
                best = len(prev)
                prev.append(tuple(it.rect))
            taken[best] = it
            prev[best] = tuple(it.rect)
            if best:
                it.key = f"{key}{DUP}{best + 1}"
        slots[key] = prev[:6]
    if slots is not None and len(slots) > 300:
        for k in list(slots)[:150]:
            del slots[k]
    return items


_LEAD_SYMBOLS = re.compile(r"(^|\s)[+→←?×*•·>]+(?=\w)")
_PAGE_GLUED = re.compile(r"(\d+/\d+)(?=[?+→×X*]*[A-Za-z])")
_X_MARK = re.compile(r"(^|\s)[^\w\s]?[X×][^\w\s](?=\w)")


def tidy_symbols(text: str) -> str:
    """Símbolos de los iconos que el OCR pega a los botones ("+Expand", "→SkipPage", "12/3?X?SkipPage"): fuera,
    para que el mismo botón se lea siempre igual (si no, cada lectura es "otro" texto sin traducir)."""
    t = _PAGE_GLUED.sub(r"\1 ", text)
    t = _X_MARK.sub(r"\1", t)
    t = _LEAD_SYMBOLS.sub(r"\1", t)
    t = _ICON_LETTER.sub(_drop_icon_letter, t)
    t = _DOUBLE_INITIAL.sub("", t)       # "wWhat" -> "What"
    t = _LEAD_ICON_KEY.sub("", t)        # "D What was the question again...?": la tecla del icono, fuera
    return " ".join(t.split())


_LEAD_ICON_KEY = re.compile(r"^\{?[B-HJ-Z]\}?\s+(?=[A-Z][a-z]+\b.*[.!?…]$)")
_DOUBLE_INITIAL = re.compile(r"(?<![\w])([a-z])(?=(?i:\1)[a-z]{2,})(?=[A-Z])")


_ICON_LETTER = re.compile(r"(^|\s)([A-Z])(?=([A-Z][a-z]{2,})([A-Z][a-z]+)?)")


def _drop_icon_letter(m: re.Match) -> str:
    """"ESkipPage" (la letra del icono de la tecla pegada al botón): fuera la letra, si lo que sigue es una
    palabra corriente o varias pegadas ("SkipPage")."""
    from ..glossary.extract import word_frequency

    word, more = m.group(3), m.group(4)
    f = word_frequency(word.lower())
    if more or (f is not None and f >= 3.5):
        whole = word_frequency((m.group(2) + word).lower())
        if whole is None or whole < 2.0:
            # "AStrange Tale": la "A" es una palabra (se separa); otra letra suelta es la del icono (fuera)
            return m.group(1) + (m.group(2) + " " if m.group(2) in "AI" else "")
    return m.group(0)


ROTATED_MIN = 4.0   # grados: menos que esto se dibuja recto


def is_vertical(line) -> bool:
    """¿Texto en vertical (el lomo de un libro)? Caja mucho más alta que ancha con varias letras: una palabra
    normal es siempre más ancha que alta."""
    letters = sum(c.isalpha() for c in line.text)
    return letters >= 3 and line.h >= 1.8 * line.w and line.h >= 30
_FINISHED = re.compile(r"[.!?…][\"'”»)]*$")


def rotated_size(w: float, h: float, angle: float) -> tuple[float, float] | None:
    """Largo y alto reales de una línea girada `angle` grados cuya caja recta mide w×h (lo que da el OCR)."""
    import math

    a = math.radians(abs(angle))
    c, s = math.cos(a), math.sin(a)
    d = c * c - s * s
    if d < 0.25:    # casi a 45° o más: no se puede saber bien
        return None
    length, thick = (w * c - h * s) / d, (h * c - w * s) / d
    if length <= 0 or thick <= 0:
        return None
    return float(length), float(thick)


def _strip_word(tok: str) -> str:
    return tok.strip(".,;:!?…'\"“”«»()[]{}《》").lower()


def mark_highlights(img: np.ndarray, line):
    """Palabras de otro color en una frase ("…the information we've gathered…", con "information" en naranja):
    se marcan entre {llaves} y se guarda su color, para que la traducción (DeepL conserva las marcas) las
    pinte igual. Si no se puede saber qué palabra es cuál, la frase se deja como estaba."""
    tokens = line.text.split()
    words = [i for i, t in enumerate(tokens) if not _MARKER.fullmatch(t.rstrip(",.;:!?"))]
    if len(words) < 3 or "{" in line.text:
        return line
    H, W = img.shape[:2]
    ya, yb = max(0, int(line.y)), min(H, int(line.y + line.h))
    xa, xb = max(0, int(line.x)), min(W, int(line.x + line.w))
    if yb - ya < 6 or xb - xa < 20:
        return line
    band = img[ya:yb, xa:xb, :3].astype(np.float32)
    bg = np.median(band.reshape(-1, 3), axis=0)
    ink = np.linalg.norm(band - bg, axis=2) > 70
    for ix, iy, iw, ih in line.icons:   # los iconos de tecla no son palabras
        ink[:, max(0, int(ix) - xa - 1):max(0, int(ix + iw) - xa + 1)] = False
    h = yb - ya
    segs = _word_segments(ink.mean(axis=0) > 0.02, max(3, int(0.17 * h)))
    # signos sueltos (la coma tras un icono): no son palabras
    segs = [s for s in segs if s[1] - s[0] >= 0.3 * h or ink[: int(0.5 * h), s[0]:s[1]].any()]
    while len(segs) > len(words):   # una palabra partida (letras muy separadas): se unen los huecos más estrechos
        k = min(range(len(segs) - 1), key=lambda i: segs[i + 1][0] - segs[i][1])
        segs[k:k + 2] = [[segs[k][0], segs[k + 1][1]]]
    if len(segs) != len(words):
        return line
    colors, even = [], []
    for s0, s1 in segs:
        px = band[:, s0:s1][ink[:, s0:s1]]
        c = np.median(px, axis=0) if px.size else bg
        colors.append(c)
        # una palabra de color de verdad es de un color uniforme; el fondo que se cuela (texto sobre un fondo
        # animado o semitransparente) da una mezcla
        even.append(bool(px.size) and float((np.linalg.norm(px - c, axis=1) < 45).mean()) >= 0.4)
    allpx = band[ink]
    if allpx.size == 0:
        return line
    main = np.median(allpx, axis=0)
    hot = [float(np.linalg.norm(c - main)) > 70 and e for c, e in zip(colors, even)]
    # tramos resaltados formados solo por palabras de relleno ("{and}", "{the}", "{you can}"): ruido del fondo
    run: list[int] = []
    for k in range(len(hot) + 1):
        if k < len(hot) and hot[k]:
            run.append(k)
            continue
        if run and all(_strip_word(tokens[words[r]]) in _FILLER for r in run):
            for r in run:
                hot[r] = False
        run = []
    if not any(hot) or all(hot):
        return line
    out, spans, open_c = [], [], None
    by_token = dict(zip(words, zip(hot, colors)))
    for i, tok in enumerate(tokens):
        h_c = by_token.get(i)
        if h_c is not None and h_c[0]:
            if open_c is None or float(np.linalg.norm(h_c[1] - open_c)) > 50:
                if open_c is not None:
                    out[-1] += "}"
                tok, open_c = "{" + tok, h_c[1]
                spans.append(tuple(int(v) for v in h_c[1][::-1]))   # BGR -> RGB
        elif open_c is not None:
            out[-1] += "}"
            open_c = None
        out.append(tok)
    if open_c is not None:
        out[-1] += "}"
    # la puntuación pegada a una palabra resaltada queda fuera de la marca: "{information,}" -> "{information},"
    text = re.sub(r"([,.;:!?…]+)\}", r"}\1", " ".join(out))
    line.text = text
    line.highlights = list(line.highlights) + spans
    return line


def _plate_still_valid(plate: np.ndarray, prect: tuple, frame: Frame, alpha: np.ndarray | None = None) -> bool:
    """¿Sigue valiendo el fondo limpio que se sacó antes?

    - El fondo tiene que seguir igual: en los menús el botón cambia al seleccionarlo, se ilumina o termina de
      aparecer con un fundido; si no se vuelve a sacar, se vería un recuadro con el fondo de antes.
    - Y las letras del juego tienen que seguir donde se borraron (`alpha`): si han aparecido letras nuevas o se
      han movido (texto que entra animándose), con el fondo de antes quedarían trocitos de las letras sin tapar.
    """
    x, y = prect[0] - frame.left, prect[1] - frame.top
    h, w = plate.shape[:2]
    H, W = frame.image.shape[:2]
    if x < 0 or y < 0 or x + w > W or y + h > H:
        return False
    cur = frame.image[y:y + h, x:x + w, :3]
    # la mediana ignora las letras (son minoría); si el resto ha cambiado, el fondo ya es otro
    diff = np.abs(cur[::2, ::2].astype(np.int16) - plate[::2, ::2].astype(np.int16)).max(axis=2)
    if float(np.median(diff)) > 6.0:
        return False
    if alpha is not None and alpha.shape[:2] == plate.shape[:2]:
        outside = alpha[::2, ::2] < 40          # lo que no se borró
        ink = (diff > 45) & outside             # ... pero ahora tiene "tinta" (letras que no estaban ahí)
        if int(ink.sum()) > max(6, int(0.002 * ink.size)):
            return False
    return True


def _rect_overlap(a, b) -> float:
    """Parte del rectángulo más pequeño que queda dentro del otro."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    iw = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    ih = max(0, min(ay + ah, by + bh) - max(ay, by))
    small = min(aw * ah, bw * bh)
    return iw * ih / small if small > 0 else 0.0


def _covered(rect, area) -> float:
    """Qué parte de `rect` queda dentro de `area` (0-1)."""
    x, y, w, h = rect
    ax, ay, aw, ah = area
    iw, ih = min(x + w, ax + aw) - max(x, ax), min(y + h, ay + ah) - max(y, ay)
    return iw * ih / float(max(1, w * h)) if iw > 0 and ih > 0 else 0.0


def _style_from(d: dict) -> "TextStyle":
    """Estilo guardado (memoria de cinemáticas) -> TextStyle."""
    st = TextStyle(tuple(d.get("bg", (0, 0, 0))), tuple(d.get("fg", (255, 255, 255))), float(d.get("line_h", 30)),
                   int(d.get("lines", 1)), str(d.get("sig", "")))
    st.highlights = [tuple(c) for c in d.get("highlights", [])]
    return st


def changed_amount(prev: np.ndarray, cur: np.ndarray, cell: int = 16) -> float:
    """Cuánto ha cambiado la imagen, en la escala de `change_threshold` (1,5 por defecto = cambió).

    Devuelve el máximo entre la diferencia media global y la de la zona que más cambió (escalada /4):
    una zona de 16x16 px de la miniatura (~1/20 del ancho) con texto nuevo supera el umbral; el ruido
    de compresión o un parpadeo de un píxel, no.
    """
    diff = np.abs(cur.astype(np.int16) - prev.astype(np.int16)).astype(np.float32)
    h, w = diff.shape[:2]
    hc, wc = max(1, h // cell), max(1, w // cell)
    cells = diff[: hc * cell, : wc * cell].reshape(hc, cell, wc, cell).mean(axis=(1, 3)) \
        if h >= cell and w >= cell else diff.mean(keepdims=True)
    return max(float(diff.mean()), float(cells.max()) / 4.0)


def cv2_encode(img: np.ndarray) -> np.ndarray:
    import cv2

    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])[1]


def _decode_small(jpg, scale: float) -> tuple:
    """Imagen guardada y la misma en grises y reducida (como los recortes de las cinemáticas)."""
    import cv2

    img = cv2.imdecode(jpg, cv2.IMREAD_COLOR)
    if img is None:
        return None, None
    return img, cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def _ink(strip: np.ndarray) -> np.ndarray:
    """Dónde hay letras: puntos que destacan mucho de lo que tienen alrededor."""
    import cv2

    return cv2.absdiff(strip, cv2.medianBlur(strip, 15)) > 45


def _shifted_style(st, dy: int):
    """El estilo de un texto que se ha desplazado dy px: lo que lleva posición en pantalla, también."""
    if st is None:
        return None
    from dataclasses import replace as _rep

    def mv(r):
        return (r[0], r[1] + dy) + tuple(r[2:]) if r else r

    return _rep(st, icon_rect=mv(st.icon_rect), inline_rects=[mv(r) for r in st.inline_rects],
                plate=None, plate_rect=(), plate_anchor=())


class TranslationPipeline:
    def __init__(self, grabber: Grabber, ocr: OcrEngine, service: TranslationService, cfg: TranslationConfig):
        self.grabber = grabber
        self.ocr = ocr
        self.service = service
        self.cfg = cfg
        self.cjk = cfg.source_lang in CJK_LANGS
        self.filter_own_output = False   # se activa si el overlay no puede excluirse de la captura
        self._last_small: np.ndarray | None = None   # miniatura de la imagen de la ÚLTIMA LECTURA (OCR)
        self._last_ocr = 0.0                         # cuándo se hizo la última lectura
        self._last_items: list[TranslatedItem] = []
        self._seen: dict[str, int] = {}          # clave -> pasadas consecutivas vista
        self._translations: dict[str, str] = {}  # memoria de la sesión
        self._retry_after = 0.0
        self._backoff = 0.0
        self._error = ""
        # Devuelve rectángulos físicos que tapar antes del OCR (las ventanas de la propia app)
        self.mask_provider: Callable[[], list[tuple[int, int, int, int]]] | None = None
        self.glossary = service.glossary
        self._glossary_version = self.glossary.version if self.glossary else 0
        self._observed: set[str] = set()         # textos ya analizados por el glosario
        self._cooldown: dict[str, float] = {}    # textos que el traductor devolvió vacíos: no insistir
        self._live: dict[str, str] = {}          # traducciones provisionales de texto a medio escribir
        self.live_note = ""                      # motivo si la traducción en directo no está disponible
        # Devuelve False cuando el juego no está en primer plano (se pausa y se ocultan las traducciones)
        self.active_provider: Callable[[], bool] | None = None
        self.font_samples = True                 # enviar muestras para imitar la letra del juego
        self.make_plates = False                 # reconstruir el fondo de detrás del texto (modo "encima")
        self.game_title: GameTitle | None = None  # el logotipo/título del juego no se traduce
        self.speech = False                      # anotar diálogos, personaje y bocas (lectura en voz alta)
        self.community = None                    # CommunityUploader: comparte lo traducido (si el jugador quiere)
        self.track_templates = False             # sacar la "foto" de cada texto para el rastreador
        self.cutscenes = None                    # CutsceneMemory: frases de cinemáticas ya vistas
        self.input_watch = None                  # InputWatcher: ¿ha pulsado el jugador algo?
        self.recorder_grabber = None             # () -> Grabber propio para grabar las cinemáticas imagen a imagen
        self._recorder: threading.Thread | None = None
        self._rec_stop = threading.Event()
        self._cine_hits: dict = {}
        self._offline_job: dict | None = None     # cinemática que se está repasando
        self._offline_at = 0.0
        self._last_change_t = 0.0
        self._dialog_seen: list[tuple] = []         # (dónde, cuándo) de las últimas frases de diálogo
        self._line_sizes: dict[str, tuple] = {}     # frase del cuadro de diálogo -> (x, y, alto de letra leído)
        self._anim: np.ndarray | None = None        # dónde parpadea algo que no es texto (a mitad de tamaño)
        self._dlg: dict | None = None               # cuadro de diálogo que se está vigilando (texto que pasa solo)
        self._early: dict[str, float] = {}          # frases que parecen terminadas -> cuándo se pidió su traducción
        self._frame_top = 0
        self._recheck = False                       # hay que volver a leer antes de dar una frase por terminada
        self._dialog_boxes: list[tuple] = []        # dónde han salido frases de diálogo (el cuadro de diálogo)
        from .notifications import ToastRegions

        self._toasts = ToastRegions()             # avisos de Steam & co. (zonas que se ignoran un rato)
        self._first_t: dict[str, float] = {}      # frase -> cuándo se vio por primera vez
        self._grow_t: dict[str, float] = {}       # frase -> cuándo creció por última vez (texto que se escribe)
        self._live_at: dict[str, float] = {}     # principio de frase -> cuándo se tradujo en directo
        self._dense_until = 0.0                   # hasta cuándo se lee a resolución completa (mucho texto pequeño)
        # Lectura por zonas: lo leído la última vez (con su posición) para releer solo lo que ha cambiado
        self._last_read: list | None = None
        self._read_shape: tuple | None = None
        self._last_full = 0.0                     # cuándo se leyó la pantalla entera por última vez
        self._full_secs = 0.0                     # lo que tardó (con mucho texto, segundos)
        self._full_scale = 1.0                    # a qué escala se leyó (las zonas se leen igual: mismo resultado)
        self.partial_reads = 0                    # (estadística) lecturas por zonas
        self._band_i = 0                          # qué tercio de la pantalla toca releer (relectura de seguridad)
        self.scroll_reads = 0                     # (estadística) lecturas en las que se reconoció un desplazamiento
        self._last_gray: np.ndarray | None = None  # la imagen leída (gris, tamaño real): para ver si se desplazó
        self._style_memo: dict[str, tuple] = {}   # clave -> (firma, letra, fondo, alto) de la primera lectura
        self._overlay_in_capture = 0.0            # cuándo se vio por última vez nuestra traducción en la captura
        self._drawn_at: dict[str, float] = {}     # clave -> desde cuándo está puesta su traducción
        self._drawn_boxes: dict[str, tuple] = {}  # clave -> (dónde se dibujó, al lado?, última vez)
        self._read_at: dict[str, float] = {}      # clave -> última vez que el OCR leyó la frase original
        self._dropped: list[str] = []             # traducciones que el overlay tiene que quitar ya
        self._press_seen = 0.0                    # última pulsación por la que ya se volvió a leer
        self._cine_prev: set = set()
        self._cine_since = 0.0
        self._mark_memo: dict[str, dict] = {}     # texto sin marcas -> versión elegida y veces leída cada una
        self._memory = None                      # LineMemory: frases de este juego vistas otras veces
        self._recalled: dict[str, tuple[str, float]] = {}  # trozo a medio escribir -> (traducción, progreso)
        self._mouths = None
        self._roots = None
        self._plates: dict[str, tuple] = {}      # clave -> (rect, plate, plate_rect, busy)
        self._sampled: dict[str, int] = {}       # estilo -> muestras enviadas
        self._icon_memo: dict[str, tuple] = {}   # botón -> dónde estaba su icono de tecla (relativo a la caja)
        self._recent: dict[str, tuple] = {}      # clave -> (rect, líneas, cuándo): para reconocer texto que se mueve
        self._templates: dict[str, np.ndarray] = {}
        self.debug = None                        # DebugRecorder: grabación de depuración (botón de la ventana)
        self._late: dict[str, tuple] = {}         # frase que se fue sin traducir -> (personaje, cuándo se fue)
        self._dbg_skip: list[tuple] = []         # (texto, rect, motivo) descartado en esta lectura
        self._dbg_events: list[tuple] = []       # cosas raras detectadas aún sin apuntar
        self._dup_slots: dict[str, list] = {}     # texto repetido en pantalla -> dónde estaba cada copia
        self._dbg_state = {"first": {}, "shown": {}, "gone": {}}

    # --------------------------------------------------------------- helpers
    CELL = 16  # tamaño de las zonas (en la miniatura de 320 px) para detectar cambios pequeños

    def _frame_changed(self, frame: Frame) -> bool:
        """¿Ha cambiado algo desde la última LECTURA?

        Se compara con la imagen que se leyó la última vez (no con la del paso anterior): así los cambios
        lentos (fundidos, texto que se escribe letra a letra) se acumulan y acaban detectándose. Y se mira
        zona a zona: una línea de diálogo nueva apenas cambia la media de toda la pantalla, pero cambia
        mucho la zona donde está.
        """
        small = _small_gray(frame.image)
        prev = self._last_small
        self._pending_small = small
        if prev is None or prev.shape != small.shape:
            return True
        return changed_amount(prev, small, self.CELL) >= self.cfg.change_threshold

    SELF_SEEN_HOLD = 20.0   # s que se sigue dando por hecho que la captura ve nuestra traducción tras verla

    def _sees_self(self, now: float) -> bool:
        """¿Puede la captura estar viendo nuestras propias traducciones?"""
        return self.filter_own_output or now - self._overlay_in_capture < self.SELF_SEEN_HOLD

    DRAWN_LINGER = 1.5   # s que el overlay puede seguir enseñando una traducción que ya no se manda (se desvanece)

    def _drawn_regions(self, now: float) -> list[tuple]:
        """Dónde está (o acaba de estar) dibujada nuestra traducción, si la captura puede verla (si no, vacío: lo que
        se captura es siempre el juego). Ahí la imagen enseña nuestro español, no el texto original: no vale para
        grabar."""
        if not self._sees_self(now):
            return []
        return [box for box, _aside, t in list(self._drawn_boxes.values()) if now - t < self.DRAWN_LINGER]

    def _place_aside(self, items: list, frame: Frame, now: float) -> None:
        """Cinemática grabándose (las frases pasan solas) con una captura que ve nuestra traducción: si la pusiéramos
        encima, taparía el inglés que se está grabando (y la frase siguiente, que sale debajo, no se vería). Manda el
        texto del juego: la traducción se pone justo encima (o debajo) del original, sin taparlo. La próxima vez que
        pase la cinemática ya se pone encima, entera y sin esperar al inglés."""
        for it in items:
            it.aside = None
        if self.cutscenes is None or not self._sees_self(now):
            return
        from ..fan.pack import normalize_key

        auto = self.cutscenes.auto_running()
        unattended = self._unattended(now)
        top, bottom = frame.top, frame.top + frame.image.shape[0]
        taken = [it.rect for it in items]
        for it in items:
            if (not it.translation or it.translation == it.key or it.instant or it.stuck
                    or not (it.role == "dialogue" or is_dialogue(it.key, it.style.lines if it.style else 1))):
                continue
            # solo frases de cinemática: las que están pasando solas o la que se ha escrito sola, letra a letra, sin
            # pulsar nada (un aviso o un menú quieto no se escribe solo: ahí la traducción va encima, como siempre)
            typed = unattended and normalize_key(_MARKER.sub(" ", plain_text(it.key))) in self._grow_t
            if not (auto or typed):
                continue
            x, y, w, h = it.rect
            gap = max(6, int(h) // 4)
            above, below = (x, y - h - gap, w, h), (x, y + h + gap, w, h)
            ok = [r for r in (above, below) if r[1] >= top + 2 and r[1] + r[3] <= bottom - 2]
            free = [r for r in ok if not any(_rect_overlap(r, o) > 0.2 for o in taken)]
            spot = (free or ok or [None])[0]
            if spot is not None:
                it.aside = spot
                taken.append(spot)

    def _is_own_output(self, text: str) -> bool:
        """¿Es una traducción nuestra que el OCR ha leído en pantalla? (exacta o casi: el OCR cambia letras)"""
        text = _MARKER.sub(" ", plain_text(text)).strip()
        own = {_MARKER.sub(" ", plain_text(v)).strip() for k, v in self._translations.items() if v != k}
        if text in own:
            return True
        on_screen = [_MARKER.sub(" ", plain_text(it.translation)).strip() for it in self._last_items
                     if it.translation and it.translation != it.key]
        for tr in on_screen:
            if abs(len(tr) - len(text)) <= max(3, len(tr) // 5) and SequenceMatcher(None, tr, text).ratio() >= 0.85:
                # casi igual a una traducción que hay en pantalla, y en español (no una frase del juego parecida)
                return self.filter_own_output or already_in(text, self.cfg.target_lang, self.cfg.source_lang)
        return False

    def _is_scenery(self, text: str, par, rect, icon_box) -> bool:
        """¿Es texto del escenario (un cartel, un rótulo pintado en el fondo, una imagen) y no de la interfaz?

        Se suman pistas: letras de otra escritura (japonés en un juego en inglés), palabras que no son del idioma
        del juego, caja torcida o en perspectiva, lectura muy dudosa del OCR. Lo que es claramente interfaz no
        cuenta como escenario: las frases de diálogo, los botones con icono de tecla y lo que está en el cuadro de
        diálogo o justo encima (la placa del nombre)."""
        src = self.cfg.source_lang
        if foreign_script(text, src):
            return True
        if is_dialogue(text, len(par.lines)) or icon_box is not None or "[" in text:
            return False
        if self._near_dialog(rect):
            return False
        score = 0.0
        ratio = unknown_ratio(plain_text(text), src)
        if ratio is not None and ratio >= 0.5:
            score += 1.5
        w, h = rect[2], max(1, rect[3] / max(1, len(par.lines)))
        skew = max((abs(ln.skew) for ln in par.lines), default=0.0)
        persp = max((ln.persp for ln in par.lines), default=0.0)
        if w >= 4 * h and skew >= 2.5:
            score += 1.0
        if persp >= 0.12:
            score += 1.0
        if par.confidence < 0.6:
            score += 0.5
        return score >= 1.5

    def _near_dialog(self, rect) -> bool:
        """¿Está en el cuadro de diálogo (o justo encima, donde va el nombre de quien habla)?"""
        x, y, w, h = rect
        for bx, by, bw, bh in self._dialog_boxes:
            if x + w < bx - 0.1 * bw or x > bx + bw * 1.1:
                continue
            if by - 3.0 * h <= y <= by + bh:
                return True
        return False

    def _drop_notifications(self, detected: list, frame: Frame) -> list:
        """Avisos de Steam, Discord, Xbox… que salen dentro de la imagen del juego: no son del juego. Se quitan
        (con todo su recuadro: avatar, nombre del amigo, juego) y esa zona se tapa unos segundos."""
        from .notifications import HOLD, is_notification, toast_box

        now = time.monotonic()
        fr = (frame.left, frame.top, frame.image.shape[1], frame.image.shape[0])
        found = False
        for text, rect, _st in detected:
            if is_notification(text, rect, fr):
                self._toasts.add(toast_box(rect, fr), now + HOLD)
                found = True
        if found:
            log.info("Aviso de Steam/Discord/… en pantalla: se ignora")
        if not self._toasts.zones:
            return detected
        zones = self._toasts.active(now)
        out = []
        for d in detected:
            if self._toasts.covers(d[1], now):
                continue
            touched = any(_rect_overlap(z, d[1]) > 0 for z in zones)
            if touched:
                # el aviso tapa parte de este texto (una frase del cuadro de diálogo): se lee cortada, pero es la
                # misma de antes; se sigue usando la lectura entera (si no, se "traduciría" otra frase)
                k = normalize(d[0])
                prev = next((it for it in self._last_items if _rect_overlap(it.rect, d[1]) > 0.5
                             and (it.key.startswith(k[: max(8, int(len(k) * 0.6))])
                                  or SequenceMatcher(None, it.key, k).ratio() >= 0.6)), None)
                if prev is not None:
                    d = (prev.key, prev.rect, prev.style)
            out.append(d)
        return out

    def _mask_toasts(self, frame: Frame) -> None:
        zones = self._toasts.active(time.monotonic())
        if not zones:
            return
        if not frame.image.flags.writeable:
            frame.image = frame.image.copy()
        H, W = frame.image.shape[:2]
        for x, y, w, h in zones:
            x0, y0 = max(0, x - frame.left), max(0, y - frame.top)
            x1, y1 = min(W, x + w - frame.left), min(H, y + h - frame.top)
            if x1 > x0 and y1 > y0:
                frame.image[y0:y1, x0:x1] = 0

    def _mask_aside(self, frame: Frame) -> None:
        """La traducción que se puso al lado del original (cinemática grabándose con una captura que nos ve) se
        tapa en la imagen antes de leerla: si no, el OCR la juntaría con la frase del juego de debajo en un solo
        párrafo ("La noche del… The night of…") y no se grabaría bien ninguna de las dos."""
        now = time.monotonic()
        boxes = [box for box, aside, t in list(self._drawn_boxes.values()) if aside and now - t < self.DRAWN_LINGER]
        if not boxes:
            return
        if not frame.image.flags.writeable:
            frame.image = frame.image.copy()
        H, W = frame.image.shape[:2]
        for x, y, w, h in boxes:
            x0, y0 = max(0, x - frame.left), max(0, y - frame.top)
            x1, y1 = min(W, x + w - frame.left), min(H, y + h - frame.top)
            if x1 > x0 and y1 > y0:
                frame.image[y0:y1, x0:x1] = 0

    def _drop_own_output(self, detected: list) -> list:
        """La captura está viendo nuestras propias traducciones (pasa con algunos juegos y modos de pantalla
        completa, o con «Mostrar en streams»). Lo que se lee en español es nuestro: no se vuelve a traducir (si
        no, se "traduciría" una y otra vez, cada vez distinto y con otra letra). La frase original sigue debajo, así
        que su traducción se queda puesta como estaba... pero no a ciegas para siempre: como debajo no se ve nada,
        nuestra traducción se mantendría sola (la captura la ve, la app cree que la frase sigue, la vuelve a poner).
        Se quita (y se mira qué hay debajo) si el jugador ha pulsado algo desde que se puso, si era una frase de
        cinemática que ya terminó o si lleva OWN_KEEP s sin verse la frase original."""
        now = time.monotonic()
        drawn = [it for it in self._last_items if it.translation and it.translation != it.key]
        own = [d for d in detected if self._is_own_output(d[0])
               or (any(_rect_overlap(it.rect, d[1]) > 0.4 for it in drawn)
                   and already_in(plain_text(d[0]), self.cfg.target_lang, self.cfg.source_lang))]
        for d in detected:
            if d not in own:
                self._read_at[normalize(d[0])] = now   # el texto del juego, visto de verdad
        if len(self._read_at) > 600:
            self._read_at = {k: t for k, t in self._read_at.items() if now - t < 60}
        if not own:
            return detected
        self._overlay_in_capture = now
        out = [d for d in detected if d not in own]
        have = {normalize(d[0]) for d in out}
        watch = self.input_watch
        for it in self._last_items:
            if it.key in have or not any(_rect_overlap(it.rect, d[1]) > 0.4 for d in own):
                continue
            seen = max(self._read_at.get(it.key, 0.0), self._drawn_at.get(it.key, now))
            if it.instant and it.key not in (self._cine_hits or {}):
                pass   # frase de cinemática que ya ha terminado (lo que se lee ahí es solo nuestro español)
            elif (watch is not None and getattr(watch, "available", False)
                    and watch.pressed_since(self._drawn_at.get(it.key, now))):
                pass   # el jugador ha pulsado desde que se puso: debajo puede haber ya otra frase
            elif now - seen > OWN_KEEP:
                pass   # hace mucho que no se ve la frase original: ya no se sabe si sigue ahí
            else:
                out.append((it.key, it.rect, it.style))
                have.add(it.key)
                continue
            # Se quita YA (el overlay no esperaría: la imagen, tapada por nuestra traducción, parece quieta) y se
            # vuelve a leer: si la frase sigue siendo la misma, su traducción vuelve al instante (de la caché)
            self._dropped.append(it.key)
            self._last_small = None
        return out

    def _take_dropped(self) -> list[str]:
        out, self._dropped = self._dropped, []
        return list(dict.fromkeys(out))

    def _watch_dialog(self, frame: Frame, now: float) -> bool:
        """Texto que pasa solo: vigila las letras del cuadro de diálogo (sin OCR, casi no cuesta). Devuelve True cuando
        hay letras sin leer y han dejado de salir: es el momento de leer, con la frase completa. Sin esto, según la
        «Sensibilidad a cambios», unas letras más no se notaban y se tardaba más de un segundo en leerla entera."""
        import cv2

        self._dialog_seen = [(b, t) for b, t in self._dialog_seen if now - t < 60.0]
        h, w = frame.image.shape[:2]
        # En un diálogo que avanza el jugador también se vigila (para no traducir media frase), hasta 60 s después del último
        talking = getattr(self.service, "defer_fast", False) and bool(self._dialog_seen)
        if not self._dialog_seen or not (talking or self._unattended(now)) or self._sees_self(now):
            self._dlg = None
            return False
        d = self._dlg
        y0, y1 = min(b[1] for b, _ in self._dialog_seen) - frame.top, max(b[1] + b[3] for b, _ in self._dialog_seen) - frame.top
        if d is None or d["size"] != (w, h) or y0 < d["band"][0] or y1 > d["band"][1]:
            line = max(20, min(b[3] for b, _ in self._dialog_seen))
            band = (max(0, int(y0 - line)) & ~1, min(h, int(y1 + 1.5 * line)) & ~1)
            if band[1] - band[0] > 0.5 * h or band[1] - band[0] < 16:
                self._dlg = None
                return False
            d = self._dlg = {"size": (w, h), "band": band, "ink": None, "read": None, "t": now}
        y0, y1 = d["band"]
        gray = cv2.cvtColor(np.ascontiguousarray(frame.image[y0:y1, :, :3]), cv2.COLOR_BGR2GRAY)
        ink = _ink(cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))
        ink &= ~self._blinking(d, ink, (h // 2 + 1, ink.shape[1]), now)
        if d["ink"] is None or np.count_nonzero(ink ^ d["ink"]) > 12:
            d["t"] = now
        d["ink"], d["seen"] = ink, now
        unread = d["read"] is None or np.count_nonzero(ink ^ d["read"]) > 12
        return unread and (now - d["t"] >= INK_READ or self._line_gone(d, frame))

    def _blinking(self, d: dict, ink: np.ndarray, size: tuple, now: float) -> np.ndarray:
        """Lo pequeño que parpadea o se mueve sin parar en el cuadro de diálogo (la flecha de «sigue»). No son letras:
        si contara, parecería que la frase nunca acaba de escribirse. Se recuerda dónde está mientras dure la partida."""
        import cv2

        if self._anim is None or self._anim.shape != size:
            self._anim = np.zeros(size, bool)
        top = d["band"][0] // 2
        anim = self._anim[top:top + ink.shape[0]]
        if d.get("raw") is None:
            d["raw"], d["off"], d["on"] = ink.copy(), np.full(ink.shape, -99.0), np.full(ink.shape, -99.0)
            return anim
        raw, off, on = d["raw"], d["off"], d["on"]
        back = ink & ~raw & (now - off < BLINK_EVERY)      # se había apagado hace nada y vuelve a encenderse
        twice = back & (now - on < BLINK_EVERY)            # ... y no es la primera vez: una frase nueva no hace eso
        off[raw & ~ink] = now
        on[back] = now
        d["raw"] = ink.copy()
        if np.count_nonzero(twice) >= 4:
            line = max(10, min((b[3] for b, _ in self._dialog_seen), default=40)) / 2
            near = cv2.dilate((now - on < BLINK_EVERY).astype(np.uint8), np.ones((7, 7), np.uint8))
            _, labels, stats, _ = cv2.connectedComponentsWithStats(near)
            for i in np.unique(labels[twice]):
                if i and stats[i][2] <= 2.5 * line and stats[i][3] <= 2.5 * line:
                    anim |= labels == i
            for k in ("ink", "read"):
                if d[k] is not None:
                    d[k] = d[k] & ~anim
        return anim

    def _line_gone(self, d: dict, frame: Frame) -> bool:
        """¿Ha desaparecido la frase que se está traduciendo? Hay que leer ya: si se esperase a que la siguiente acabe
        de escribirse, la traducción de la anterior se quedaría encima."""
        if d["read"] is None:
            return False
        for it in self._last_items:
            if not it.translation or it.translation == it.key or not self._near_dialog(it.rect):
                continue
            x, y, w, h = it.rect
            y0, x0 = max(0, int(y - frame.top - d["band"][0]) // 2), max(0, int(x - frame.left) // 2)
            area = np.s_[y0:y0 + max(1, int(h) // 2), x0:x0 + max(1, int(w) // 2)]
            was = d["read"][area]
            n = np.count_nonzero(was)
            if n >= 30 and np.count_nonzero(was & ~d["ink"][area]) > 0.6 * n:
                return True
        return False

    def _note_dialog(self, rect, now: float) -> None:
        rect = tuple(int(v) for v in rect[:4])
        self._dialog_seen = [(b, t) for b, t in self._dialog_seen if b != rect][-7:] + [(rect, now)]

    @property
    def watching_dialog(self) -> bool:
        """¿Se están vigilando las letras de una frase que pasa sola? (hay que mirar a menudo)"""
        return self._dlg is not None and (time.monotonic() - self._dlg["t"] < 2.0 or self._unattended(time.monotonic()))

    def _dialog_quiet(self, rect, now: float) -> float | None:
        """s que lleva sin cambiar el cuadro de diálogo, si esta frase está en él y se ha leído tal como está ahora."""
        d = self._dlg
        if d is None or d["ink"] is None or d["read"] is None or not (
                d["band"][0] <= rect[1] - self._frame_top and rect[1] + rect[3] - self._frame_top <= d["band"][1]):
            return None
        return now - d["t"] if np.count_nonzero(d["ink"] ^ d["read"]) <= 12 else 0.0

    def _track_growth(self, keys: list[str], detected, now: float) -> set[str]:
        """Frases que se están escribiendo ("Anoche me" → "Anoche me fui a" → "Anoche me fui a dormir"): mientras
        sigan creciendo no se traducen (cada trozo sería otra traducción y se vería cambiar sin parar). Una frase
        que creció se da por terminada cuando lleva GROW_QUIET s sin crecer; una que acaba de salir, cuando lleva
        NEW_QUIET s (aún podría seguir escribiéndose). Solo con el texto que pasa solo (cinemáticas): en un diálogo
        normal el jugador avanza cuando quiere y la traducción no espera."""
        from ..fan.pack import normalize_key

        unattended = self._unattended(now)
        prev = getattr(self, "_grow_prev", [])
        out: set[str] = set()
        cur = []
        for k, (_, rect, _st) in zip(keys, detected):
            nk = normalize_key(_MARKER.sub(" ", plain_text(k)))
            self._first_t.setdefault(nk, now)
            for pk, prect in prev:
                if pk == nk or _rect_overlap(prect, rect) < 0.3:
                    continue
                if len(nk) > len(pk) and nk.startswith(pk[: max(1, len(pk) - 2)]):
                    self._grow_t[nk] = now   # es la de antes con más letras
                    break
            if unattended:
                since = max(self._first_t[nk] + NEW_QUIET, self._grow_t.get(nk, -99.0) + GROW_QUIET)
                quiet = self._dialog_quiet(rect, now)
                ended = bool(_FINISHED.search(plain_text(k)))
                if quiet is not None and quiet >= (INK_DONE if ended else GROW_QUIET):
                    pass   # no salen más letras: terminada
                elif now >= since and self._last_ocr >= since - 0.05:
                    pass   # leída otra vez al cabo de un rato y sigue igual (con un fondo que se mueve, las letras no
                    #        se pueden vigilar)
                else:
                    out.add(k)
                    if quiet is None and now >= since:
                        self._recheck = True   # quizá ha crecido y no se ha notado: se lee antes de darla por buena
                    if quiet is not None and ended and quiet >= INK_READ:
                        self._early.setdefault(k, 0.0)   # parece terminada: se va pidiendo ya
                if self._grow_t.get(nk) == now:   # se está escribiendo: aquí está el cuadro de diálogo
                    self._note_dialog(rect, now)
            cur.append((nk, rect))
        self._grow_prev = cur
        if len(self._first_t) > 600:
            self._first_t = {k: t for k, t in self._first_t.items() if now - t < 60}
            self._grow_t = {k: t for k, t in self._grow_t.items() if now - t < 60}
        return out

    def _unattended(self, now: float) -> bool:
        """¿Está pasando el texto solo? (cinemática: nadie ha pulsado nada en un rato). Solo se sabe si se vigilan
        las pulsaciones (Windows)."""
        watch = self.input_watch
        if watch is None or not getattr(watch, "available", False):
            return False
        return not watch.pressed_since(now - QUIET_INPUT) or (self.cutscenes is not None
                                                               and self.cutscenes.auto_running())

    def _even_size(self, rect, st) -> None:
        """El cuadro de diálogo usa siempre la misma letra, pero el alto leído cambia con las letras de cada frase
        ("What?" 66, "Is that a threat?" 50): cada traducción salía de un tamaño, y hasta con otra fuente. Se usa el
        alto que más se repite en ese mismo sitio."""
        near = [(rect[1] - y, h) for x, y, h in self._line_sizes.values()
                if abs(x - rect[0]) <= 24 and 0.7 <= h / max(1.0, st.line_h) <= 1.45]
        same = [h for dy, h in near if abs(dy) <= 0.5 * st.line_h]
        if len(same) < 3:   # una frase que empieza en la segunda línea: la letra de la primera
            same = [h for dy, h in near if 0.5 * st.line_h < dy <= 1.5 * st.line_h]
        if len(same) >= 3:
            st.line_h = float(sorted(same)[len(same) // 2])
            st.sig = style_signature(st)

    def _stable_style(self, keys: list[str], detected) -> None:
        """La misma frase, siempre con el mismo aspecto (colores, tamaño y, por tanto, la misma letra): de una
        lectura a otra los colores medidos cambian un poco (brillos, animaciones) y la fuente elegida podía
        cambiar cada vez."""
        for k, (_, rect, st) in zip(keys, detected):
            if st is None:
                continue
            if self._near_dialog(rect) and not getattr(st, "angle", 0.0) and sum(c.isalpha() for c in k) >= 4:
                self._line_sizes.setdefault(k, (rect[0], rect[1], float(st.line_h)))
                if len(self._line_sizes) > 60:
                    del self._line_sizes[next(iter(self._line_sizes))]
                self._even_size(rect, st)
            memo = self._style_memo.get(k)
            if memo is None:
                self._style_memo[k] = (st.sig, st.fg, st.bg, st.line_h)
                if len(self._style_memo) > 2000:
                    for old in list(self._style_memo)[:500]:
                        del self._style_memo[old]
            elif abs(memo[3] - st.line_h) <= max(3.0, 0.15 * memo[3]):
                st.sig, st.fg, st.bg, st.line_h = memo

    def _mark_read(self) -> None:
        """La imagen actual pasa a ser la referencia (se acaba de leer con el OCR)."""
        self._last_small = getattr(self, "_pending_small", None)
        if self._dlg is not None:
            self._dlg["read"] = self._dlg["ink"]
        self._last_ocr = time.monotonic()

    def _pressed_under_us(self) -> bool:
        """Si la captura ve nuestra traducción, la frase nueva que sale debajo al pulsar no cambia la imagen (está
        tapada): una pulsación desde que se puso algo obliga a leer otra vez (una vez por pulsación)."""
        watch = self.input_watch
        if watch is None or not getattr(watch, "available", False) or not self._drawn_at:
            return False
        now = time.monotonic()
        if not self._sees_self(now):
            return False
        since = max(self._press_seen, min(self._drawn_at.values()))
        if watch.pressed_since(since):
            self._press_seen = now
            return True
        return False

    def _refresh_due(self) -> bool:
        ms = getattr(self.cfg, "refresh_ms", 0)
        return bool(ms) and (time.monotonic() - self._last_ocr) * 1000 >= ms

    def _similar_translation(self, key: str) -> str | None:
        """Reutiliza la traducción de un texto casi idéntico (ruido del OCR), salvo si cambian los números."""
        if len(key) < 12:
            return None
        digits = _NUMBERS.findall(key)
        recent = list(self._translations.items())[-400:]
        for other, tr in reversed(recent):
            if abs(len(other) - len(key)) > 2:
                continue  # OCR: letras cambiadas; texto que crece (máquina de escribir): otra frase
            if _NUMBERS.findall(other) != digits or _markup(other) != _markup(key):
                continue
            m = SequenceMatcher(None, other, key)
            if m.real_quick_ratio() >= 0.92 and m.quick_ratio() >= 0.92 and m.ratio() >= 0.92:
                return tr
        return None

    def _live_translations(self, keys: list[str], now: float) -> dict[str, str]:
        """Texto que aún se está escribiendo (o que acaba de aparecer): traducción provisional al momento
        con el motor local, sin esperar a que se estabilice. La definitiva llega cuando deja de cambiar."""
        pending = [k for k in dict.fromkeys(keys) if k not in self._translations and k not in self._live]
        # Una frase que se está escribiendo despacio no se traduce en cada lectura (cada letra nueva sería otra
        # traducción): como mucho una vez cada LIVE_EVERY s; mientras, sigue la provisional de antes.
        stems: dict[str, str] = {}
        for k in pending:
            st = k[:12]
            if now - self._live_at.get(st, -99.0) >= LIVE_EVERY and len(k) >= len(stems.get(st, "")):
                stems[st] = k
        pending = list(stems.values())
        for st in stems:
            self._live_at[st] = now
        if len(self._live_at) > 300:
            self._live_at = {k: t for k, t in self._live_at.items() if now - t < 10}
        if pending and now >= self._retry_after:
            try:
                self._live.update(self.service.translate_live(pending))
            except TranslationError as exc:
                log.debug("Traducción en vivo fallida: %s", exc)
        on_screen = set(keys)
        for k in [k for k in self._live if k not in on_screen]:
            del self._live[k]  # solo se guarda lo que sigue en pantalla
        return self._live

    def _observe_stable(self, keys: list[str]) -> list[str]:
        """Solo se aprende de texto estable: los diálogos a medio escribir contarían varias veces."""
        if self.glossary is None:
            return []
        stable = [k for k in dict.fromkeys(keys)
                  if self._seen.get(k, 0) >= self.cfg.stability_passes and k not in self._observed]
        if not stable:
            return []
        self._observed.update(stable)
        memory = self.memory()
        if memory is not None:
            for k in stable:
                memory.add(k)
        # el glosario aprende de las palabras, sin las marcas de iconos ni de resaltado
        return self.glossary.observe([_MARKER.sub(" ", plain_text(k)) for k in stable])

    def memory(self):
        """Frases de este juego ya vistas (de esta y de otras partidas)."""
        if self._memory is None and self.glossary is not None and hasattr(self.glossary, "glossary"):
            from .memory import LineMemory

            try:
                self._memory = LineMemory(self.glossary.glossary.lines(self.glossary.game))
            except Exception:
                log.debug("No se pudo cargar la memoria de frases", exc_info=True)
                self._memory = LineMemory()
        return self._memory

    def _still_typing(self, keys: list[str], detected, now: float) -> set[str]:
        """Frases del cuadro de diálogo a las que aún les están saliendo letras. "Hmph. You've got" puede tener ya su
        traducción guardada de otra vez, pero ponerla tapa medio texto y deja el resto en inglés: se espera a que la
        frase se quede quieta. Solo con las traducciones "de golpe" (si no, se enseña la provisional a propósito)."""
        from ..fan.pack import normalize_key

        out = set()
        closed = any(plain_text(k).count(")") > plain_text(k).count("(") for k in keys)   # (se cierra en otro trozo)
        for k, (_, rect, _st) in zip(keys, detected):
            nk = normalize_key(_MARKER.sub(" ", plain_text(k)))
            ended = bool(_FINISHED.search(plain_text(k)))
            hold = TYPE_HOLD_END if ended else TYPE_HOLD
            if plain_text(k).startswith("(") and ")" not in plain_text(k) and not closed and self._near_dialog(rect):
                if now - max(self._first_t.get(nk, now), self._grow_t.get(nk, -99.0)) < TYPE_HOLD_OPEN:
                    out.add(k)
                    continue
            quiet = self._dialog_quiet(rect, now)
            if quiet and self._dlg is not None and self._dlg.get("seen", now) - self._dlg["t"] >= hold:
                continue   # se ha visto que ya no salen más letras
            since = max(self._first_t.get(nk, now), self._grow_t.get(nk, -99.0))
            limit = TYPE_HOLD if ended else TYPE_HOLD_MAX
            if quiet is not None and quiet < hold and now - since < limit:
                out.add(k)   # se ven salir letras (aunque esta lectura aún no las tenga)
            elif quiet is not None and quiet < hold and not ended and self._last_ocr < since + 0.8 * limit:
                out.add(k)   # lleva mucho así: se lee otra vez, y si no ha crecido es que se mueve el fondo
                self._recheck = True
            elif now - self._grow_t.get(nk, -99.0) < hold:
                out.add(k)
            elif not ended and now - self._first_t.get(nk, now) < TYPE_HOLD and self._near_dialog(rect):
                out.add(k)
        return out

    def _rejoin_known(self, detected: list) -> list:
        """Una frase con una palabra de otro color se lee a veces en dos trozos, y lo de en medio se pierde ("My name" +
        "Miles Edgeworth."). Si entre los dos son una frase ya conocida del juego, se pone la frase entera."""
        memory = self.memory()
        if memory is None or not len(memory) or len(detected) < 2:
            return detected
        from ..fan.pack import normalize_key

        out = list(detected)
        for a in detected:
            done = memory.complete(a[0]) if a in out else None
            if done is None:
                continue
            full, ka = normalize_key(done[0]), normalize_key(a[0])
            ax, ay, aw, ah = a[1]
            for b in out:
                bx, by, bw, bh = b[1]
                kb = normalize_key(b[0])
                if (b is a or len(kb) < 4 or abs((by + bh / 2) - (ay + ah / 2)) > 0.4 * min(ah, bh)
                        or not -0.3 * ah <= bx - (ax + aw) <= 3.0 * ah
                        or not full.endswith(kb) or not 0 <= len(full) - len(ka) - len(kb) <= 6):
                    continue
                x, y = min(ax, bx), min(ay, by)
                rect = (x, y, max(ax + aw, bx + bw) - x, max(ay + ah, by + bh) - y)
                out = [(done[0], rect, a[2]) if d is a else d for d in out if d is not b]
                break
        return out

    def _recall(self, keys: list[str]) -> None:
        """Lo que ya se tradujo otras veces se pone al momento, sin traducir en directo:
        frases casi iguales (el OCR cambió una letra) y frases ya vistas que se están volviendo a escribir."""
        memory = self.memory()
        self._recalled = {}
        if memory is None or not len(memory):
            return
        want: dict[str, tuple[str, float | None]] = {}
        for k in dict.fromkeys(keys):
            if k in self._translations:
                continue
            twin = memory.similar(k)
            if twin is not None and _markup(twin) != _markup(k):
                twin = None   # la de antes no llevaba las teclas o los colores: su traducción tampoco
            if twin is not None:
                want[k] = (twin, None)
                continue
            done = memory.complete(k)
            if done is not None and self._seen.get(k, 0) >= 2 and _FINISHED.search(plain_text(k)):
                done = None   # ya leída igual dos veces y acaba en punto: es una frase entera, no el principio de otra
            if done is not None:
                want[k] = done
        if not want:
            return
        found = self.service.cached(list({full for full, _ in want.values()}))
        for k, (full, progress) in want.items():
            tr = found.get(full)
            if tr is None:
                continue
            if progress is None:
                self._translations[k] = tr       # la misma frase con otra lectura del OCR
            else:
                self._recalled[k] = (tr, progress)  # se está escribiendo: su traducción completa, poco a poco

    def _apply_mask(self, frame: Frame) -> None:
        if self.mask_provider is None:
            return
        try:
            rects = self.mask_provider()
        except Exception:
            log.debug("mask_provider falló", exc_info=True)
            return
        if not rects:
            return
        if not frame.image.flags.writeable:
            frame.image = frame.image.copy()
        h, w = frame.image.shape[:2]
        for rx, ry, rw, rh in rects:
            x0, y0 = max(0, rx - frame.left), max(0, ry - frame.top)
            x1, y1 = min(w, rx + rw - frame.left), min(h, ry + rh - frame.top)
            if x1 > x0 and y1 > y0:
                frame.image[y0:y1, x0:x1] = 0

    # ------------------------------------------------------------ lectura por zonas
    CROWDED = 20              # más textos que esto en pantalla: no es una cinemática
    PARTIAL_CELL = 8          # px de la miniatura (320 de ancho) por zona: ~1/40 del ancho
    PARTIAL_DIFF = 6.0        # diferencia media (0-255) para dar una zona por cambiada
    PARTIAL_MAX = 0.4         # si cambia más de esta parte de la pantalla, se lee entera
    FULL_EVERY_FACTOR = 8.0   # la pantalla entera se relee como mucho cada 8 veces lo que tarda en leerse...
    FULL_SAFETY = 10.0        # ... y, leyendo por zonas, como mucho cada 10 s

    def _read(self, frame: Frame) -> list:
        """Lee la pantalla. Si solo ha cambiado una parte (una línea nueva en el chat, un número del HUD, un botón
        que se ilumina), solo se lee esa parte y lo demás se queda como se leyó: con mucho texto en pantalla
        (MMO, webs), leerla entera cuesta segundos y lo que no ha cambiado no hace falta volver a leerlo."""
        now = time.monotonic()
        shape = (frame.left, frame.top) + tuple(frame.image.shape[:2])
        import cv2

        plan = None
        # la pantalla entera se relee cada «Releer el texto siempre cada» (por si algo cambió sin notarse en la
        # miniatura), pero si leerla entera cuesta mucho (mucho texto), como mucho cada 4 veces lo que tarda
        refresh = getattr(self.cfg, "refresh_ms", 0) / 1000.0
        regions_ok = getattr(self.ocr, "reads_regions", False)
        # (leyendo por zonas, cada cambio pequeño ya se ve zona a zona: la lectura entera es solo una red de seguridad)
        every = max(refresh, self.FULL_EVERY_FACTOR * self._full_secs, self.FULL_SAFETY if regions_ok else 0.0)
        if regions_ok and self._last_read is not None:
            every /= 1.5   # (por tercios: cada uno cuesta algo más de la mitad que leerla entera)
        full_due = bool(refresh) and now - self._last_full >= every
        if full_due and self._dlg is not None and now - self._dlg["t"] < 0.6 and now - self._last_full < every + 3.0:
            full_due = False   # se está escribiendo una frase: primero ella, sin gastar tiempo en releer lo demás
        prev_small, cur_small = self._last_small, getattr(self, "_pending_small", None)
        gray = cv2.cvtColor(frame.image, cv2.COLOR_BGR2GRAY) if frame.image.ndim == 3 else frame.image
        # (si la captura ve nuestras traducciones, al ponerlas "cambia" la imagen justo ahí: se lee entera, como antes)
        if (regions_ok and not self._sees_self(now)
                and self._last_read is not None and shape == self._read_shape
                and (not full_due or self._last_read) and prev_small is not None
                and cur_small is not None and prev_small.shape == cur_small.shape
                and self._last_gray is not None and self._last_gray.shape == gray.shape):
            # la relectura de seguridad, por tercios (uno cada vez) y igual que las zonas: leer la pantalla entera
            # a la vez da a veces otro resultado (otra resolución) y las traducciones cambiarían sin motivo
            band = self._band_i % 3 if full_due else None
            plan = self._plan_read(prev_small, cur_small, frame, gray, self._last_read, band)
            if full_due and plan is not None:
                self._band_i += 1
                self._last_full = now
        self._last_gray = gray
        if plan is None:
            t0 = time.perf_counter()
            was_dense = time.monotonic() < self._dense_until
            out = self._ocr(frame)
            if not was_dense and time.monotonic() < self._dense_until and self._full_scale < 1.0:
                out = self._ocr(frame)   # resulta que hay mucho texto pequeño: se lee ya a tamaño real (mejor)
            self._full_secs = time.perf_counter() - t0
            self._last_full = now
        else:
            kept, regions = plan
            self.partial_reads += 1
            # se cambia por lo que se lea ahora lo que cae dentro de una zona; lo que la zona solo roza (la línea de
            # encima del chat) se queda: ahí dentro solo se ve un trozo suyo
            out = [d for d in kept if not any(_covered(d[1], r) >= 0.5 for r in regions)]
            edge = [d[1] for d in out if any(_covered(d[1], r) > 0.0 for r in regions)]
            skipped = []
            for rx, ry, rw, rh in regions:
                x0, y0 = rx - frame.left, ry - frame.top
                sub = Frame(frame.image[y0:y0 + rh, x0:x0 + rw], rx, ry, frame.source_rect)
                dense = time.monotonic() < self._dense_until
                out += [d for d in self._ocr(sub, scale_hint=1.0 if dense else self._full_scale)
                        if not any(_covered(d[1], e) >= 0.5 for e in edge)]
                skipped += self._dbg_skip
            self._dbg_skip = skipped
            out.sort(key=lambda d: (d[1][1], d[1][0]))
        self._last_read, self._read_shape = out, shape
        return list(out)

    def _plan_read(self, prev: np.ndarray, cur: np.ndarray, frame: Frame, gray: np.ndarray, read: list,
                   band: int | None = None):
        """Qué hace falta leer: (lo leído antes que sigue valiendo, zonas que leer) o None (leerla entera).

        Lo que no ha cambiado se queda. Si una zona se ha desplazado en vertical (scroll de una web, el chat de un
        MMO que sube al llegar una línea, un registro), lo que había se mueve con ella sin volver a leerlo y solo
        se lee lo que ha entrado nuevo."""
        c = self.PARTIAL_CELL
        diff = np.abs(cur - prev).astype(np.float32)
        h, w = diff.shape[:2]
        hc, wc = h // c, w // c
        if hc < 2 or wc < 2:
            return None
        # (con el umbral de «Sensibilidad a cambios» si es más fino: un fundido lento de toda la pantalla también)
        limit = min(self.PARTIAL_DIFF, max(1.0, float(self.cfg.change_threshold)))
        cells = diff[:hc * c, :wc * c].reshape(hc, c, wc, c).mean(axis=(1, 3)) >= limit
        if not cells.any() and band is None:
            return list(read), []
        fh, fw = gray.shape[:2]
        kx, ky = fw / float(w), fh / float(h)
        moved_cells = np.zeros_like(cells)
        dy = self._scroll_shift(self._last_gray, gray, cells, c * kx, c * ky)
        if dy:
            # zonas cuyo contenido es el de antes desplazado dy (al tamaño real, para no confundirlo)
            for i, j in zip(*np.nonzero(cells)):
                y0, y1 = int(i * c * ky), int((i + 1) * c * ky)
                x0, x1 = int(j * c * kx), int((j + 1) * c * kx)
                if 0 <= y0 - dy and y1 - dy <= fh:
                    now_ = gray[y0:y1, x0:x1].astype(np.int16)
                    # cada punto, o es el de antes desplazado (el texto que sube) o el de antes quieto (el marco del
                    # chat, que no se mueve): así las zonas del borde tampoco cuentan como cambiadas
                    moved = np.abs(now_ - self._last_gray[y0 - dy:y1 - dy, x0:x1])
                    still = np.abs(now_ - self._last_gray[y0:y1, x0:x1])
                    moved_cells[i, j] = np.minimum(moved, still).mean() < limit
        rest = cells & ~moved_cells
        if rest.mean() > self.PARTIAL_MAX:
            return None
        if band is not None:   # relectura de seguridad de un tercio de la pantalla
            rest = rest.copy()
            rest[band * hc // 3:(band + 1) * hc // 3] = True

        def cells_of(rect):
            x, y, rw, rh = rect
            x, y = x - frame.left, y - frame.top
            i0, i1 = max(0, int(y / (c * ky))), min(hc - 1, int((y + rh - 1) / (c * ky)))
            j0, j1 = max(0, int(x / (c * kx))), min(wc - 1, int((x + rw - 1) / (c * kx)))
            return slice(i0, i1 + 1), slice(j0, j1 + 1)

        def local(rect):
            return rect[0] - frame.left, rect[1] - frame.top, rect[2], rect[3]

        kept, lost, grown = [], [], []
        for d in read:
            text, rect, st = d
            if not cells[cells_of(rect)].any():
                kept.append(d)                       # ahí no ha cambiado nada
                continue
            if dy:
                new = (rect[0], rect[1] + dy, rect[2], rect[3])
                inside = frame.top <= new[1] and new[1] + new[3] <= frame.top + fh
                # se ha desplazado con el scroll: se comprueba con la propia letra (con un panel semitransparente,
                # las zonas no lo dicen bien: se perdían líneas del chat y se quedaban otras que ya no estaban)
                if not inside:
                    continue
                there = same_text(self._last_gray, local(rect), gray, local(new))
                if there:
                    kept.append((text, new, _shifted_style(st, dy)))
                elif there is None:
                    lost += [rect, new]
            else:
                # ha cambiado una parte (una frase que se escribe letra a letra): se vuelve a leer entera, no solo lo
                # nuevo. Si no, la frase se quedaba en un trozo ("nake sure the defend")
                grown.append(rect)
        # lo que no se puede comparar (letra casi del color del fondo) se vuelve a leer: no se descarta sin mirar
        for rect in lost:
            if not any(_rect_overlap(rect, k[1]) > 0.5 for k in kept):
                rest[cells_of(rect)] = True
        for rect in grown:
            rest[cells_of(rect)] = True
        if dy:
            self.scroll_reads += 1
        regions = self._regions(rest, frame, kept, c * kx, c * ky, join=not dy)
        if regions is None:
            return None
        return kept, regions

    @staticmethod
    def _scroll_shift(prev: np.ndarray, cur: np.ndarray, cells: np.ndarray, cw: float, ch: float) -> int:
        """Desplazamiento vertical (px) del contenido de la zona que cambió, o 0 si no se ha desplazado."""
        import cv2

        if cells.mean() < 0.01:
            return 0
        ii, jj = np.nonzero(cells)
        y0, y1 = int(ii.min() * ch), int((ii.max() + 1) * ch)
        x0, x1 = int(jj.min() * cw), int((jj.max() + 1) * cw)
        if y1 - y0 < 48 or x1 - x0 < 48:
            return 0
        a = prev[y0:y1, x0:x1].astype(np.float32)
        b = cur[y0:y1, x0:x1].astype(np.float32)
        win = cv2.createHanningWindow((b.shape[1], b.shape[0]), cv2.CV_32F)
        (sx, sy), resp = cv2.phaseCorrelate(a, b, win)
        if resp < 0.2 or abs(sx) > 1.0 or abs(sy) < 1.5 or abs(sy) > 0.9 * (y1 - y0):
            return 0
        # la estimación puede fallar por un píxel: se prueba alrededor y se queda la que mejor encaja, exacta
        best, best_d = 0, None
        hh = y1 - y0
        for cand in range(int(round(sy)) - 2, int(round(sy)) + 3):
            if cand == 0 or abs(cand) >= hh - 8:
                continue
            if cand < 0:   # el contenido sube: lo de ahora en y es lo de antes en y - cand
                d = np.abs(b[:hh + cand] - a[-cand:]).mean()
            else:
                d = np.abs(b[cand:] - a[:hh - cand]).mean()
            if best_d is None or d < best_d:
                best, best_d = cand, d
        return best

    def _regions(self, cells: np.ndarray, frame: Frame, read: list, cw: float, ch: float,
                 join: bool = False) -> list | None:
        """Zonas que leer (en píxeles del escritorio) a partir de las que han cambiado, ampliadas para que no corten
        ningún texto. None = mejor leer la pantalla entera.

        `join`: incluir también el texto de justo al lado o de la línea de encima o de debajo. Lo que acaba de salir
        puede ser su continuación (la palabra siguiente, la segunda línea) y hay que leerlo todo junto."""
        import cv2

        if not cells.any():
            return []
        grown = cv2.dilate(cells.astype(np.uint8), np.ones((3, 3), np.uint8))
        n, _labels, stats, _ = cv2.connectedComponentsWithStats(grown, connectivity=8)
        fh, fw = frame.image.shape[:2]
        boxes = []
        for i in range(1, n):
            x, y, bw, bh = stats[i][:4]
            boxes.append([frame.left + x * cw, frame.top + y * ch, frame.left + (x + bw) * cw, frame.top + (y + bh) * ch])
        if join:
            for b in boxes:
                x0, y0, x1, y1 = b
                for _t, (rx, ry, rw, rh), st in read:
                    lh = min(rh, st.line_h if st is not None and st.line_h else rh)
                    beside = min(y1, ry + rh) - max(y0, ry) >= 0.5 * lh and max(rx - x1, x0 - rx - rw) < 1.2 * lh
                    stacked = min(x1, rx + rw) > max(x0, rx) and max(ry - y1, y0 - ry - rh) < 0.6 * lh
                    if beside or stacked:
                        b[:] = [min(b[0], rx - 6), min(b[1], ry - 6), max(b[2], rx + rw + 6), max(b[3], ry + rh + 6)]
        # que ninguna zona corte un texto leído antes (la frase entera se vuelve a leer) y unir las que se tocan
        for _ in range(4):
            changed = False
            for b in boxes:
                for _t, (rx, ry, rw, rh), _s in read:
                    if rx < b[2] and rx + rw > b[0] and ry < b[3] and ry + rh > b[1]:
                        nb = [min(b[0], rx - 6), min(b[1], ry - 6), max(b[2], rx + rw + 6), max(b[3], ry + rh + 6)]
                        if nb != b:
                            b[:] = nb
                            changed = True
            merged: list[list] = []
            for b in boxes:
                for m in merged:
                    if b[0] < m[2] and b[2] > m[0] and b[1] < m[3] and b[3] > m[1]:
                        m[:] = [min(m[0], b[0]), min(m[1], b[1]), max(m[2], b[2]), max(m[3], b[3])]
                        changed = True
                        break
                else:
                    merged.append(list(b))
            boxes = merged
            if not changed:
                break
        out, area = [], 0
        for x0, y0, x1, y1 in boxes:
            x0, y0 = max(frame.left, int(x0) - 8), max(frame.top, int(y0) - 8)
            x1, y1 = min(frame.left + fw, int(x1) + 8), min(frame.top + fh, int(y1) + 8)
            if x1 - x0 >= 8 and y1 - y0 >= 8:
                out.append((x0, y0, x1 - x0, y1 - y0))
                area += (x1 - x0) * (y1 - y0)
        if len(out) > 8 or area > 0.5 * fw * fh:
            return None
        return out

    @staticmethod
    def _small_text(heights: list) -> bool:
        return len(heights) >= 10 and sorted(heights)[int(len(heights) * 0.3)] < 16

    def _note_dense(self) -> bool:
        if time.monotonic() >= self._dense_until:
            log.info("Mucho texto pequeño en pantalla: se lee a resolución completa")
        # (mientras siga habiendo mucho texto pequeño: leyendo por zonas, la pantalla entera se lee pocas veces y si se
        # pasara el plazo se volvería a leer mal)
        self._dense_until = time.monotonic() + 600.0
        return True

    def _ocr(self, frame: Frame, scale_hint: float | None = None
             ) -> list[tuple[str, tuple[int, int, int, int], TextStyle]]:
        import cv2

        img = frame.image
        h, w = img.shape[:2]
        scale = 1.0
        dense = time.monotonic() < self._dense_until
        partial = scale_hint is not None    # una zona de la pantalla: a la misma escala que la lectura entera
        if partial:
            scale = scale_hint
            if scale < 1.0:
                img = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        elif max(h, w) > self.cfg.max_ocr_side and not dense:
            scale = self.cfg.max_ocr_side / float(max(h, w))
            img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
            heights = getattr(self.ocr, "text_heights", None)
            if heights is not None and self._small_text(heights(img)):
                # se nota ya antes de leer: así no se lee la pantalla dos veces (reducida y a tamaño real)
                dense = self._note_dense()
                scale, img = 1.0, frame.image
        if not partial:
            self._full_scale = scale
        lines = filter_lines(self.ocr.recognize(img), self.cfg.min_confidence)
        # Mucho texto pequeño (interfaces como la de un MMO): a resolución reducida no se lee bien, así que
        # durante un rato se lee a resolución completa (más lento, pero se lee todo)
        if partial:
            pass   # (una zona sola no dice si la pantalla tiene mucho texto pequeño)
        elif scale < 1.0 and self._small_text([l.h for l in lines]):
            self._note_dense()
        elif dense and len(lines) < 6:
            self._dense_until = 0.0
        for line in lines:  # color de fondo de cada línea: separa placas de nombre, botones, etc.
            st1 = sample_style(img, line.x, line.y, line.w, line.h, 1)
            line.bg, line.fg = st1.bg, st1.fg
        lines = [ln for ln in (_strip_chevrons(ln, img) for ln in lines) if ln.text.strip()]
        if not self.cjk:
            for ln in lines:   # 《Options》 (comillas asiáticas en un juego en inglés): el traductor entiende «Options»
                ln.text = ln.text.translate(_ASIAN_PUNCT)
                ln.text = fix_glued_words(tidy_symbols(ln.text), self.cfg.source_lang)   # "pressthe" -> "press the"
        # texto vertical (el lomo de un libro, un cartel en columna): va aparte, cada uno es un texto
        verticals = [ln for ln in lines if is_vertical(ln)]
        lines = [ln for ln in lines if not is_vertical(ln)]
        lines = [part for ln in lines for part in split_columns(img, ln)]    # dos cosas una al lado de otra
        lines = [part for ln in lines for part in split_hint_row(img, ln)]   # barras de controles: cada acción
        lines = join_inline_icons(img, lines)   # "Pulsa [Q] para…": la frase partida por el icono, entera
        lines = attach_edge_icons(img, lines)   # "…con [Q]," al final de la línea
        lines = [mark_highlights(img, ln) for ln in lines]   # palabras en otro color: {information}
        out = []
        self._dbg_skip = []

        def skip(reason: str, text: str, box) -> None:
            if self.debug is not None:
                bx, by, bw, bh = box
                self._dbg_skip.append((text, (int(frame.left + bx / scale), int(frame.top + by / scale),
                                              max(1, int(bw / scale)), max(1, int(bh / scale))), reason))

        from ..ocr.grouping import Paragraph

        for par in group_lines(lines, cjk=self.cjk) + [Paragraph([v], cjk=self.cjk) for v in verticals]:
            vertical = len(par.lines) == 1 and is_vertical(par.lines[0])
            text = par.text
            # "{D} What was the question again...?": la letra del icono de la tecla, unida después a la frase
            text = _LEAD_ICON_KEY.sub("", re.sub(r"^\{([B-HJ-Z])\}\s+", r"\1 ", text))
            # "3/12? Skip Page": el contador de páginas delante del botón se queda como está (ni se traduce ni se
            # tapa); solo se traduce el botón
            lead_cut = 0.0
            mc = _LEAD_COUNTER_TXT.match(text) if len(par.lines) == 1 else None
            if mc:
                lead_cut = len(mc.group(0)) / max(1, len(text))
                text = text[len(mc.group(0)):]
            if not keep_paragraph(text, self.cfg.min_chars, self.cfg.ignore_numeric):
                skip("corto", text, par.bbox)
                continue
            x, y, pw, ph = par.bbox
            if lead_cut:
                x, pw = x + pw * lead_cut, pw * (1 - lead_cut)
            raw = (x, y, pw, ph)
            icon_box = None
            inline = [ic for line in par.lines for ic in line.icons]
            if len(par.lines) == 1 and not inline and not vertical:
                # Botones con el icono de su tecla delante ("[R] History"): el parche empieza tras el icono
                # (si no, lo tapa) y la letra de la tecla que leyó el OCR no se traduce ("GOptions")
                clean, had_key = strip_keycap(text, self.cfg.source_lang)
                found = _locate_keycap(img, x, y, pw, ph) if (had_key or is_label(clean)) else None
                if found is not None:
                    left, right, tstart = found
                    icon_box = (left, y, right - left, ph)
                    if tstart > x:                       # el OCR metió el icono (o un trozo) en la caja
                        if not had_key and tstart > x + 0.5 * ph:
                            # ... y leyó lo que pone la tecla ("Spaco Details" con la tecla Espacio): fuera
                            inside = (tstart - x) / max(1.0, pw) * len(clean)
                            words, used = clean.split(), 0
                            while len(words) > 1 and used + len(words[0]) <= inside + 1:
                                used += len(words[0]) + 1
                                words.pop(0)
                            clean = " ".join(words)
                        pw, x = pw - (tstart - x), tstart
                elif had_key and text.strip()[:1].isdigit():
                    clean = text   # "6 Years Ago": sin icono de tecla a la vista, el número es parte del texto
                elif had_key:
                    # la letra de la tecla está en la caja pero el icono no se distingue: se deja fuera del parche
                    removed = max(1, len(text) - len(clean))
                    shift = _gap_after_icon(img, x, y, pw, ph) or \
                        min(pw * 0.4, pw * removed / max(1, len(text)) * 1.25)
                    x, pw = x + shift, pw - shift
                text = clean
                # El mismo botón en otra lectura: si esta vez no se distinguió el icono, vale el de antes
                # (si no, en una lectura se recoloca la fila y en la siguiente no, y los botones se pisan)
                memo_key = normalize(text)
                if icon_box is not None:
                    rx, ry = raw[0], raw[1]
                    self._icon_memo[memo_key] = (raw[2], raw[3], x - rx, pw,
                                                 (icon_box[0] - rx, icon_box[1] - ry, icon_box[2], icon_box[3]))
                elif memo_key in self._icon_memo:
                    mw, mh, dx, mpw, (ix, iy, iw, ih) = self._icon_memo[memo_key]
                    rx, ry = raw[0], raw[1]
                    if (abs(mw - raw[2]) <= 4 and abs(mh - raw[3]) <= 3
                            and _is_keycap(img, rx + ix, rx + ix + iw, ry + iy, ih)):
                        x, pw = rx + dx, mpw
                        icon_box = (rx + ix, ry + iy, iw, ih)
            rect = (int(frame.left + x / scale), int(frame.top + y / scale),
                    max(1, int(pw / scale)), max(1, int(ph / scale)))
            style = sample_style(img, x, y, pw, ph, len(par.lines))
            style.line_h /= scale
            style.sig = style_signature(style)
            if icon_box is not None:
                ix, iy, iw, ih = icon_box
                style.icon_rect = (int(frame.left + ix / scale), int(frame.top + iy / scale),
                                   max(1, int(iw / scale)), max(1, int(ih / scale)))
            style.highlights = [c for line in par.lines for c in line.highlights]
            if vertical:
                # se lee de arriba abajo (girado 90°): la traducción va igual, con letra del ancho de la columna
                style.angle, style.rot_size = 90.0, (ph / scale, pw / scale)
                style.line_h = pw / scale
            elif len(par.lines) == 1 and abs(par.lines[0].skew) >= ROTATED_MIN:
                rot = rotated_size(pw / scale, ph / scale, par.lines[0].skew)
                if rot is not None:
                    style.angle, style.rot_size = float(par.lines[0].skew), rot
                    style.line_h = rot[1]
            if inline:
                style.inline_rects = [(int(frame.left + ix / scale), int(frame.top + iy / scale),
                                       max(1, int(iw / scale)), max(1, int(ih / scale))) for ix, iy, iw, ih in inline]
            first = par.lines[0]
            one = len(par.lines) == 1   # una línea: su caja ya sin el icono de la tecla
            sample_text = text if one else first.text
            if (self.font_samples and not inline and self._sampled.get(style.sig, 0) < 3
                    and sum(c.isalpha() for c in sample_text) >= 6):
                from ..ui.fontmatch import ink_sample  # solo numpy/cv2: no necesita Qt

                box = (x, y, pw, ph) if one else (first.x, first.y, first.w, first.h)
                got = ink_sample(frame.image, tuple(v / scale for v in box), style.fg, style.bg)
                if got is not None:
                    self._sampled[style.sig] = self._sampled.get(style.sig, 0) + 1
                    style.sample, style.sample_ink_h = got
                    style.sample_text = sample_text.strip()
            if self.cfg.ignore_dimmed and style.dimmed():
                skip("atenuado", text, (x, y, pw, ph))
                continue  # texto atenuado: suele ser el fondo detrás de un menú o un logotipo
            if not getattr(self.cfg, "translate_scenery", False) and self._is_scenery(text, par, rect, icon_box):
                skip("escenario", text, (x, y, pw, ph))
                continue  # cartel o rótulo del escenario (o texto en otro idioma): no se traduce
            out.append((text, rect, style))
        return out

    # ------------------------------------------------------------------ step
    def step(self) -> StepResult | None:
        """Una iteración. Devuelve None si no hay nada nuevo que mostrar."""
        if self.active_provider is not None and not self.active_provider():
            # El jugador está en otra ventana: no se lee la pantalla (sería esa otra ventana)
            self._last_items, self._last_small = [], None
            return StepResult(paused=True, status="En pausa: el juego no está en primer plano")
        grab_t = time.monotonic()
        frame = self.grabber.grab()
        if frame is None:
            self._last_small = None
            return StepResult(status="La fuente no está disponible (¿ventana minimizada o cerrada?)")
        self._frame_top = frame.top
        self._apply_mask(frame)
        self._mask_toasts(frame)   # avisos de Steam & co. ya vistos: ni se leen ni cuentan como cambio
        self._mask_aside(frame)    # nuestra traducción puesta al lado del original (si la captura la ve)
        upgraded = self.service.pop_upgrades()  # traducciones mejores llegadas en segundo plano
        if upgraded and self.community is not None:
            self.community.note(upgraded)  # la buena también se comparte (sustituye a la rápida)
        if upgraded:
            self._translations.update(upgraded)
            for it in self._last_items:
                if it.key in upgraded and it.key not in self._early:   # (pedida antes de tiempo: aún puede crecer)
                    it.translation = upgraded[it.key]
                    it.provisional = False
        moved = self._frame_changed(frame)
        written = self._watch_dialog(frame, time.monotonic())   # una frase que acaba de escribirse sola
        written = written or self._recheck
        self._recheck = False
        changed = moved or written or self._refresh_due() or self._pressed_under_us()
        cur = getattr(self, "_pending_small", None)
        prev_step, self._step_small = getattr(self, "_step_small", None), cur
        # ¿Está quieta la pantalla desde la comprobación anterior? Entonces lo que se lea ya es definitivo
        # (no se está escribiendo ni haciendo un fundido) y se traduce sin esperar a otra lectura igual.
        settled = (cur is not None and prev_step is not None and prev_step.shape == cur.shape
                   and changed_amount(prev_step, cur) < self.cfg.change_threshold * 0.5)
        if self.speech:
            self._watch_mouths(frame)
        cine_small = None
        self._cine_hits = {}
        covered: list[tuple] = []
        if moved:   # (releer por si acaso una pantalla quieta no es un cambio)
            self._last_change_t = time.monotonic()
        # Pantalla llena de texto (MMO, web, inventario): no es una cinemática (dos o tres frases en el cuadro de
        # diálogo). El chat que llega solo se tomaba por "frases que pasan solas" y se grababa como cinemática.
        crowded = len(self._last_items) > self.CROWDED
        if self.cutscenes is not None and not crowded:
            cine_small = self._cine_gray(frame)
            now0 = time.monotonic()
            # Si la captura ve nuestra traducción, lo que hay debajo de ella no es el texto del juego: ni se graba ni
            # se repasa (manda el inglés que se vio antes de ponerla)
            covered = self._drawn_regions(now0)
            self.cutscenes.note_frame(cine_small, now0)
            self.cutscenes.tick(now0)
            if changed and not self.recording():   # (si no la está guardando ya la grabadora, imagen a imagen)
                self.cutscenes.keep_frame(frame.image, (frame.left, frame.top, frame.image.shape[1],
                                                        frame.image.shape[0]), now0, covered)
            if changed or self.cutscenes.armed(now0) or any(it.instant for it in self._last_items):
                # Cinemática ya vista: la frase que empieza a salir se reconoce por su recorte (sin esperar al OCR)
                injected = self._cine_watch(frame, cine_small, covered)
                if injected is not None:
                    injected.grab_t = grab_t
                    self._dbg_skip = []
                    self._debug_note(frame, injected, True, extra="Reconocida por su recorte (cinemática ya vista)")
                    return injected
        pending = [it for it in self._last_items if it.translation is None and not it.stuck]
        if not changed and not pending:
            # Imagen quieta: no hace falta OCR, pero hay que seguir enviando lo que hay en pantalla;
            # si no, el overlay cree que el texto desapareció y borra las traducciones.
            # El texto que sigue igual en pantalla ya es estable: se registra (glosario y editor de fans).
            self._seen = {k: max(v + 1, self.cfg.stability_passes) for k, v in self._seen.items()}
            learned = self._observe_stable([it.key for it in self._last_items])
            self._note_drawn(self._last_items, time.monotonic())   # sigue dibujado lo mismo
            self._offline_step(time.monotonic())   # pantalla quieta: se aprovecha para repasar cinemáticas
            still = StepResult(learned=learned, live_note=self.live_note, items=list(self._last_items),
                               upgrade_error=self.service.upgrade_error, source_rect=frame.source_rect, changed=False,
                               requests=self.service.stats.requests, improving=self.service.pending_upgrades,
                               drop=self._take_dropped(), grab_t=grab_t)
            self._debug_note(frame, still, False)
            return still

        result = StepResult(source_rect=frame.source_rect, changed=changed, live_note=self.live_note, grab_t=grab_t,
                            capture_method=getattr(self.grabber, "using", ""),
                            frame_rect=(frame.left, frame.top, frame.image.shape[1], frame.image.shape[0]))
        if changed:
            t0 = time.perf_counter()
            detected = self._read(frame)
            self._mark_read()
            result.ocr_ms = (time.perf_counter() - t0) * 1000
            raw_read = list(detected)
            mine = self._drop_own_output(detected)
            detected = self._rejoin_known(self._drop_notifications(mine, frame))
            self._note_vanished({normalize(d[0]) for d in detected})
            if self.debug is not None:
                kept_own, kept = {id(d) for d in mine}, {id(d) for d in detected}
                self._dbg_skip += [(d[0], d[1], "nuestra traducción" if id(d) not in kept_own else "aviso")
                                   for d in raw_read if id(d) not in kept]
            keys = {normalize(d[0]) for d in detected}
            self._seen = {k: self._seen.get(k, 0) + 1 for k in keys}
            if settled:
                self._seen = {k: max(v, self.cfg.stability_passes) for k, v in self._seen.items()}
        else:
            # Imagen idéntica: el texto pendiente ya es estable, se confirma sin repetir OCR
            detected = [(it.key, it.rect, it.style) for it in self._last_items]
            self._seen = {k: max(v + 1, self.cfg.stability_passes) for k, v in self._seen.items()}

        read = [normalize(d[0]) for d in detected]
        keys = self._stable_marks(self._reuse_moved(read, detected), detected)
        for r, k in zip(read, keys):
            if k != r:   # se usa otra versión de la misma frase: cuenta como leída igual de veces (si no, nunca se
                self._seen[k] = max(self._seen.get(k, 0), self._seen.get(r, 0))   # daría por estable)
        self._stable_style(keys, detected)
        cine_keys = self._cine_keys(keys, detected)
        if self.cutscenes is not None and not crowded and changed:
            self.cutscenes.follow(keys, time.monotonic())
        if self.glossary is not None:
            result.learned = self._observe_stable(keys)
            if self.glossary.version != self._glossary_version:
                self._glossary_version = self.glossary.version
                self._translations.clear()  # se retraduce con los términos protegidos (la caché sigue valiendo)
        book = getattr(self.service, "book", None)
        if book is not None and book.version != getattr(self, "_book_version", book.version):
            self._translations.clear()   # has corregido el libro: se ponen tus traducciones
        if book is not None:
            self._book_version = book.version
        for k in keys:
            if k not in self._translations and _COUNTER.match(plain_text(k)):
                self._translations[k] = k   # "1/3": un contador de páginas no se traduce (DeepL lo tomaba por fecha)
        for k in keys:
            if k not in self._translations and is_key_name(plain_text(k)):
                self._translations[k] = k   # el nombre de una tecla ("Space", "[Esc]"): ni se traduce ni se tapa
        for k in keys:
            if k not in self._translations and already_in(plain_text(k), self.cfg.target_lang, self.cfg.source_lang):
                self._translations[k] = k   # ya está en español: ni se traduce ni se tapa
        if self.game_title:
            for k in keys:
                if k not in self._translations and self.game_title.matches(k):
                    self._translations[k] = k  # igual que el original: no se tapa ni se pide traducción
        fh = max(1, frame.image.shape[0])
        for k, (_, _, st) in zip(keys, detected):
            # Letras enormes (más de ~9 % del alto de la pantalla) de pocas palabras: rótulos de fondo, decoración
            # animada ("Wadjet System", "Investigation Squad" gigantes y apagados) o un logotipo. No se traducen:
            # su traducción saldría también enorme y taparía media pantalla un instante.
            if (k not in self._translations and st is not None and not getattr(st, "angle", 0.0)
                    and st.line_h >= max(60.0, 0.085 * fh) and len(plain_text(k).split()) <= 4):
                self._translations[k] = k
        heights = sorted(st.line_h for _, _, st in detected if st is not None)
        if len(heights) >= 3:
            median_h = heights[len(heights) // 4]  # el texto "normal" de la pantalla (menús, botones)
            for k, (_, r, st) in zip(keys, detected):
                # (una frase corta de diálogo, "Shut up.", también es grande al lado de los botones o de un aviso)
                if (k not in self._translations and st is not None and looks_like_logo(k, st.line_h, median_h)
                        and not _FINISHED.search(plain_text(k)) and not self._near_dialog(r)):
                    self._translations[k] = k  # rótulo del logotipo ("PROSECUTOR'S GAMBIT"): no se traduce
        # Texto cortado por el borde de la imagen mientras algo entra o sale deslizándose ("meplay" de
        # "Gameplay"): no se traduce todavía; en cuanto se quede quieto (o entre del todo) sí.
        fw = frame.image.shape[1]
        moving = prev_step is not None and not settled and changed
        edge = set() if not moving else {k for k, (_, r, _) in zip(keys, detected) if self._seen.get(k, 0) < 2
                                         and ((r[0] - frame.left <= 2) != (r[0] + r[2] - frame.left >= fw - 2))}
        now = time.monotonic()
        growing = self._track_growth(keys, detected, now)
        self._early = {k: t for k, t in self._early.items() if k in growing}
        deferred = bool(getattr(self.service, "defer_fast", False)) and getattr(self.service, "fast", None) is not None
        typing = self._still_typing(keys, detected, now) if getattr(self.service, "defer_fast", False) else set()
        typing -= set(cine_keys)   # (la frase reconocida de una cinemática se pone entera desde el principio)
        unknown = [k for k in keys if k not in self._translations and k not in typing]
        if unknown:
            self._translations.update(self.service.cached(unknown))
        self._recall([k for k in keys if k not in typing])
        if getattr(self.service, "defer_fast", False):   # "de golpe": o entera (si ya se lee casi toda) o nada, no a trozos
            self._recalled = {k: (tr, 1.0) for k, (tr, done) in self._recalled.items() if done >= RECALL_WHOLE}
        to_translate = []
        for k in dict.fromkeys(keys):
            if k in self._translations or k in self._recalled:
                continue
            if k in growing and deferred and k in self._early and now >= self._retry_after:
                # parece completa (acaba en punto): se pide ya y, si no sigue, se enseña en cuanto se confirme
                if not self._early[k] and self._seen.get(k, 0) >= self.cfg.stability_passes:
                    self._early[k] = now
                    self.service.translate([k])
                continue
            if k in typing:
                continue  # le están saliendo letras: ni se pide ni se enseña
            if k in growing:
                continue  # la frase aún se está escribiendo (o acaba de crecer): se espera a que termine
            similar = self._similar_translation(k)
            if similar is not None:  # el OCR leyó casi lo mismo ("Contlnue"): misma traducción, sin esperar
                self._translations[k] = similar
                continue
            if self._seen.get(k, 0) < self.cfg.stability_passes or self._cooldown.get(k, 0) > now or k in edge:
                continue
            if self._seen.get(k, 0) < 4 and len(k.split()) >= 4 and _garbled(plain_text(k)) >= 0.34:
                continue   # lectura mala del OCR (texto animándose): se espera a leerla bien, no se traduce basura
            if deferred and self.service.upgrading(k):
                continue   # ya pedida: llegará en segundo plano
            to_translate.append(k)

        if to_translate and now >= self._retry_after:
            t0 = time.perf_counter()
            try:
                self._translations.update(self.service.translate(to_translate))
                self._backoff, self._error = 0.0, ""
                for k in to_translate:
                    if k not in self._translations and not (deferred and self.service.upgrading(k)):
                        self._cooldown[k] = now + 30.0
            except TranslationError as exc:
                # Espera creciente: 5 s, 10, 20, 40, 60… para no empeorar un bloqueo
                base = 10.0 if exc.rate_limited else 5.0
                self._backoff = min(60.0, max(base, self._backoff * 2))
                self._retry_after = time.monotonic() + self._backoff
                self._error = str(exc)
            result.translate_ms = (time.perf_counter() - t0) * 1000
        result.late = self._translate_late(now)
        if self._error and to_translate:
            secs = max(0, int(self._retry_after - time.monotonic()))
            result.error = f"{self._error} (reintento en {secs} s)" if secs else self._error

        result.requests = self.service.stats.requests
        result.upgrade_error = self.service.upgrade_error
        result.improving = self.service.pending_upgrades
        if self.service.using_fallback:
            result.notice = (f"{self.service.translator.label.split(' (')[0]} ha limitado las peticiones: "
                             "usando el traductor local unos minutos")
        fresh = [k for k in keys if k not in self._recalled and k not in edge]
        if self.cutscenes is not None and not crowded and self._unattended(now):
            # Cinemática (las frases pasan solas): no se traduce cada trozo mientras se escribe (no da tiempo y
            # solo se vería cambiar). Se traduce la frase entera; si no llega, se repasa luego y la próxima vez
            # sale traducida desde el principio.
            fresh = []
        # (con "de golpe" la provisional de un texto a medio escribir no se enseña: no se calcula)
        live = self._live_translations(fresh, now) if self.cfg.live_typing and not deferred else {}
        items = []
        for k, (_, rect, style) in zip(keys, detected):
            if k in cine_keys and k in self._translations:
                continue  # frase de una cinemática ya vista: se pone la suya (abajo), entera

            if k in self._recalled and k not in self._translations:
                tr, progress = self._recalled[k]
                items.append(TranslatedItem(k, k, tr, rect, style, progress=progress))
                continue
            if k in typing and self._translations.get(k) != k:
                items.append(TranslatedItem(k, k, None, rect, style))
                continue
            if self._early.get(k):   # pedida antes de tiempo: no se enseña hasta saber que no sigue
                items.append(TranslatedItem(k, k, None, rect, style))
                continue
            items.append(TranslatedItem(k, k, self._translations.get(k) or live.get(k), rect, style,
                                        live=k not in self._translations and k in live,
                                        stuck=k not in self._translations and self._cooldown.get(k, 0) > now,
                                        provisional=k in self._translations and self.service.upgrading(k)))
        if self._cine_hits:
            # las frases de la cinemática reconocidas mandan: entera, en su sitio, sin que el OCR la cambie
            items = self._with_cine(items)
        result.items = _unique_keys(items, self._dup_slots)
        self._place_aside(result.items, frame, now)
        if self.make_plates:
            self._attach_plates(result.items, frame)
        if self.track_templates and changed:
            self._attach_templates(result.items, frame)
        elif self.track_templates:
            for it in result.items:  # la imagen no ha cambiado: valen las fotos de antes
                old = self._templates.get(it.key)
                if old is not None and it.style is not None:
                    it.style.track_tpl = old
        if self.speech:
            self._annotate_speech(result.items, detected)
        for it in result.items:   # se aprende dónde está el cuadro de diálogo (lo de ahí es interfaz, no escenario)
            if it.role == "dialogue" or is_dialogue(it.key, it.style.lines if it.style else 1):
                self._note_dialog(it.rect, now)
                if not any(_rect_overlap(it.rect, b) > 0.8 for b in self._dialog_boxes):
                    self._dialog_boxes = (self._dialog_boxes + [tuple(it.rect)])[-12:]
        if self.community is not None:
            self.community.note(it.key for it in result.items if DUP not in it.key
                                if it.translation and not it.live and not it.stuck and it.translation != it.key
                                and it.progress is None)
        tnow = time.monotonic()
        for it in result.items:
            if it.translation and not it.live and it.progress is None:
                self._recent[it.key] = (it.rect, it.style.lines if it.style else 1, tnow)
        if self.cutscenes is not None and changed and len(result.items) <= self.CROWDED:
            try:  # se aprende de las frases que pasan solas (cinemáticas) para la próxima vez
                self.cutscenes.observe([it for it in result.items if DUP not in it.key
                                        and (not it.instant or self._cine_whole(it.key))], cine_small if cine_small is not None else self._cine_gray(frame),
                                       result.frame_rect, tnow, self.input_watch, covered)
                self.cutscenes.save()
            except Exception:
                log.debug("Memoria de cinemáticas: fallo al aprender", exc_info=True)
        self._note_drawn(result.items, tnow)
        self._book_images(result.items, frame)
        if changed:
            self._drop_replaced(prev_step, cur, frame, result.items)
        self._last_items = result.items
        result.drop = [k for k in self._take_dropped() if k not in {it.key for it in result.items}]
        self._debug_note(frame, result, changed, detected if changed else ())
        if not any(it.translation is None and not it.stuck for it in result.items):
            self._offline_step(time.monotonic())   # nada pendiente de traducir: un momento para repasar cinemáticas
        return result

    def _debug_note(self, frame: Frame, result: StepResult, changed: bool, detected=(), extra: str = "") -> None:
        """Grabación de depuración: guarda esta imagen con lo leído, lo descartado y lo que se pone."""
        rec = self.debug
        if rec is None:
            return
        if rec.closed:
            self.debug = None
            return
        self._dbg_events += self._debug_events(result)
        if self._dbg_events:
            changed = True   # algo raro: esta imagen se guarda
        if not rec.due(changed):
            return
        cine = ""
        if self.cutscenes is not None:
            try:
                cine = "cinemática en marcha" if self.cutscenes.armed(time.monotonic()) else ""
            except Exception:
                pass
        status = ", ".join(s for s in (cine, "la captura ve el overlay" if self._sees_self(time.monotonic()) else "",
                                       result.error) if s)
        if result.drop:
            extra = (extra + "  " if extra else "") + "Se quitan: " + "; ".join(repr(k[:60]) for k in result.drop)
        result.debug_seq = rec.note(frame.image, (frame.left, frame.top), changed=changed, items=result.items,
                                    skipped=self._dbg_skip if changed else (), ocr=[(d[0], d[1]) for d in detected],
                                    status=status, extra=extra, events=self._dbg_events)
        if result.debug_seq is not None:
            self._dbg_events = []

    def _debug_events(self, result: StepResult) -> list:
        """Lo que se nota como "raro" aunque pase poco: una traducción que tarda en salir (se ve el inglés), que se
        mueve o salta estando ya puesta, que cambia de texto o que se va y vuelve enseguida."""
        now = time.monotonic()
        st = self._dbg_state
        events = []
        present = set()
        for it in result.items:
            k = it.key
            present.add(k)
            first = st["first"].setdefault(k, now)
            shown = bool(it.translation) and it.translation != k and not it.stuck
            if not shown:
                continue
            if k not in st["shown"]:
                st["shown"][k] = (it.translation, tuple(it.rect))
                gone = st["gone"].pop(k, None)
                if gone is not None and now - gone < 1.5:
                    events.append(("hueco", f"↺ «{k[:50]}» se fue y volvió en {now - gone:.1f} s"))
                elif now - first >= 1.0 and not getattr(it, "instant", False):
                    events.append(("tarde", f"⏱ «{k[:50]}» tardó {now - first:.1f} s en traducirse"))
                continue
            tr, rect = st["shown"][k]
            h = max(1, rect[3])
            moved = max(abs(a - b) for a, b in zip(rect[:2], tuple(it.rect)[:2]))
            if moved > max(6, 0.3 * h):
                events.append(("salto", f"↕ «{k[:50]}» se movió {moved} px"))
            if tr != it.translation and not it.provisional:
                events.append(("cambio", f"✎ «{k[:40]}»: «{(tr or '')[:40]}» → «{it.translation[:40]}»"))
            st["shown"][k] = (it.translation, tuple(it.rect))
        if result.changed:
            for k in [k for k in st["shown"] if k not in present]:
                del st["shown"][k]
                st["gone"][k] = now
            for k in [k for k in st["first"] if k not in present]:
                del st["first"][k]
            st["gone"] = {k: t for k, t in st["gone"].items() if now - t < 3.0}
        return events

    def _drop_replaced(self, prev, cur, frame: Frame, items: list) -> None:
        """Lo que estaba traducido y esta lectura ya no ve, si en su sitio la imagen ha cambiado del todo (otra
        pantalla, el menú se cerró): su traducción se quita ya, sin esperar a otra lectura (si no, se quedaba un
        momento flotando sobre la pantalla nueva)."""
        if prev is None or cur is None or prev.shape != cur.shape or not self._last_items:
            return
        if self._sees_self(time.monotonic()):
            return   # la captura ve nuestra traducción: lo que cambia ahí puede ser ella misma
        present = {it.key for it in items}
        fw = max(1, frame.image.shape[1])
        sc = cur.shape[1] / fw
        H, W = cur.shape[:2]
        for it in self._last_items:
            if it.key in present or not it.translation:
                continue
            x, y, w, h = it.rect
            x0, y0 = max(0, int((x - frame.left) * sc)), max(0, int((y - frame.top) * sc))
            x1, y1 = min(W, int((x - frame.left + w) * sc) + 1), min(H, int((y - frame.top + h) * sc) + 1)
            if x1 - x0 < 2 or y1 - y0 < 2:
                continue
            a = prev[y0:y1, x0:x1].astype(np.int16)
            b = cur[y0:y1, x0:x1].astype(np.int16)
            if float(np.abs(a - b).mean()) > 40 and it.key not in self._dropped:
                self._dropped.append(it.key)

    def _book_images(self, items: list, frame: Frame) -> None:
        """Libro de traducciones: la imagen de cada frase (tal como salió en el juego) se guarda la primera vez
        que se ve ya traducida; y el libro se guarda en disco de vez en cuando."""
        book = getattr(self.service, "book", None)
        if book is None:
            return
        try:
            book.maybe_reload()
            H, W = frame.image.shape[:2]
            for it in items:
                if not it.translation or it.live or it.stuck or it.provisional or it.translation == it.key:
                    continue
                if not book.needs_image(it.key):
                    continue
                x, y, w, h = it.rect
                x0, y0 = max(0, int(x - frame.left) - 4), max(0, int(y - frame.top) - 4)
                x1, y1 = min(W, int(x - frame.left + w) + 4), min(H, int(y - frame.top + h) + 4)
                if x1 - x0 > 8 and y1 - y0 > 6:
                    book.attach_image(it.key, frame.image[y0:y1, x0:x1].copy())
            book.save()
        except Exception:
            log.debug("Libro de traducciones: fallo al guardar", exc_info=True)

    def _note_vanished(self, present: set) -> None:
        """Frases de diálogo que se han ido de la pantalla sin llegar a traducirse (cinemática muy rápida): se
        traducen igual, para dejarlas a un lado el tiempo de leerlas. Solo las que estaban enteras (leídas igual
        dos veces), no un trozo a medio escribir."""
        now = time.monotonic()
        for it in self._last_items:
            k = it.key
            if k in present or it.stuck or it.progress is not None or it.instant or it.live:
                continue
            if it.translation is not None:
                # llegó a salir, pero ¿dio tiempo a leerla? (unas 25 letras por segundo, y al menos medio segundo)
                shown = now - self._drawn_at.get(k, now)
                if it.translation == k or not self._unattended(now) or shown >= max(0.5, min(2.0, len(it.translation) / 25)):
                    continue
            elif self._seen.get(k, 0) < 2 and k not in self._early:
                continue
            if len(plain_text(k).split()) < 3:
                continue
            lines = it.style.lines if it.style is not None else 1
            if not (it.role == "dialogue" or is_dialogue(plain_text(k), lines)):
                continue
            if any(p.startswith(plain_text(k)[: max(6, len(k) // 2)]) for p in present):
                continue   # sigue escribiéndose (la versión más larga está en pantalla)
            self._late.setdefault(k, (it.speaker, now))
        for k in [k for k, (_, t) in self._late.items() if now - t > 10.0]:
            del self._late[k]

    def _translate_late(self, now: float) -> list:
        if not self._late:
            return []
        want = [k for k in self._late if k not in self._translations][:4]
        if want and now >= self._retry_after:
            try:
                self._translations.update(self.service.translate(want))
            except TranslationError:
                pass
        out = []
        for k in [k for k in self._late if k in self._translations]:
            speaker, _ = self._late.pop(k)
            tr = self._translations[k]
            if tr and tr != k:
                out.append((k, tr, speaker))
        return out

    def _note_drawn(self, items: list, now: float) -> None:
        drawn = [it for it in items if it.translation and it.translation != it.key and not it.stuck]
        self._drawn_at = {it.key: self._drawn_at.get(it.key, now) for it in drawn}
        for it in drawn:
            x, y, w, h = it.aside or it.rect
            pad = max(3, int(h) // 10)
            box = (x - pad, y - pad, w + 2 * pad, h + 2 * pad)
            if it.aside:   # el overlay puede ensancharla (hasta 1,6 veces) si la traducción no cabe
                box = (x - pad, y - pad, int(w * 1.6) + 2 * pad, int(h * 1.15) + 2 * pad)
            plate = None if it.aside else self._plates.get(it.key)
            if plate is not None and len(plate) > 2 and plate[2] is not None and len(plate[2]) == 4:
                px, py, pw, ph = (int(v) for v in plate[2])
                x0, y0 = min(box[0], px), min(box[1], py)
                box = (x0, y0, max(box[0] + box[2], px + pw) - x0, max(box[1] + box[3], py + ph) - y0)
            self._drawn_boxes[it.key] = (box, bool(it.aside), now)
        self._drawn_boxes = {k: v for k, v in self._drawn_boxes.items() if now - v[2] < self.DRAWN_LINGER}

    # ------------------------------------------------------------ cinemáticas
    REVIEW_STILL = 0.3    # s entre imágenes del repaso con la pantalla quieta...
    REVIEW_MOVING = 0.8   # ... y en movimiento (en muchos juegos el mundo no para nunca)
    REVIEW_WAIT = 30.0    # s que se esperan las traducciones que llegan después («de golpe»)

    def _offline_step(self, now: float) -> None:
        """Repaso, con calma, de una cinemática que pasó demasiado deprisa: se lee con el OCR cada imagen guardada
        (una por paso; con la pantalla en movimiento, más espaciadas para no retrasar lo que pasa ahora), se juntan
        sus frases y se traducen todas. La próxima vez que pase, todas sus frases saldrán traducidas al instante."""
        if self.cutscenes is None:
            return
        still = now - self._last_change_t >= 2.0
        if now - self._offline_at < (self.REVIEW_STILL if still else self.REVIEW_MOVING):
            return
        if self.cutscenes.busy(now):
            return   # está pasando una cinemática: ahora importa lo que hay en pantalla
        job = self._offline_job
        if job is None:
            job = self.cutscenes.take_job(now)
            if job is None:
                return
            job["i"], job["found"] = 0, []
            self._offline_job = job
        self._offline_at = now
        try:
            if job["i"] < len(job["frames"]):
                # las imágenes en las que el diálogo no ha cambiado se pasan rápido: varias de una vez
                end = time.monotonic() + 0.12
                while job["i"] < len(job["frames"]) and not self._offline_read(job) and time.monotonic() < end:
                    pass
            else:
                self._offline_finish(job)
        except Exception:
            log.debug("No se pudo repasar la cinemática", exc_info=True)
            self._offline_job = None

    def _offline_read(self, job: dict) -> bool:
        """Una imagen del repaso. Devuelve si ha hecho falta leerla con el OCR."""
        import cv2

        from .cutscene import MIN_CHARS, SCALE
        from .speech import is_dialogue

        t, jpg, fr, *rest = job["frames"][job["i"]]
        covered = rest[0] if rest else ()
        job["i"] += 1
        img, small = job.pop("next", None) or _decode_small(jpg, SCALE)
        if img is None:
            return False
        frame = Frame(img, fr[0], fr[1], tuple(fr))
        band = self._review_band(job, frame)
        grown: list[tuple] = []
        if band is not None:   # solo la franja del diálogo (y si es igual que la última que se leyó, ni eso)
            y0, y1 = band
            rows = slice(int(y0 * SCALE), int(y1 * SCALE))
            strip = small[rows]
            ink = _ink(strip)
            grown = job.setdefault("grown", [])
            if job["i"] < len(job["frames"]) and not covered:
                # La frase se está escribiendo: si la imagen siguiente tiene todas estas letras (y alguna más), se lee
                # solo la última, con la frase entera. De estas se aprende cuándo empezó y cuándo terminó
                after = job["frames"][job["i"]]
                job["next"] = _decode_small(after[1], SCALE)
                nxt = job["next"][1]
                if nxt is not None and nxt.shape == small.shape and not (len(after) > 3 and after[3]):
                    lost = ink & ~cv2.dilate(_ink(nxt[rows]).astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
                    if np.count_nonzero(lost) <= 0.04 * np.count_nonzero(ink):
                        grown.append((t, ink))
                        return False
            job["grown"] = []
            empty = job.get("empty_t")
            if empty is not None and t - empty < 0.7:
                return False   # sin texto hace un momento (solo se mueve el dibujo): no hace falta mirar cada imagen
            prev = job.get("strip")
            if prev is not None and prev.shape == strip.shape and changed_amount(prev, strip, 8) < 3.0:
                last = job.get("strip_t")
                job["found"] += [(t, *f[1:]) for f in job["found"] if f[0] == last]
                job["strip_t"] = t
                return False
            job["strip"], job["strip_t"] = strip, t
            sub = Frame(img[y0:y1], fr[0], fr[1] + y0, tuple(fr))
            read = self._ocr(sub, scale_hint=1.0)   # son pocas lecturas: a tamaño real, que se lee mejor
            job["empty_t"] = None if read else t
        else:
            read = self._ocr(frame)
        for text, rect, st in read:
            k = normalize(text)
            if 2 <= len(k) < MIN_CHARS and not any(_rect_overlap(rect, c) > 0.2 for c in covered):
                job.setdefault("short", []).append((t, k, rect))   # primeras letras: cuándo empezó a salir
            # (en la franja del diálogo, una frase vale aunque el OCR no haya visto el punto final)
            speech = is_dialogue(k, st.lines if st is not None else 1) or (band is not None and len(k.split()) >= 4)
            if len(k) < MIN_CHARS or not speech:
                continue
            # Solo el texto del juego: lo que estaba debajo de nuestra traducción (si la captura la veía) y lo que ya
            # está en español (nuestra traducción leída por el OCR) no es una frase de la cinemática
            if any(_rect_overlap(rect, c) > 0.2 for c in covered):
                continue
            if (self._is_own_output(k) or already_in(plain_text(k), self.cfg.target_lang, self.cfg.source_lang)
                    or self._contains_own(k)):
                continue
            job["found"].append((t, k, rect, st, small, tuple(fr)))
            if grown:
                x, w = int((rect[0] - fr[0]) * SCALE), int(rect[2] * SCALE)
                y, h = int((rect[1] - fr[1] - band[0]) * SCALE), int(rect[3] * SCALE)
                box = (slice(max(0, y), y + h), slice(max(0, x), x + w))
                total = np.count_nonzero(ink[box])
                seen = [(at, np.count_nonzero(m[box])) for at, m in grown]
                begin = next((at for at, n in seen if n > max(6, 0.02 * total)), t)
                full = next((at for at, n in seen if n >= 0.985 * total), t)
                job.setdefault("typed", {})[k] = (t, begin, full)
        return True

    def _review_band(self, job: dict, frame: Frame) -> tuple[int, int] | None:
        """Franja (desde, hasta, en px de la imagen) en la que salieron las frases de esta cinemática, con sitio para una
        línea más por arriba y dos por debajo. None = no se sabe: se lee la imagen entera."""
        shots = [self.cutscenes.shots[s] for s in job["run"] if s in self.cutscenes.shots]
        if not shots:
            return None
        h = frame.image.shape[0]
        line = max(s.rect[3] / max(1, int(s.style.get("lines", 1) or 1)) for s in shots)
        y0 = max(0, int(min(s.rect[1] for s in shots) - frame.top - 1.2 * line))
        y1 = min(h, int(max(s.rect[1] + s.rect[3] for s in shots) - frame.top + 2.2 * line))
        return (y0, y1) if 16 <= y1 - y0 < 0.6 * h else None

    def _contains_own(self, text: str) -> bool:
        """¿Lleva dentro una traducción nuestra? (el OCR la juntó con el texto del juego: "La noche del… Nobody")"""
        low = _MARKER.sub(" ", plain_text(text)).lower()
        recent = [v for k, v in list(self._translations.items())[-400:] if v != k and len(v) >= 12]
        for v in recent:
            v = _MARKER.sub(" ", plain_text(v)).lower()
            m = SequenceMatcher(None, low, v, autojunk=False).find_longest_match(0, len(low), 0, len(v))
            if m.size >= max(12, int(0.6 * len(v))):
                return True
        return False

    def _offline_finish(self, job: dict) -> None:
        from .cutscene import BACKLOG_BEFORE, BACKLOG_EVERY

        from .cutscene import grows_into

        lines: list[dict] = []
        for t, k, rect, st, small, fr in sorted(job["found"], key=lambda f: f[0]):
            for ln in reversed(lines[-6:]):
                # la misma frase, más (o menos) escrita: "Ayer fui" → "Ayer fui a mi casa" (con errores del OCR)
                same = (k == ln["key"] or grows_into(ln["key"], k) or grows_into(k, ln["key"])
                        or SequenceMatcher(None, k, ln["key"]).ratio() >= 0.86)
                if same and _rect_overlap(ln["rect"], rect) > 0.5 and t - ln["t_last"] <= 4.0:
                    if len(k) > len(ln["key"]):   # la misma frase, más escrita
                        ln.update(key=k, rect=rect, st=st, small=small, frame=fr, t_full=t)
                    ln["t_last"] = t
                    break
            else:
                lines.append({"key": k, "rect": rect, "st": st, "small": small, "frame": fr, "t": t, "t_full": t,
                              "t_last": t})
        # Lo de antes de que empezara (se repasan unos segundos antes por si la primera frase pasó muy deprisa) solo
        # cuenta si sale donde salen las frases de la cinemática: no las pantallas de carga ni los menús de antes
        start = job["t0"] + BACKLOG_BEFORE
        areas = [self.cutscenes.shots[s].rect for s in job["run"] if s in self.cutscenes.shots]
        if areas:
            lines = [ln for ln in lines if ln["t"] >= start - 0.5
                     or any(_rect_overlap(ln["rect"], a) > 0.5 for a in areas)]
        missing = [ln["key"] for ln in lines if ln["key"] not in self._translations]
        if missing:
            self._translations.update(self.service.cached(missing))
            missing = [k for k in missing if k not in self._translations]
        if missing:
            try:
                self._translations.update(self.service.translate(missing))
            except TranslationError as exc:
                log.info("Repaso de la cinemática: no se pudo traducir (%s); se intentará más tarde", exc)
                job.pop("i", None)
                self.cutscenes.jobs.append(job)   # se vuelve a intentar más tarde
                self._offline_job = None
                return
            # con «de golpe» la traducción solo se ha pedido y llega después: se espera, no se pierde la frase
            now = time.monotonic()
            if (any(k not in self._translations for k in missing)
                    and now - job.setdefault("asked", now) < self.REVIEW_WAIT):
                return
        times = sorted(f[0] for f in job["frames"])
        for ln in lines:
            read_t, begin, full = job.get("typed", {}).get(ln["key"], (None, 0.0, 0.0))
            if read_t is not None and ln["t"] - 0.01 <= read_t <= ln["t_last"] + 0.01:
                ln["t"], ln["t_full"] = min(ln["t"], begin), max(begin, full)
            # empezó a salir antes de tener MIN_CHARS letras: sus primeras letras ("The", "The ni") ya estaban
            starts = [t for t, k, r in job.get("short", ())
                      if ln["t"] - 4.0 <= t < ln["t"] and _rect_overlap(r, ln["rect"]) > 0.3
                      and ln["key"].startswith(k[: max(1, len(k) - 1)])]
            if starts:
                ln["t"] = min(starts)
        done = []
        for ln in lines:
            # lo que estuvo en pantalla: hasta la primera imagen guardada en la que ya no estaba (se guardan cuando
            # la pantalla cambia, y que se vaya la frase es un cambio)
            after = next((t for t in times if t > ln["t_last"] + 1e-6), ln["t_last"] + BACKLOG_EVERY)
            ln["shown"] = after - ln["t"]
        for ln in lines:
            tr = self._translations.get(ln["key"])
            if not tr or tr == ln["key"]:
                continue
            item = TranslatedItem(ln["key"], ln["key"], tr, ln["rect"], ln["st"], role="dialogue")
            done.append({"item": item, "small": ln["small"], "frame": ln["frame"], "t": ln["t"],
                         "dur": max(0.0, ln["t_full"] - ln["t"]), "shown": ln["shown"]})
        self.cutscenes.apply_offline(job, done)
        self._offline_job = None

    def _cine_gray(self, frame: Frame) -> np.ndarray:
        import cv2

        from .cutscene import SCALE

        gray = cv2.cvtColor(np.ascontiguousarray(frame.image[..., :3]), cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_AREA)

    def _cine_watch(self, frame: Frame, small: np.ndarray, covered: list | None = None) -> StepResult | None:
        """Frases de cinemáticas recordadas que están saliendo ahora: se pone ya su traducción guardada, ENTERA,
        y se borran ya las letras del juego (también las que aún no han salido). Mientras se reconozcan no hace
        falta OCR; cada segundo se lee igualmente para comprobar que no es otra frase."""
        frame_rect = (frame.left, frame.top, frame.image.shape[1], frame.image.shape[0])
        now = time.monotonic()
        try:
            hits = self.cutscenes.watch(small, frame_rect, now, covered or ())
        except Exception:
            log.debug("Memoria de cinemáticas: fallo al buscar", exc_info=True)
            hits = []
        missing = [h.key for h in hits if h.key not in self._translations]
        if missing:
            self._translations.update(self.service.cached(missing))
            missing = [k for k in missing if k not in self._translations]
        if missing and getattr(self.service, "defer_fast", False) and now >= self._retry_after:
            try:   # recordada pero sin traducir (se fue antes de que llegara): se pide ya, sin esperar al OCR
                self._translations.update(self.service.translate(missing))
            except TranslationError:
                pass
        had = bool(self._cine_prev)
        self._cine_hits = {h.key: h for h in hits if self._translations.get(h.key)}
        released = self._cine_prev - set(self._cine_hits)
        self._cine_prev = set(self._cine_hits)
        if released:
            # Frase de la cinemática que ya ha terminado: se quita ya. Si la captura nos ve, debajo de nuestra
            # traducción no se ve si el juego cambió (la imagen parece quieta): se vuelve a leer lo que hay.
            self._last_items = [it for it in self._last_items if not (it.instant and it.key in released)]
            self._dropped.extend(released)
            self._last_small = None
        if not self._cine_hits:
            return None   # sin frases reconocidas: lectura normal
        if not had:
            self._cine_since = now
        if now - max(self._last_ocr, self._cine_since) >= 1.0:
            return None   # cada segundo se comprueba con el OCR que es esa frase y no otra
        items = self._with_cine(list(self._last_items))
        if self.make_plates:
            self._attach_plates(items, frame)
        if self.track_templates:
            self._attach_templates(items, frame)
        self._note_drawn(items, now)
        try:   # también son parte de la cinemática que está pasando (si no, se guardaba cortada)
            self.cutscenes.observe([it for it in items if it.instant and self._cine_whole(it.key)], small, frame_rect, now, self.input_watch,
                                   covered or ())
        except Exception:
            log.debug("Memoria de cinemáticas: fallo al aprender", exc_info=True)
        self._last_items = items
        return StepResult(items=items, changed=True, source_rect=frame.source_rect, live_note=self.live_note,
                          capture_method=getattr(self.grabber, "using", ""), frame_rect=frame_rect,
                          requests=self.service.stats.requests, improving=self.service.pending_upgrades,
                          drop=[k for k in self._take_dropped() if k not in {it.key for it in items}])

    def _cine_whole(self, key: str) -> bool:
        """¿La frase reconocida ya ha salido entera? (con las primeras letras aún podría ser otra)"""
        h = self._cine_hits.get(key)
        return h is not None and not h.typing

    def _with_cine(self, items: list[TranslatedItem]) -> list[TranslatedItem]:
        """Las frases reconocidas de la cinemática, enteras, en lugar de lo que haya en su sitio."""
        hits = list(self._cine_hits.values())
        out = [it for it in items if it.key not in self._cine_hits
               and not any(_rect_overlap(it.rect, h.rect) > 0.3 for h in hits)]
        old = {it.key: it for it in items}
        now = time.monotonic()
        for h in hits:
            prev = old.get(h.key)
            st = prev.style if (prev is not None and prev.style is not None) else _style_from(h.style)
            if prev is None or prev.style is None:
                if not self._line_sizes and self.cutscenes is not None:   # lo aprendido otros días
                    self._line_sizes = {s.key: (s.rect[0], s.rect[1], float(s.style["line_h"]))
                                        for s in list(self.cutscenes.shots.values())[-40:] if s.style.get("line_h")}
                self._even_size(h.rect, st)
            if st.erase_mask is None or st.erase_mask.shape[1::-1] != tuple(h.rect[2:]):
                st.erase_mask = self.cutscenes.letters_mask(h.sid, (int(h.rect[2]), int(h.rect[3]))) if h.sid else None
            out.append(TranslatedItem(h.key, h.key, self._translations[h.key], tuple(h.rect), st, role="dialogue",
                                      dialog_id=h.key, started=prev.started if prev is not None else now,
                                      instant=True))
        return out

    def _cine_keys(self, keys: list[str], detected) -> dict[str, float | None]:
        """Lo que lee el OCR de una frase de cinemática a medio escribir ("Well... we") es esa frase: misma clave
        (la traducción no cambia ni parpadea). Si el OCR lee otra frase en su sitio, manda el OCR."""
        hits = getattr(self, "_cine_hits", None) or {}
        out: dict[str, float | None] = {}
        if not hits:
            return out
        from ..fan.pack import normalize_key

        now = time.monotonic()
        for n, (k, (_, rect, _st)) in enumerate(zip(keys, detected)):
            for hk, h in hits.items():
                if _rect_overlap(rect, h.rect) <= 0.3:
                    continue
                if k == hk:
                    out[k] = None
                    break
                nk, nh = normalize_key(k), normalize_key(hk)
                # lo que lee el OCR tiene que ser el principio de esa frase (con algún error de letra, como mucho)
                if len(nk) >= 3 and SequenceMatcher(None, nk, nh[:len(nk)]).ratio() >= 0.8:
                    keys[n] = hk
                    out[hk] = None
                elif (len(nk) >= 3 and _covered(rect, h.rect) >= 0.7
                      and SequenceMatcher(None, nk, nh, autojunk=False).find_longest_match(0, len(nk), 0, len(nh)).size
                      >= 0.75 * len(nk)):
                    keys[n] = hk   # otra línea de la misma frase, leída suelta ("What other ch")
                    out[hk] = None
                else:
                    self.cutscenes.reject(hk, now)   # es otra frase: manda el OCR
                    self._cine_hits.pop(hk, None)
                break
        return out

    def _stable_marks(self, keys: list[str], detected) -> list[str]:
        """La misma frase siempre con la misma clave, aunque una lectura vea las palabras de color o la letra de la
        tecla y la siguiente no (fondo animado, texto que parpadea…). Si no, cada lectura sería "otra" frase con
        otra traducción, y la traducción cambiaría sin parar.

        Vale la versión que más veces se ha leído (un color de verdad sale casi siempre; el ruido del fondo, de vez
        en cuando y cada vez en otra palabra). Para cambiar de versión, la nueva tiene que haberse leído claramente
        más veces. A igualdad, la que tiene más información ("{information}", "[Q]" mejor que "[*]")."""
        out = []
        for k, (_, _r, st) in zip(keys, detected):
            base = _MARKER.sub("[*]", plain_text(k))
            info = k.count("{") + sum(1 for m in _MARKER.findall(k) if m != "[*]")
            memo = self._mark_memo.get(base)
            if memo is None:
                memo = self._mark_memo[base] = {"chosen": k, "seen": {}}
            seen = memo["seen"]
            got = seen.get(k)
            seen[k] = (got[0] + 1 if got else 1, list(st.highlights) if st is not None else [], info)
            chosen = memo["chosen"]
            cn, _cc, ci = seen.get(chosen, (0, [], 0))
            n, _c, i = seen[k]
            if k != chosen and (n >= cn + 2 or (n >= cn and i > ci and cn <= 1)):
                memo["chosen"] = chosen = k
            colors = seen[chosen][1]
            if st is not None and chosen != k:
                st.highlights = list(colors)
            out.append(chosen)
        if len(self._mark_memo) > 800:
            for old in list(self._mark_memo)[:300]:
                del self._mark_memo[old]
        return out

    def _reuse_moved(self, keys: list[str], detected) -> list[str]:
        """Un texto ya traducido que se desplaza no es un texto nuevo: si el OCR lo lee algo distinto mientras
        se mueve ("Gamep1ay", un trozo cortado…), se sigue usando el mismo texto y su traducción, sin volver a
        traducir ni poner una traducción provisional."""
        now = time.monotonic()
        self._recent = {k: v for k, v in self._recent.items() if now - v[2] < 3.0}
        if not self._recent:
            return keys
        present = set(keys)
        out = []
        for k, (_, rect, st) in zip(keys, detected):
            if k in self._translations or k in self._recent or len(k) < 4:
                out.append(k)
                continue
            out.append(self._moved_from(k, rect, st.lines if st is not None else 1, present) or k)
        return out

    def _moved_from(self, key: str, rect, lines: int, present: set) -> str | None:
        x, y, w, h = rect
        digits = _NUMBERS.findall(key)
        best, best_r = None, 0.6
        bad_new = unknown_ratio(plain_text(key), self.cfg.source_lang)
        for other, (orect, olines, _) in self._recent.items():
            if other in present or other not in self._translations or olines != lines:
                continue
            # ¿Esta lectura es claramente peor que la que ya se tradujo ahí? (ruido, letras animadas, texto girado:
            # "A Sir ang Tal?" por "A Strange Tale"): entonces es el mismo texto mal leído, no uno nuevo
            bad_old = unknown_ratio(plain_text(other), self.cfg.source_lang)
            garbled = bad_new is not None and bad_old is not None and bad_new - bad_old >= 0.25
            ox, oy, ow, oh = orect
            tol = 0.35 if garbled else 0.15
            if not (abs(w - ow) <= tol * max(w, ow) and abs(h - oh) <= tol * max(h, oh)):
                continue
            d = ((x - ox) ** 2 + (y - oy) ** 2) ** 0.5
            if d > 10 * max(h / max(1, lines), oh / max(1, olines)) + 2:
                continue  # muy lejos: otro texto
            if _NUMBERS.findall(other) != digits or _markup(other) != _markup(key):
                continue
            # En el mismo sitio, solo si es casi igual (el OCR leyó alguna letra distinta: "demo" / "dem0") y no
            # es una frase que se está escribiendo (una empieza por la otra: eso es texto nuevo que crece).
            need = 0.6 if garbled else (0.8 if d > 2 else 0.86)
            if d <= 2 and (other.startswith(key) or key.startswith(other)) and not garbled:
                continue
            m = SequenceMatcher(None, other.lower(), key.lower())
            if m.real_quick_ratio() < max(best_r, need) or m.quick_ratio() < max(best_r, need):
                continue
            r = m.ratio()
            if r >= max(best_r, need):
                best, best_r = other, r
        return best

    def _attach_templates(self, items: list[TranslatedItem], frame: Frame) -> None:
        """Foto de cada texto traducido sacada de esta misma imagen (la que leyó el OCR), para el rastreador."""
        import cv2

        from .tracker import TRACK_SCALE

        s = TRACK_SCALE
        todo = [it for it in items if it.translation and it.style is not None][:40]
        self._templates = {}
        if not todo:
            return
        gray = cv2.cvtColor(np.ascontiguousarray(frame.image[..., :3]), cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        H, W = small.shape[:2]
        for it in todo:
            x, y, w, h = it.rect
            rx, ry = int((x - frame.left) * s), int((y - frame.top) * s)
            rw, rh = max(1, int(w * s)), max(1, int(h * s))
            if rw >= 8 and rh >= 6 and rx >= 0 and ry >= 0 and rx + rw <= W and ry + rh <= H:
                tpl = small[ry:ry + rh, rx:rx + rw].copy()
                if float(tpl.std()) > 8:
                    it.style.track_tpl = tpl
                    self._templates[it.key] = tpl

    def _watch_mouths(self, frame: Frame) -> None:
        from .speech import MouthWatcher

        if self._mouths is None:
            self._mouths = MouthWatcher()
        small = getattr(self, "_pending_small", None)
        if small is None:
            return
        sx = small.shape[1] / float(frame.image.shape[1])
        sy = small.shape[0] / float(frame.image.shape[0])
        exclude, cut = [], None
        for it in self._last_items:
            x, y, w, h = it.rect
            m = max(4.0, h * 0.5)
            exclude.append((int((x - frame.left - m) * sx), int((y - frame.top - m) * sy),
                            int((w + 2 * m) * sx) + 1, int((h + 2 * m) * sy) + 1))
            if it.role == "dialogue":
                top = int((y - frame.top - h * 0.6) * sy)  # el cuadro de diálogo empieza un poco más arriba
                cut = top if cut is None else min(cut, top)
        self._mouths.observe(small, exclude, cut)

    def _annotate_speech(self, items: list[TranslatedItem], detected) -> None:
        """Marca qué es diálogo, de qué personaje es y si se le veía hablar (para leerlo en voz alta)."""
        from .speech import DialogueRoots, MouthWatcher, find_speaker, is_dialogue

        if self._roots is None:
            self._roots = DialogueRoots()
        if self._mouths is None:
            self._mouths = MouthWatcher()
        now = time.monotonic()
        labels = [(it.key, it.rect) for it in items if not is_dialogue(it.key, it.style.lines if it.style else 1)]
        for it in items:
            lines = it.style.lines if it.style else 1
            if not is_dialogue(it.key, lines):
                continue
            it.role = "dialogue"
            it.dialog_id = self._roots.root(it.key, now)
            it.started = self._roots.started.get(it.dialog_id, now)
            it.speaker = find_speaker(it.rect, labels)
            end = max(self._roots.last_change.get(it.dialog_id, now), it.started + 0.6)
            it.talking = self._mouths.talking_between(it.started, end)
            for other in items:
                if other.key == it.speaker:
                    other.role = "name"

    def _attach_plates(self, items: list[TranslatedItem], frame: Frame) -> None:
        """Fondo del juego sin las letras originales, para pintar encima la traducción sin recuadro."""
        from .plate import busy, clean_plate

        now = time.monotonic()
        # Si la captura ve nuestras traducciones, en lo que está (o acaba de estar, mientras se desvanece) dibujado
        # la imagen enseña NUESTRO fondo y nuestra letra: un fondo sacado de ahí llevaría restos de la traducción
        # anterior y, repetido, se iría emborronando. Ahí solo vale un fondo sacado antes, con la imagen limpia.
        dirty = self._drawn_regions(now)
        keep = {k: v for k, v in self._plates.items() if len(v) > 5 and now - v[5] < PLATE_KEEP}
        for it in items:
            st = it.style
            if it.translation is None or st is None or it.aside:
                continue   # (puesta al lado del original: no lo tapa, no hace falta su fondo)
            region = it.rect
            for ix, iy, iw, ih in (st.inline_rects if st.inline_imgs else ()):
                # los iconos de dentro de la frase pueden ser más altos que las letras: también se borran enteros
                x0, y0 = min(ix, region[0]), min(iy, region[1])
                x1, y1 = max(ix + iw, region[0] + region[2]), max(iy + ih, region[1] + region[3])
                region = (x0, y0, x1 - x0, y1 - y0)
            if st.icon_rect:
                # el icono también se borra del fondo: se vuelve a dibujar donde quepa el texto traducido
                ix, iy, iw, ih = st.icon_rect
                x0, y0 = min(ix, it.rect[0]), min(iy, it.rect[1])
                x1 = max(ix + iw, it.rect[0] + it.rect[2])
                y1 = max(iy + ih, it.rect[1] + it.rect[3])
                region = (x0, y0, x1 - x0, y1 - y0)
                lx, ly = ix - frame.left, iy - frame.top
                if lx >= 0 and ly >= 0 and lx + iw <= frame.image.shape[1] and ly + ih <= frame.image.shape[0]:
                    st.icon_img = np.ascontiguousarray(frame.image[ly:ly + ih, lx:lx + iw, :3]).copy()
                else:  # sin su imagen no se podría volver a dibujar: se deja el icono del juego como está
                    st.icon_rect, region = (), it.rect
            Hf, Wf = frame.image.shape[:2]
            if st.inline_rects:
                st.inline_imgs = []
                for ix, iy, iw, ih in st.inline_rects:
                    lx, ly = ix - frame.left, iy - frame.top
                    ok = lx >= 0 and ly >= 0 and lx + iw <= Wf and ly + ih <= Hf
                    st.inline_imgs.append(np.ascontiguousarray(frame.image[ly:ly + ih, lx:lx + iw, :3]).copy()
                                          if ok else None)
                if any(im is None for im in st.inline_imgs):
                    st.inline_imgs = []
            cached = self._plates.get(it.key)
            seen_self = any(_rect_overlap(b, region) > 0.05 for b in dirty)
            same = cached is not None and all(abs(a - b) <= (6 if seen_self else 3) for a, b in zip(cached[0], region))
            if seen_self and not same:
                # sin un fondo limpio de antes: la traducción va en su recuadro (opaco, tapa el original entero)
                st.plate = st.plate_rect = st.plate_alpha = None
                continue
            if same and (seen_self or _plate_still_valid(cached[1], cached[2], frame, cached[4])):
                _, plate, prect, bz, alpha = cached[:5]
            else:
                local = (region[0] - frame.left, region[1] - frame.top, region[2], region[3])
                erase = []
                if st.icon_rect:
                    ix, iy, iw, ih = st.icon_rect
                    erase.append((ix - frame.left, iy - frame.top, iw, ih))  # el icono, entero
                if st.inline_imgs:  # los de dentro de la frase se vuelven a dibujar dentro de la traducción
                    erase += [(ix - frame.left, iy - frame.top, iw, ih) for ix, iy, iw, ih in st.inline_rects]
                erase = erase or None
                extra = None
                if getattr(st, "erase_mask", None) is not None:
                    extra = (st.erase_mask, it.rect[0] - frame.left, it.rect[1] - frame.top)
                try:
                    got = clean_plate(frame.image, local, st.fg, st.bg, st.line_h, with_alpha=True, erase=erase,
                                      extra=extra)
                except Exception:
                    log.debug("No se pudo limpiar el fondo", exc_info=True)
                    got = None
                if got is None:
                    continue
                plate, (px, py, pw, ph), alpha = got
                prect, bz = (px + frame.left, py + frame.top, pw, ph), busy(plate)
            keep[it.key] = (region, plate, prect, bz, alpha, now)
            st.plate, st.plate_rect, st.plate_anchor, st.plate_busy = plate, prect, it.rect[:2], bz
            st.plate_alpha = alpha
        self._plates = keep

    # ------------------------------------------------ grabadora de cinemáticas
    REC_FAST = 1 / 15   # s entre imágenes mientras pasa (o puede estar pasando) una cinemática
    REC_SLOW = 0.25     # ... y el resto del tiempo

    def recording(self) -> bool:
        return self._recorder is not None and self._recorder.is_alive()

    def start_recorder(self) -> None:
        """Las cinemáticas se graban IMAGEN A IMAGEN, aparte de la lectura con OCR (que tarda unas décimas: entre
        lectura y lectura, una frase que estaba completa solo un momento no se veía nunca entera). Con su propia
        captura y en su propio hilo; las imágenes se repasan después con calma."""
        if self.cutscenes is None or self.recorder_grabber is None or self.recording():
            return
        self._rec_stop.clear()
        self._recorder = threading.Thread(target=self._record_loop, name="cine-recorder", daemon=True)
        self._recorder.start()

    def stop_recorder(self) -> None:
        self._rec_stop.set()
        if self._recorder is not None:
            self._recorder.join(timeout=2.0)
        self._recorder = None

    def _record_loop(self) -> None:
        import cv2

        try:
            grabber = self.recorder_grabber()
        except Exception:
            log.warning("No se pudo iniciar la grabación de cinemáticas", exc_info=True)
            return
        prev = None
        try:
            while not self._rec_stop.is_set():
                t0 = time.monotonic()
                cine = self.cutscenes
                fast = cine is not None and (cine.armed(t0) or cine.auto_running() or self._unattended(t0))
                period = self.REC_FAST if fast else self.REC_SLOW
                try:
                    active = self.active_provider is None or self.active_provider()
                    frame = grabber.grab() if active else None
                    if frame is not None and cine is not None:
                        if not frame.image.flags.writeable:
                            frame.image = frame.image.copy()
                        self._apply_mask(frame)
                        self._mask_toasts(frame)
                        self._mask_aside(frame)
                        img = frame.image
                        tiny = cv2.resize(cv2.cvtColor(np.ascontiguousarray(img[..., :3]), cv2.COLOR_BGR2GRAY),
                                          (max(1, img.shape[1] // 8), max(1, img.shape[0] // 8)),
                                          interpolation=cv2.INTER_AREA)
                        if prev is None or prev.shape != tiny.shape or int(
                                np.count_nonzero(cv2.absdiff(prev, tiny) > 8)) > 3:
                            cine.keep_frame(img, (frame.left, frame.top, img.shape[1], img.shape[0]), t0,
                                            self._drawn_regions(t0))
                        prev = tiny
                except Exception:
                    log.debug("Grabación de cinemáticas: fallo en una imagen", exc_info=True)
                rest = period - (time.monotonic() - t0)
                if rest > 0:
                    self._rec_stop.wait(rest)
        finally:
            try:
                grabber.close()
            except Exception:
                pass

    def close(self) -> None:
        self.stop_recorder()
        if self.cutscenes is not None:
            try:
                self.cutscenes.close()
            except Exception:
                log.debug("No se pudo guardar la memoria de cinemáticas", exc_info=True)
        if self.community is not None:
            self.community.close(2.0)  # último envío de lo traducido (sin esperar más de 2 s)
        self.grabber.close()
        self.service.close()
        book = getattr(self.service, "book", None)
        if book is not None:
            book.save(force=True)


# ---------------------------------------------------------------------- Qt
try:
    from PySide6.QtCore import QThread, Signal
except ImportError:  # pragma: no cover - permite usar el pipeline sin Qt
    QThread = object  # type: ignore[assignment,misc]
    Signal = None  # type: ignore[assignment]

if Signal is not None:
    class PipelineWorker(QThread):
        result = Signal(object)        # StepResult
        status = Signal(str)
        failed = Signal(str)

        def __init__(self, build_pipeline, interval_ms: int):
            """`build_pipeline(progress)` se llama dentro del hilo (mss y ONNX quieren su propio hilo;
            además puede descargar modelos de traducción, que tardan)."""
            super().__init__()
            self._build = build_pipeline
            self.interval_ms = max(150, int(interval_ms))
            self._stop = False
            self.pipeline: TranslationPipeline | None = None
            self.filter_own_output = False
            self.mask_provider = None
            self.active_provider = None
            self.debug = None            # DebugRecorder (grabación de depuración) o None

        def stop(self) -> None:
            self._stop = True

        def run(self) -> None:
            try:
                self.status.emit("Cargando motor OCR…")
                self.pipeline = self._build(self.status.emit)
                self.pipeline.mask_provider = self.mask_provider
                self.pipeline.active_provider = self.active_provider
                self.pipeline.ocr.warmup()
                self.pipeline.start_recorder()
            except Exception as exc:
                log.exception("No se pudo iniciar la traducción")
                self.failed.emit(str(exc))
                return
            try:
                while not self._stop:
                    t0 = time.perf_counter()
                    self.pipeline.filter_own_output = self.filter_own_output
                    self.pipeline.debug = self.debug
                    try:
                        res = self.pipeline.step()
                    except Exception as exc:
                        log.exception("Error en el pipeline")
                        res = StepResult(error=f"Error interno: {exc}")
                    if res is not None and not self._stop:
                        self.result.emit(res)
                    elapsed = (time.perf_counter() - t0) * 1000
                    # Texto nuevo esperando a confirmarse: se vuelve a leer enseguida en vez de esperar
                    # el intervalo completo (la traducción aparece antes)
                    hurry = self.pipeline.watching_dialog or (res is not None and not res.error and not res.paused
                             and any((it.translation is None and not it.stuck) or it.live or it.progress is not None
                                     for it in res.items))
                    cine = getattr(self.pipeline, "cutscenes", None) if self.pipeline is not None else None
                    if cine is not None and cine.armed(time.monotonic()):
                        remaining = 40 - elapsed   # cinemática ya vista en marcha: se mira muy a menudo (sin OCR)
                    else:
                        remaining = (100 if hurry else self.interval_ms) - elapsed
                    while remaining > 0 and not self._stop:
                        self.msleep(int(min(50, remaining)))
                        remaining -= 50
            finally:
                if self.pipeline is not None:
                    self.pipeline.close()
