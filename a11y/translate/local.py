"""Traducción local, sin conexión y sin límites, con CTranslate2 + modelos de Argos Translate.

- Cada par de idiomas es un modelo de ~50–150 MB que se descarga UNA vez a
  %APPDATA%/AriadnaGuide/models y después funciona sin Internet.
- Si no hay modelo directo (p. ej. japonés → español) se encadena con el inglés:
  ja → en → es.
- Usa pocos hilos de CPU para no restar rendimiento al juego.

Formato de un paquete .argosmodel (zip): una carpeta con `metadata.json`,
`model/` (modelo CTranslate2) y `sentencepiece.model`.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import re
import shutil
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .engines import TranslationError, Translator

log = logging.getLogger(__name__)

INDEX_URL = "https://raw.githubusercontent.com/argosopentech/argospm-index/main/index.json"
BUNDLED_INDEX = Path(__file__).with_name("argos_index.json")
INDEX_MAX_AGE = 7 * 24 * 3600

# Códigos de la app -> códigos de Argos
_CODE = {"zh-CN": "zh", "zh-TW": "zt", "pt": "pt", "auto": "en"}

Progress = Callable[[str], None]


def argos_code(lang: str) -> str:
    return _CODE.get(lang, (lang or "en").split("-")[0])


@dataclass
class ModelPackage:
    from_code: str
    to_code: str
    version: str
    links: list[str]

    @property
    def dirname(self) -> str:
        return f"translate-{self.from_code}_{self.to_code}-{self.version.replace('.', '_')}"


class ModelStore:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._index: list[ModelPackage] | None = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ índice
    def _read_index(self, path: Path) -> list[ModelPackage]:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [ModelPackage(p["from_code"], p["to_code"], str(p.get("package_version", "1.0")),
                             [l for l in p.get("links", []) if l.startswith("http")]) for p in data]

    def index(self) -> list[ModelPackage]:
        if self._index is not None:
            return self._index
        cached = self.root / "index.json"
        if not cached.exists() or time.time() - cached.stat().st_mtime > INDEX_MAX_AGE:
            try:
                import requests

                r = requests.get(INDEX_URL, timeout=10)
                r.raise_for_status()
                json.loads(r.text)  # validar antes de guardar
                cached.write_text(r.text, encoding="utf-8")
            except Exception as exc:
                log.info("No se pudo actualizar el índice de modelos (%s); se usa el incluido", exc)
        for path in (cached, BUNDLED_INDEX):
            try:
                if path.exists():
                    self._index = self._read_index(path)
                    return self._index
            except Exception:
                log.warning("Índice de modelos dañado: %s", path, exc_info=True)
        raise TranslationError("No hay índice de modelos de traducción local")

    def package(self, src: str, tgt: str) -> ModelPackage | None:
        for p in self.index():
            if p.from_code == src and p.to_code == tgt:
                return p
        return None

    def route(self, src: str, tgt: str) -> list[ModelPackage]:
        src, tgt = argos_code(src), argos_code(tgt)
        if src == tgt:
            return []
        direct = self.package(src, tgt)
        if direct:
            return [direct]
        a, b = self.package(src, "en"), self.package("en", tgt)
        if a and b:
            return [a, b]
        raise TranslationError(f"No hay modelo local para {src} → {tgt}")

    # ----------------------------------------------------------------- disco
    def installed(self, pkg: ModelPackage) -> Path | None:
        d = self.root / pkg.dirname
        return d if (d / "model").is_dir() else None

    def missing(self, src: str, tgt: str) -> list[ModelPackage]:
        return [p for p in self.route(src, tgt) if not self.installed(p)]

    def download(self, pkg: ModelPackage, progress: Progress | None = None) -> Path:
        import requests

        with self._lock:
            done = self.installed(pkg)
            if done:
                return done
            last_exc: Exception | None = None
            for url in pkg.links:
                tmp_zip = self.root / f"{pkg.dirname}.part"
                try:
                    with requests.get(url, stream=True, timeout=30) as r:
                        r.raise_for_status()
                        total = int(r.headers.get("content-length") or 0)
                        got, last_report = 0, 0.0
                        with open(tmp_zip, "wb") as f:
                            for chunk in r.iter_content(1 << 20):
                                f.write(chunk)
                                got += len(chunk)
                                if progress and time.monotonic() - last_report > 0.5:
                                    last_report = time.monotonic()
                                    pct = f" {got * 100 // total} %" if total else ""
                                    progress(f"Descargando modelo {pkg.from_code}→{pkg.to_code}: "
                                             f"{got / 1e6:.0f}/{total / 1e6:.0f} MB{pct}" if total else
                                             f"Descargando modelo {pkg.from_code}→{pkg.to_code}: {got / 1e6:.0f} MB")
                    return self.install_zip(pkg, tmp_zip)
                except Exception as exc:
                    last_exc = exc
                    log.warning("Descarga fallida desde %s: %s", url, exc)
                finally:
                    tmp_zip.unlink(missing_ok=True)
            raise TranslationError(f"No se pudo descargar el modelo {pkg.from_code}→{pkg.to_code}: {last_exc}")

    def install_zip(self, pkg: ModelPackage, zip_path: Path) -> Path:
        dest = self.root / pkg.dirname
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(tmp)
            found = next((p.parent for p in Path(tmp).rglob("model") if p.is_dir()), None)
            if found is None:
                raise TranslationError("El paquete descargado no contiene un modelo")
            if dest.exists():
                shutil.rmtree(dest)
            shutil.move(str(found), str(dest))
        return dest


class _Model:
    """Un modelo cargado (un salto de idioma)."""

    def __init__(self, path: Path, threads: int):
        import ctranslate2
        import sentencepiece

        sp_path = path / "sentencepiece.model"
        if not sp_path.exists():
            raise TranslationError(f"Formato de modelo no soportado todavía ({path.name}: sin sentencepiece)")
        meta = {}
        if (path / "metadata.json").exists():
            meta = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        self.target_prefix = meta.get("target_prefix") or ""
        self.sp = sentencepiece.SentencePieceProcessor(model_file=str(sp_path))
        self.tr = ctranslate2.Translator(str(path / "model"), device="cpu", inter_threads=1,
                                         intra_threads=threads, compute_type="auto")

    def translate(self, sentences: list[str]) -> list[str]:
        if not sentences:
            return []
        tokens = [self.sp.encode(s, out_type=str) for s in sentences]
        prefix = [[self.target_prefix]] * len(tokens) if self.target_prefix else None
        results = self.tr.translate_batch(tokens, target_prefix=prefix, beam_size=2, max_batch_size=16,
                                          max_decoding_length=256)
        out = []
        for res in results:
            toks = list(res.hypotheses[0])
            if self.target_prefix and toks and toks[0] == self.target_prefix:
                toks = toks[1:]
            out.append(self.sp.decode_pieces(toks).strip())
        return out


_SENT_SPLIT = re.compile(r"(?<=[.!?…。！？])\s+")


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENT_SPLIT.split(text) if p.strip()]
    return parts or [text]


class LocalTranslator(Translator):
    name = "local"
    label = "Local, sin conexión ni límites (recomendado)"
    online = False

    def __init__(self, store: ModelStore, threads: int = 2, progress: Progress | None = None):
        self.store = store
        self.threads = max(1, threads)
        self.progress = progress
        self._chains: dict[tuple[str, str], list[_Model]] = {}
        self._lock = threading.Lock()

    @classmethod
    def available(cls) -> bool:
        return (importlib.util.find_spec("ctranslate2") is not None
                and importlib.util.find_spec("sentencepiece") is not None)

    def ready(self, src: str, tgt: str) -> bool:
        try:
            return not self.store.missing(src, tgt)
        except TranslationError:
            return False

    def prepare(self, src: str, tgt: str) -> None:
        """Descarga (si falta) y carga los modelos. Llamar desde un hilo de trabajo."""
        key = (argos_code(src), argos_code(tgt))
        with self._lock:
            if key in self._chains:
                return
            chain = []
            for pkg in self.store.route(src, tgt):
                path = self.store.installed(pkg) or self.store.download(pkg, self.progress)
                if self.progress:
                    self.progress(f"Cargando modelo {pkg.from_code}→{pkg.to_code}…")
                chain.append(_Model(path, self.threads))
            self._chains[key] = chain

    def translate_many(self, texts: list[str], src: str, tgt: str) -> list[str]:
        self.prepare(src, tgt)
        chain = self._chains[(argos_code(src), argos_code(tgt))]
        joiner = "" if argos_code(tgt) in ("zh", "zt", "ja") else " "
        split = [split_sentences(t) for t in texts]
        flat = [s for parts in split for s in parts]
        try:
            for model in chain:
                flat = model.translate(flat)
        except TranslationError:
            raise
        except Exception as exc:
            raise TranslationError(f"Traducción local: {exc}") from exc
        out, i = [], 0
        for parts in split:
            out.append(joiner.join(flat[i:i + len(parts)]))
            i += len(parts)
        return out
