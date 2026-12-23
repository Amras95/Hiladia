"""Motores OCR disponibles. Todos devuelven líneas con su caja en píxeles de la imagen."""
from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import logging
import os
import shutil
import threading
import time

import numpy as np

from ..platform import IS_WINDOWS
from .base import CJK_LANGS, OcrEngine, OcrLine
from .memory import ReadMemory

log = logging.getLogger(__name__)

READ_THREADS = 4   # hilos de CPU para leer la pantalla


def cv2_pad(img: np.ndarray, bottom: int, right: int, color) -> np.ndarray:
    import cv2

    return cv2.copyMakeBorder(img, 0, bottom, 0, right, cv2.BORDER_CONSTANT, value=color)


@contextlib.contextmanager
def _few_threads():
    """RapidOCR no deja elegir los hilos: por defecto usa uno por núcleo y, entre tarea y tarea, se quedan dando vueltas
    gastando CPU. Con un juego ocupando el procesador se estorban entre ellos y leer tarda hasta 5 veces más. Con pocos
    hilos, que esperan dormidos, tarda lo mismo o menos y le deja la CPU al juego."""
    try:
        from rapidocr_onnxruntime import utils
        original = utils.SessionOptions
    except (ImportError, AttributeError):   # otra versión de RapidOCR: se queda como venga
        yield
        return

    def options():
        opts = original()
        opts.intra_op_num_threads = min(READ_THREADS, os.cpu_count() or READ_THREADS)
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        return opts

    utils.SessionOptions = options
    try:
        yield
    finally:
        utils.SessionOptions = original


class RapidOcrEngine(OcrEngine):
    """PaddleOCR vía ONNX: offline, rápido en CPU, muy bueno con inglés y chino."""

    name = "rapidocr"
    reads_regions = True
    label = "RapidOCR (offline · inglés/chino)"

    def __init__(self):
        self._engine = None
        self._lock = threading.Lock()
        self._memory = ReadMemory()   # lo ya leído no se vuelve a reconocer
        self._memory_lock = threading.Lock()

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None

    def supports(self, lang: str) -> bool:
        return lang in ("auto", "en", "zh-CN", "zh-TW")

    def warmup(self) -> None:
        with self._lock:
            if self._engine is None:
                from rapidocr_onnxruntime import RapidOCR

                with _few_threads():
                    engine = RapidOCR()
                # Sin el clasificador de orientación: el texto de los juegos nunca está boca abajo, y el
                # clasificador a veces "gira" líneas largas normales (p. ej. la 2.ª línea de un diálogo),
                # que luego no se reconocen y desaparecen. Las versiones 1.2.x ignoran use_cls=False al
                # llamar, así que se desactiva aquí. Además lee ~20 % más rápido.
                if hasattr(engine, "use_angle_cls"):
                    engine.use_angle_cls = False
                self._engine = engine

    DET_MIN_SIDE = 736   # RapidOCR agranda la imagen hasta que su lado corto mida esto

    def recognize(self, image_bgr: np.ndarray) -> list[OcrLine]:
        self.warmup()
        h, w = image_bgr.shape[:2]
        if 0 < min(h, w) < self.DET_MIN_SIDE and max(h, w) >= 8:
            # Un trozo de la pantalla (lectura por zonas): en vez de dejar que RapidOCR lo agrande (una franja del
            # chat acababa 5 veces más grande: más lenta y leída distinto que la pantalla entera), se rellena con
            # su color de fondo hasta ese tamaño. Misma escala que la lectura entera: mismo resultado.
            edge = np.concatenate([image_bgr[0], image_bgr[-1], image_bgr[:, 0], image_bgr[:, -1]])
            color = [int(v) for v in np.median(edge.reshape(-1, image_bgr.shape[2]), axis=0)]
            image_bgr = cv2_pad(image_bgr, max(0, self.DET_MIN_SIDE - h), max(0, self.DET_MIN_SIDE - w), color)
        result = self._run(image_bgr)
        lines: list[OcrLine] = []
        for box, text, score in result or []:
            pts = np.asarray(box, dtype=np.float32)
            x0, y0 = pts.min(axis=0)
            x1, y1 = pts.max(axis=0)
            line = OcrLine(str(text), float(x0), float(y0), float(x1 - x0), float(y1 - y0), float(score))
            if pts.shape == (4, 2):   # esquinas: arriba-izq, arriba-der, abajo-der, abajo-izq
                (ax, ay), (bx, by) = pts[0], pts[1]
                line.skew = float(np.degrees(np.arctan2(by - ay, max(1e-3, bx - ax))))
                hl, hr = float(np.linalg.norm(pts[3] - pts[0])), float(np.linalg.norm(pts[2] - pts[1]))
                line.persp = abs(hl - hr) / max(1.0, hl, hr)
            lines.append(line)
        return lines

    def text_heights(self, image_bgr: np.ndarray) -> list[float]:
        """Alto de cada texto de la imagen, sin reconocer qué pone (mucho más rápido que leerla)."""
        self.warmup()
        if not hasattr(self._engine, "text_detector"):
            return []
        boxes, _elapse = self._engine.text_detector(image_bgr)
        return [float(np.ptp(b[:, 1])) for b in boxes] if boxes is not None else []

    def _run(self, image_bgr: np.ndarray) -> list:
        """[esquinas, texto, puntuación] de cada texto. Hace lo mismo que llamar a RapidOCR (encontrar los textos,
        recortarlos y reconocerlos), pero solo reconoce los que no estaban ya en la memoria."""
        eng = self._engine
        if not all(hasattr(eng, a) for a in ("text_detector", "text_recognizer", "get_crop_img_list", "sorted_boxes")) \
                or min(image_bgr.shape[:2]) < self.DET_MIN_SIDE:
            result, _elapse = eng(image_bgr, use_cls=False)  # otra versión de RapidOCR, o una imagen diminuta
            return result or []
        import cv2

        eng.text_detector.postprocess_op.box_thresh = 0.5      # los valores con los que se llama a sí mismo
        eng.text_detector.postprocess_op.unclip_ratio = 1.6
        boxes, _elapse = eng.text_detector(image_bgr)
        if boxes is None or len(boxes) < 1:
            return []
        boxes = eng.sorted_boxes(boxes)
        gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
        now = time.monotonic()
        out: list = [None] * len(boxes)
        new = []
        with self._memory_lock:
            self._memory.new_image(now)
            for i, b in enumerate(boxes):
                rect = self._upright(b)
                known = self._memory.find(gray, rect, now) if rect is not None else None
                if known is None:
                    new.append((i, rect))
                    continue
                x, y, w, h = known.box   # la caja de la primera lectura: así la traducción no tiembla
                out[i] = [[[x, y], [x + w, y], [x + w, y + h], [x, y + h]], known.text, known.score]
        if new:
            read, _elapse = eng.text_recognizer(eng.get_crop_img_list(image_bgr, [boxes[i] for i, _ in new]))
            with self._memory_lock:
                for (i, rect), (text, score) in zip(new, read):
                    if float(score) < 0.5:
                        continue
                    out[i] = [boxes[i].tolist(), text, float(score)]
                    if rect is not None:
                        self._memory.add(gray, rect, text, float(score), now)
        return [r for r in out if r is not None]

    @staticmethod
    def _upright(box: np.ndarray) -> tuple[int, int, int, int] | None:
        """Caja recta (x, y, ancho, alto), o None si el texto está inclinado: ese se reconoce siempre."""
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = box
        if max(abs(ay - by), abs(cy - dy), abs(ax - dx), abs(bx - cx)) > 2:
            return None
        x, y = int(min(ax, dx)), int(min(ay, by))
        return x, y, int(max(bx, cx)) - x, int(max(cy, dy)) - y


_WIN_LANG = {"auto": "en", "en": "en-US", "ja": "ja", "ko": "ko", "zh-CN": "zh-Hans-CN", "zh-TW": "zh-Hant-TW",
             "es": "es", "fr": "fr", "de": "de", "it": "it", "pt": "pt", "ru": "ru", "pl": "pl"}


class WindowsOcrEngine(OcrEngine):
    """OCR integrado de Windows 10/11. Necesita el paquete de idioma instalado en Windows."""

    name = "windows"
    reads_regions = True
    label = "Windows OCR (requiere paquete de idioma)"

    def __init__(self, lang: str = "en"):
        self.lang = lang

    @classmethod
    def available(cls) -> bool:
        return IS_WINDOWS and importlib.util.find_spec("winocr") is not None

    def supports(self, lang: str) -> bool:
        if not self.available():
            return False
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine as WinOcr

            return bool(WinOcr.is_language_supported(Language(_WIN_LANG.get(lang, lang))))
        except Exception:
            return False

    def recognize(self, image_bgr: np.ndarray) -> list[OcrLine]:
        import winocr
        from PIL import Image

        img = Image.fromarray(image_bgr[:, :, ::-1])
        lang = _WIN_LANG.get(self.lang, self.lang)

        async def run():
            return await winocr.recognize_pil(img, lang)

        result = winocr.picklify(asyncio.run(run()))
        joiner = "" if self.lang in CJK_LANGS else " "
        lines: list[OcrLine] = []
        for line in result.get("lines", []):
            words = line.get("words", [])
            if not words:
                continue
            rects = [w["bounding_rect"] for w in words]
            x0 = min(r["x"] for r in rects)
            y0 = min(r["y"] for r in rects)
            x1 = max(r["x"] + r["width"] for r in rects)
            y1 = max(r["y"] + r["height"] for r in rects)
            text = joiner.join(w["text"] for w in words)
            lines.append(OcrLine(text, x0, y0, x1 - x0, y1 - y0, 1.0))
        return lines


_TESS_LANG = {"auto": "eng", "en": "eng", "ja": "jpn", "ko": "kor", "zh-CN": "chi_sim", "zh-TW": "chi_tra",
              "es": "spa", "fr": "fra", "de": "deu", "it": "ita", "pt": "por", "ru": "rus", "pl": "pol"}


class TesseractEngine(OcrEngine):
    name = "tesseract"
    label = "Tesseract (si está instalado)"
    reads_regions = True

    def __init__(self, lang: str = "en"):
        self.lang = lang

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("pytesseract") is not None and shutil.which("tesseract") is not None

    def recognize(self, image_bgr: np.ndarray) -> list[OcrLine]:
        import pytesseract

        data = pytesseract.image_to_data(image_bgr[:, :, ::-1], lang=_TESS_LANG.get(self.lang, "eng"),
                                         output_type=pytesseract.Output.DICT)
        groups: dict[tuple, list[int]] = {}
        for i, word in enumerate(data["text"]):
            if word.strip() and float(data["conf"][i]) >= 0:
                key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
                groups.setdefault(key, []).append(i)
        joiner = "" if self.lang in CJK_LANGS else " "
        lines = []
        for idx in groups.values():
            x0 = min(data["left"][i] for i in idx)
            y0 = min(data["top"][i] for i in idx)
            x1 = max(data["left"][i] + data["width"][i] for i in idx)
            y1 = max(data["top"][i] + data["height"][i] for i in idx)
            conf = sum(float(data["conf"][i]) for i in idx) / len(idx) / 100.0
            lines.append(OcrLine(joiner.join(data["text"][i] for i in idx), x0, y0, x1 - x0, y1 - y0, conf))
        return lines


ENGINES: dict[str, type[OcrEngine]] = {
    RapidOcrEngine.name: RapidOcrEngine,
    WindowsOcrEngine.name: WindowsOcrEngine,
    TesseractEngine.name: TesseractEngine,
}


_rapid_singleton: RapidOcrEngine | None = None


def _rapid() -> RapidOcrEngine:
    """Una sola instancia: los modelos tardan ~1 s en cargar y así sobreviven a reinicios."""
    global _rapid_singleton
    if _rapid_singleton is None:
        _rapid_singleton = RapidOcrEngine()
    return _rapid_singleton


def create_ocr(name: str, source_lang: str) -> OcrEngine:
    """Crea el motor pedido; con "auto" elige el mejor disponible para el idioma del juego."""
    def build(cls: type[OcrEngine]) -> OcrEngine:
        return _rapid() if cls is RapidOcrEngine else cls(source_lang)  # type: ignore[call-arg]

    if name != "auto":
        cls = ENGINES.get(name)
        if cls is None or not cls.available():
            raise RuntimeError(f"El motor OCR '{name}' no está disponible en este equipo")
        return build(cls)

    if source_lang in ("auto", "en", "zh-CN", "zh-TW") and RapidOcrEngine.available():
        return _rapid()
    if WindowsOcrEngine.available():
        eng = WindowsOcrEngine(source_lang)
        if eng.supports(source_lang):
            return eng
        log.warning("Windows OCR no tiene el idioma %s instalado", source_lang)
    if TesseractEngine.available():
        return TesseractEngine(source_lang)
    if RapidOcrEngine.available():
        log.warning("Usando RapidOCR para %s: la precisión puede ser baja", source_lang)
        return _rapid()
    raise RuntimeError("No hay ningún motor OCR instalado (pip install rapidocr_onnxruntime)")
