"""Libro de traducciones de cada juego: cada frase traducida una vez, con su imagen, para no volver a traducirla.

Una carpeta por juego en %APPDATA%/AriadnaGuide/referencia/<juego>/:

- ``traducciones_<origen>-<destino>.txt`` (p. ej. ``traducciones_en-es.txt``): una línea por frase, separada por tabuladores::

      original <TAB> traducción <TAB> estado <TAB> imagen

  ``estado`` es ``auto`` (la puso el traductor) o ``tuya`` (la corregiste tú: manda siempre y nunca se
  sobrescribe). Se puede abrir y editar con cualquier editor de texto; la app vuelve a leerlo si cambia.
- ``imagenes/``: el recorte de cada frase tal como salió en el juego (para saber de qué frase se trata al
  revisarlo y para reconocerla en las cinemáticas).

Cuando vuelve a salir una frase del libro (aunque el OCR la lea con alguna letra distinta), se pone su traducción
sin pedirla al traductor. Solo entran traducciones del traductor principal (no la rápida provisional) y frases
enteras: si se guardó un trozo ("Ayer fui") y luego la frase completa ("Ayer fui a mi casa"), el trozo se borra.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from ..fan.pack import normalize_key

log = logging.getLogger(__name__)

FILE = "traducciones.txt"
IMAGES = "imagenes"
FUZZY = 0.9          # parecido mínimo para dar por buena una frase del libro leída con alguna letra distinta
SAVE_EVERY = 4.0     # s: como mucho se escribe el archivo así de a menudo
RELOAD_EVERY = 3.0   # s: cada cuánto se mira si lo has editado fuera de la app
HEADER = ("# Libro de traducciones de Ariadna Guide. Una línea por frase: original<TAB>traducción<TAB>estado"
          "<TAB>imagen.\n# estado: auto (del traductor) o tuya (corregida a mano: manda siempre). Puedes editarlo "
          "con cualquier editor; guarda en UTF-8.\n")


@dataclass
class Entry:
    src: str
    tgt: str
    status: str = "auto"     # "auto" | "tuya"
    image: str = ""          # nombre del recorte en imagenes/ ("" si no hay)

    @property
    def mine(self) -> bool:
        return self.status == "tuya"


def _id(text: str) -> str:
    return hashlib.sha1(normalize_key(text).encode("utf-8")).hexdigest()[:16]


def _garbled(text: str, lang: str = "en") -> float:
    """Parte de palabras mal leídas por el OCR ("pbjects", "win)progresstory", "cu1prit"), de 0 a 1. Solo cuentan
    las palabras en minúscula: los nombres propios ("Tearer", "Kaname") no son errores aunque no estén en el
    diccionario."""
    import re

    from ..glossary.extract import word_frequency

    words = [w.strip(".,;:!?…'\"«»()[]{}") for w in text.split()]
    words = [w for w in words if w and w[:1].islower()]
    if not words:
        return 0.0
    bad = 0
    for w in words:
        if re.search(r"\d", w) or re.search(r"\w[^\w'’-]+\w", w):
            bad += 1
            continue
        f = word_frequency(w.lower(), lang)
        if f is not None and f < 1.5:
            bad += 1
    return bad / len(words)


def _clean(text: str) -> str:
    return " ".join(str(text).replace("\t", " ").split())


class TranslationBook:
    def __init__(self, root: Path | None, game: str, src: str = "en", tgt: str = "es"):
        from ..layers.cutscene import game_slug

        self.root = Path(root) / game_slug(game) if root else None
        self.file = f"traducciones_{src}-{tgt}.txt"   # un libro por par de idiomas
        self.entries: dict[str, Entry] = {}      # clave normalizada -> frase
        self._buckets: dict[int, list[str]] = {}
        self._lock = threading.RLock()
        self._dirty = False
        self._saved_at = 0.0
        self._checked_at = 0.0
        self._mtime = 0.0
        self.version = 0          # sube cuando cambian tus correcciones (las traducciones en pantalla se rehacen)
        self._load()

    # ------------------------------------------------------------- disco
    @property
    def path(self) -> Path | None:
        return self.root / self.file if self.root else None

    def _load(self) -> None:
        p = self.path
        if p is None or not p.exists():
            return
        try:
            raw = p.read_text(encoding="utf-8-sig")
            self._mtime = p.stat().st_mtime
        except OSError:
            log.debug("Libro de traducciones: no se pudo leer %s", p, exc_info=True)
            return
        entries: dict[str, Entry] = {}
        for line in raw.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 2 or not parts[0].strip() or not parts[1].strip():
                continue
            status = parts[2].strip().lower() if len(parts) > 2 else "auto"
            e = Entry(parts[0].strip(), parts[1].strip(), "tuya" if status.startswith("tu") else "auto",
                      parts[3].strip() if len(parts) > 3 else "")
            k = normalize_key(e.src)
            if k and (k not in entries or e.mine):
                entries[k] = e
        with self._lock:
            self.entries = entries
            self._reindex()
            self.version += 1

    def _reindex(self) -> None:
        self._buckets = {}
        for k in self.entries:
            self._buckets.setdefault(len(k) // 8, []).append(k)

    def maybe_reload(self) -> None:
        """Si has editado el archivo fuera de la app, se vuelve a leer (tus cambios mandan)."""
        now = time.monotonic()
        if self.path is None or now - self._checked_at < RELOAD_EVERY:
            return
        self._checked_at = now
        try:
            m = self.path.stat().st_mtime
        except OSError:
            return
        if m != self._mtime and not self._dirty:
            log.info("Libro de traducciones editado fuera de la app: se vuelve a leer")
            self._load()

    def save(self, force: bool = False) -> None:
        p = self.path
        if p is None or not self._dirty:
            return
        now = time.monotonic()
        if not force and now - self._saved_at < SAVE_EVERY:
            return
        with self._lock:
            self._prune_partials()
            rows = sorted(self.entries.values(), key=lambda e: (not e.mine, e.src.lower()))
            text = HEADER + "".join(f"{_clean(e.src)}\t{_clean(e.tgt)}\t{e.status}\t{e.image}\n" for e in rows)
            self._dirty = False
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(p)
            self._mtime = p.stat().st_mtime
            self._saved_at = now
        except OSError:
            log.debug("Libro de traducciones: no se pudo guardar", exc_info=True)
            self._dirty = True

    def _prune_partials(self) -> None:
        """Los trozos de una frase ("Ayer fui") se borran si está la frase entera ("Ayer fui a mi casa")."""
        from ..layers.cutscene import grows_into

        keys = sorted(self.entries, key=len)
        gone = []
        for i, k in enumerate(keys):
            e = self.entries[k]
            if e.mine:
                continue
            for longer in keys[i + 1:]:
                if longer.startswith(k) or (len(k) >= 12 and grows_into(e.src, self.entries[longer].src)):
                    gone.append(k)
                    break
        for k in gone:
            self._remove_image(self.entries.pop(k))
        if gone:
            self._reindex()

    def _remove_image(self, e: Entry) -> None:
        if e.image and self.root is not None and not any(o.image == e.image for o in self.entries.values()):
            try:
                (self.root / IMAGES / e.image).unlink()
            except OSError:
                pass

    # ------------------------------------------------------------- uso
    def __len__(self) -> int:
        return len(self.entries)

    def lookup(self, text: str) -> Entry | None:
        """La frase del libro que corresponde a `text` (igual, o casi: alguna letra leída distinta)."""
        k = normalize_key(text)
        if len(k) < 2:
            return None
        with self._lock:
            hit = self.entries.get(k)
            if hit is not None or len(k) < 10:
                return hit
            best, best_r = None, FUZZY
            bad = _garbled(text)
            b = len(k) // 8
            for bucket in (b - 1, b, b + 1):
                for cand in self._buckets.get(bucket, ()):
                    if abs(len(cand) - len(k)) > max(2, len(k) // 12):
                        continue
                    m = SequenceMatcher(None, cand, k)
                    if m.real_quick_ratio() < best_r or m.quick_ratio() < best_r:
                        continue
                    r = m.ratio()
                    if r >= best_r and (self.entries[cand].mine or _garbled(self.entries[cand].src) <= bad + 0.1):
                        best, best_r = cand, r   # (no se usa una frase del libro peor leída que la de ahora)
            return self.entries.get(best) if best else None

    def add(self, src: str, tgt: str, status: str = "auto") -> bool:
        """Guarda una traducción. Las tuyas no se sobrescriben con las del traductor. Devuelve si cambió algo."""
        src, tgt = _clean(src), _clean(tgt)
        k = normalize_key(src)
        if len(k) < 2 or not tgt or tgt == src:
            return False
        if status != "tuya" and len(src.split()) >= 3 and _garbled(src) >= 0.25:
            return False   # lectura mala del OCR ("Inspecting people and pbjects win)progre"): no va al libro
        with self._lock:
            old = self.entries.get(k)
            if old is not None and (old.mine and status != "tuya" or (old.tgt == tgt and old.status == status)):
                return False
            self.entries[k] = Entry(src, tgt, status, old.image if old else "")
            if old is None:
                self._buckets.setdefault(len(k) // 8, []).append(k)
            self._dirty = True
            if status == "tuya":
                self.version += 1
        return True

    def set_mine(self, src: str, tgt: str) -> None:
        """Tu corrección: manda siempre."""
        self.add(src, tgt, "tuya")

    def remove(self, src: str) -> None:
        with self._lock:
            e = self.entries.pop(normalize_key(src), None)
            if e is not None:
                self._remove_image(e)
                self._reindex()
                self._dirty = True
                self.version += 1

    def needs_image(self, src: str) -> bool:
        e = self.entries.get(normalize_key(src))
        return e is not None and not e.image

    def attach_image(self, src: str, crop: np.ndarray) -> None:
        """El recorte de la frase tal como salió en el juego (se guarda una vez)."""
        if self.root is None or crop is None or crop.size == 0:
            return
        with self._lock:
            e = self.entries.get(normalize_key(src))
            if e is None or e.image:
                return
            name = f"{_id(src)}.png"
            e.image = name
            self._dirty = True
        try:
            import cv2

            folder = self.root / IMAGES
            folder.mkdir(parents=True, exist_ok=True)
            h, w = crop.shape[:2]
            if w > 900:   # de sobra para reconocerla al revisar
                crop = cv2.resize(crop, (900, max(1, int(h * 900 / w))), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".png", crop)
            if ok:
                (folder / name).write_bytes(buf.tobytes())
        except Exception:
            log.debug("Libro de traducciones: no se pudo guardar la imagen", exc_info=True)

    def image_path(self, e: Entry) -> Path | None:
        if not e.image or self.root is None:
            return None
        p = self.root / IMAGES / e.image
        return p if p.exists() else None
