"""Grabación de depuración: lo que ve el programa, imagen a imagen, para entender por qué falla en un juego.

Mientras está activa, cada vez que la pantalla cambia se guarda en una carpeta:

- ``NNNN_juego.jpg``: la imagen del juego tal cual la leyó el OCR, con recuadros encima
  (verde: texto que se traduce; azul: frase de cinemática reconocida; rojo: texto descartado y por qué).
- ``NNNN_visto.jpg``: la misma imagen con nuestras traducciones encima (lo que ve el jugador).
- ``registro.txt``: por cada imagen, lo que leyó el OCR, lo que se descartó (y el motivo) y lo que se tradujo.
- ``resumen_NN.jpg`` (al parar): hojas con 9 imágenes "vistas" numeradas, para encontrar rápido el momento del
  fallo y enviar solo esas.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

MAX_FRAMES = 900     # se para sola al llegar aquí (≈ 150-250 MB)
MIN_GAP = 0.2        # s: como mucho 5 imágenes por segundo
STILL_EVERY = 2.0    # s: con la pantalla quieta, una imagen de vez en cuando (por si se queda algo puesto)
SHEET = (3, 3)       # imágenes por hoja de resumen
THUMB_W = 640

GREEN, BLUE, RED, YELLOW = (60, 200, 60), (230, 140, 40), (40, 40, 230), (40, 200, 230)   # BGR


def _font(size: int):
    from PIL import ImageFont

    for name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _write_jpg(path: Path, img: np.ndarray, quality: int) -> None:
    import cv2

    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if ok:
        path.write_bytes(buf.tobytes())   # (imwrite falla con rutas con tildes en Windows)


def _short(text: str, n: int = 60) -> str:
    t = " ".join(str(text).split())
    return t if len(t) <= n else t[: n - 1] + "…"


class DebugRecorder:
    def __init__(self, root: Path, max_frames: int = MAX_FRAMES):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_frames = max_frames
        self.count = 0
        self.full = False
        self._last = 0.0
        self._lock = threading.Lock()
        self._frames: dict[int, tuple] = {}   # n -> (origen x, y) de la imagen, para poner encima el overlay
        self._t0 = time.monotonic()
        self._log = open(self.root / "registro.txt", "a", encoding="utf-8")
        self._log.write(f"Grabación de depuración — {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                        "Recuadros: verde = se traduce · azul = frase de cinemática reconocida · "
                        "rojo = descartado (motivo entre corchetes)\n\n")
        self._log.flush()
        self.closed = False
        self._force = False
        self._pending_marks = 0
        self.events: list[tuple[int, str, str]] = []   # (imagen, tipo, texto): para el resumen al terminar

    # ------------------------------------------------------------- grabar
    def mark(self) -> None:
        """El jugador ha visto algo raro (atajo): la próxima imagen se guarda sí o sí, marcada."""
        self._pending_marks += 1
        self._force = True

    def due(self, changed: bool) -> bool:
        if self.closed or self.full:
            return False
        if self._force:
            return True
        gap = time.monotonic() - self._last
        return gap >= (MIN_GAP if changed else STILL_EVERY)

    def note(self, image: np.ndarray, origin: tuple[int, int], *, changed: bool, items: list = (),
             skipped: list = (), ocr: list = (), status: str = "", extra: str = "",
             events: list = ()) -> int | None:
        """Guarda una imagen con lo que se ha hecho en ella. Devuelve su número (o None si no se guardó).
        `events`: (tipo, texto) de lo raro que se ha detectado (tarda, salta, cambia)."""
        if not self.due(changed):
            return None
        with self._lock:
            if self.closed:
                return None
            self._last = time.monotonic()
            self._force = False
            self.count += 1
            n = self.count
            events = list(events)
            if self._pending_marks:
                events.insert(0, ("marca", "★ MARCADO POR TI (aquí viste algo raro)"))
                self._pending_marks = 0
            self.events += [(n, kind, text) for kind, text in events]
            if events:
                extra = "\n  ".join([t for _, t in events] + ([extra] if extra else []))
            if n >= self.max_frames:
                self.full = True
            try:
                self._save(n, image, origin, changed, list(items), list(skipped), list(ocr), status, extra)
            except Exception:
                log.debug("Depuración: no se pudo guardar la imagen %d", n, exc_info=True)
                return None
            return n

    def _save(self, n, image, origin, changed, items, skipped, ocr, status, extra) -> None:
        import cv2

        ox, oy = origin
        img = image.copy()
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        elif img.shape[2] == 4:
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        self._frames[n] = (ox, oy, img.shape[1], img.shape[0])
        boxes = []
        for i, it in enumerate(items, 1):
            color = BLUE if getattr(it, "instant", False) else GREEN
            boxes.append((it.rect, color, f"{i}"))
        for text, rect, reason in skipped:
            boxes.append((rect, RED, reason))
        for rect, color, label in boxes:
            x, y, w, h = (int(v) for v in rect)
            x, y = x - ox, y - oy
            cv2.rectangle(img, (x, y), (x + w, y + h), color, 2)
            cv2.putText(img, label, (x, max(12, y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA)
        stamp = f"#{n}  {time.monotonic() - self._t0:7.2f}s  {'cambio' if changed else 'quieta'}"
        cv2.putText(img, stamp, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(img, stamp, (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, YELLOW, 2, cv2.LINE_AA)
        _write_jpg(self.root / f"{n:04d}_juego.jpg", img, 80)
        # sin overlay todavía: si no llega (no hay overlay visible), "visto" es la imagen tal cual
        _write_jpg(self.root / f"{n:04d}_visto.jpg", image if image.ndim == 3 and image.shape[2] == 3 else img, 70)

        lines = [f"=== #{n}  t={time.monotonic() - self._t0:.2f}s  {'cambio' if changed else 'pantalla quieta'}"
                 + (f"  ({status})" if status else "")]
        if ocr:
            lines.append("  OCR:")
            lines += [f"    · {_short(t, 90)!r} en {tuple(int(v) for v in r)}" for t, r in ocr]
        if skipped:
            lines.append("  Descartado:")
            lines += [f"    ✗ [{reason}] {_short(t, 80)!r}" for t, r, reason in skipped]
        if items:
            lines.append("  En pantalla:")
            for i, it in enumerate(items, 1):
                flags = [f for f, on in (("cinemática", getattr(it, "instant", False)),
                                         ("provisional", getattr(it, "live", False) or getattr(it, "provisional", False)),
                                         ("sin traducción", getattr(it, "stuck", False)),
                                         ("al lado", getattr(it, "aside", None) is not None)) if on]
                tr = it.translation
                tr = "(pendiente)" if tr is None else ("(igual que el original)" if tr == it.key else repr(_short(tr, 90)))
                lines.append(f"    {i}. {_short(it.key, 90)!r} → {tr}" + (f"  [{', '.join(flags)}]" if flags else ""))
        if extra:
            lines.append("  " + extra)
        self._log.write("\n".join(lines) + "\n\n")
        self._log.flush()

    def add_overlay(self, n: int | None, overlay_rgba: np.ndarray, rect: tuple) -> None:
        """Pone encima de la imagen ``n`` lo que dibuja el overlay (RGBA, en coordenadas de escritorio ``rect``)."""
        if n is None:
            return
        with self._lock:
            info = self._frames.get(n)
            if info is None or self.closed:
                return
            try:
                import cv2

                path = self.root / f"{n:04d}_visto.jpg"
                base = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                ox, oy, fw, fh = info
                x, y = int(rect[0]) - ox, int(rect[1]) - oy
                ov = overlay_rgba
                if ov.shape[1] != int(rect[2]) or ov.shape[0] != int(rect[3]):
                    ov = cv2.resize(ov, (max(1, int(rect[2])), max(1, int(rect[3]))), interpolation=cv2.INTER_AREA)
                x0, y0 = max(0, x), max(0, y)
                x1, y1 = min(fw, x + ov.shape[1]), min(fh, y + ov.shape[0])
                if x1 <= x0 or y1 <= y0:
                    return
                part = ov[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32)
                a = part[:, :, 3:4] / 255.0
                rgb = part[:, :, :3][:, :, ::-1]    # RGBA -> BGR
                roi = base[y0:y1, x0:x1].astype(np.float32)
                base[y0:y1, x0:x1] = (rgb * a + roi * (1 - a)).astype(np.uint8)
                _write_jpg(path, base, 70)
            except Exception:
                log.debug("Depuración: no se pudo poner el overlay en la imagen %d", n, exc_info=True)

    # ------------------------------------------------------------- terminar
    def close(self) -> Path:
        """Para la grabación y hace las hojas de resumen. Devuelve la carpeta."""
        with self._lock:
            if self.closed:
                return self.root
            self.closed = True
            try:
                self._log.write(f"Fin: {self.count} imágenes" + (" (límite alcanzado)" if self.full else "") + "\n")
                self._log.close()
            except Exception:
                pass
            try:
                self._summary()
            except Exception:
                log.debug("Depuración: no se pudo escribir el resumen", exc_info=True)
        try:
            self._sheets()
        except Exception:
            log.debug("Depuración: no se pudieron hacer las hojas de resumen", exc_info=True)
        return self.root

    def _summary(self) -> None:
        """resumen.txt: lo raro que se detectó (y dónde lo marcaste tú), con el número de imagen de cada cosa."""
        names = {"marca": "Marcado por ti", "tarde": "Traducción que tardó", "salto": "Traducción que se movió",
                 "cambio": "Traducción que cambió", "hueco": "Traducción que desapareció y volvió"}
        lines = [f"Resumen de la grabación — {self.count} imágenes", ""]
        for kind, title in names.items():
            evs = [(n, t) for n, k, t in self.events if k == kind]
            lines.append(f"{title}: {len(evs)}")
            lines += [f"  #{n}: {t}" for n, t in evs[:60]]
            lines.append("")
        (self.root / "resumen.txt").write_text("\n".join(lines), encoding="utf-8")

    def _sheets(self) -> None:
        import cv2
        from PIL import Image, ImageDraw

        files = sorted(self.root.glob("*_visto.jpg"))
        cols, rows = SHEET
        per = cols * rows
        font = _font(22)
        for s in range(0, len(files), per):
            group = files[s:s + per]
            thumbs = []
            for f in group:
                img = cv2.imdecode(np.frombuffer(f.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
                if img is None:
                    continue
                h = int(img.shape[0] * THUMB_W / img.shape[1])
                thumbs.append((f.name.split("_")[0], cv2.resize(img, (THUMB_W, h), interpolation=cv2.INTER_AREA)))
            if not thumbs:
                continue
            th = max(t.shape[0] for _, t in thumbs)
            sheet = Image.new("RGB", (cols * (THUMB_W + 6) + 6, rows * (th + 6) + 6), (30, 30, 30))
            draw = ImageDraw.Draw(sheet)
            for i, (num, t) in enumerate(thumbs):
                x, y = 6 + (i % cols) * (THUMB_W + 6), 6 + (i // cols) * (th + 6)
                sheet.paste(Image.fromarray(t[:, :, ::-1]), (x, y))
                draw.rectangle((x, y, x + 70, y + 30), fill=(0, 0, 0))
                draw.text((x + 6, y + 3), f"#{int(num)}", fill=(255, 220, 0), font=font)
            sheet.save(self.root / f"resumen_{s // per + 1:02d}.jpg", quality=80)

    def summary(self) -> dict:
        return {"carpeta": str(self.root), "imagenes": self.count, "lleno": self.full}

    def __repr__(self) -> str:   # pragma: no cover
        return f"DebugRecorder({json.dumps(self.summary(), ensure_ascii=False)})"
