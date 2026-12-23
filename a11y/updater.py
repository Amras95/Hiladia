"""Actualizaciones: busca la última versión publicada en GitHub, la descarga y la instala cuando el usuario lo pide.

- Solo se conecta a GitHub y no envía nada sobre el usuario. Se puede quitar en los ajustes.
- Nada se descarga ni se instala sin pulsar «Actualizar».
- El instalador solo se abre si viene de este repositorio y su huella SHA-256 es la que da GitHub.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from . import VERSION
from .config import app_data_dir

log = logging.getLogger(__name__)

REPO = "Amras95/Hiladia"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
_FILES = f"https://github.com/{REPO}/releases/download/"
MAX_SIZE = 1_000_000_000


class UpdateError(Exception):
    """Con un mensaje que se puede enseñar tal cual."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    url: str
    size: int
    sha256: str


def parse(version: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    return tuple(map(int, m.groups())) if m else None


def newer(version: str, current: str = VERSION) -> bool:
    a, b = parse(version), parse(current)
    return a is not None and b is not None and a > b


def read_release(data: dict) -> Release | None:
    """La versión publicada, o None si le falta algo para instalarla con garantías."""
    version = str(data.get("tag_name") or "").lstrip("v")
    if parse(version) is None:
        return None
    for a in data.get("assets") or []:
        if a.get("name") != f"Hiladia-Setup-{version}.exe":
            continue
        url, digest, size = str(a.get("browser_download_url")), str(a.get("digest")), a.get("size")
        if (url.startswith(_FILES) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                and isinstance(size, int) and 0 < size <= MAX_SIZE):
            return Release(version, str(data.get("body") or "").strip(), url, size, digest[7:])
    return None


def check(current: str = VERSION) -> Release | None:
    """Versión más nueva que esta, o None. UpdateError si no se ha podido mirar."""
    try:
        r = requests.get(API, timeout=10, headers={"Accept": "application/vnd.github+json", "User-Agent": "Hiladia"})
        if r.status_code == 404:                         # sin versiones publicadas todavía
            return None
        r.raise_for_status()
        rel = read_release(r.json())
    except (requests.RequestException, ValueError, AttributeError, TypeError) as exc:
        raise UpdateError("No se ha podido mirar si hay una versión nueva. Comprueba la conexión.") from exc
    return rel if rel and newer(rel.version, current) else None


def folder() -> Path:
    return app_data_dir() / "updates"


def clean() -> None:
    """Borra los instaladores de otras veces."""
    for f in folder().glob("Hiladia-Setup-*") if folder().exists() else ():
        try:
            f.unlink()
        except OSError:
            pass


def download(rel: Release, progress: Callable[[int], None] = lambda _p: None,
             cancelled: Callable[[], bool] = lambda: False) -> Path:
    folder().mkdir(parents=True, exist_ok=True)
    target = folder() / f"Hiladia-Setup-{rel.version}.exe"
    part = target.with_suffix(".part")
    digest, done = hashlib.sha256(), 0
    try:
        with requests.get(rel.url, stream=True, timeout=30, headers={"User-Agent": "Hiladia"}) as r, part.open("wb") as f:
            r.raise_for_status()
            for block in r.iter_content(1 << 18):
                if cancelled():
                    raise Cancelled
                done += len(block)
                if done > rel.size:
                    break
                f.write(block)
                digest.update(block)
                progress(done * 100 // rel.size)
        if done != rel.size or digest.hexdigest() != rel.sha256:
            raise UpdateError("La descarga ha llegado dañada y no se ha instalado nada. Vuelve a intentarlo.")
        part.replace(target)
        return target
    except (requests.RequestException, OSError) as exc:
        raise UpdateError("No se ha podido descargar la versión nueva. Vuelve a intentarlo.") from exc
    finally:
        part.unlink(missing_ok=True)


def can_install() -> bool:
    """Solo si esta copia se puso con el instalador; las demás se actualizan a mano desde la página."""
    return bool(getattr(sys, "frozen", False)) and (Path(sys.executable).parent / "Desinstalar.exe").exists()


def install(setup: Path) -> None:
    """Abre el instalador en silencio. Hiladia tiene que cerrarse a continuación; él la vuelve a abrir."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI"))}   # que la nueva arranque de cero
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        subprocess.Popen([str(setup), "/S", "/ABRIR"], cwd=str(setup.parent), env=env, creationflags=flags, close_fds=True)
    except OSError as exc:
        raise UpdateError("Windows no ha dejado abrir el instalador.") from exc
    log.info("Actualización: instalador %s en marcha", setup.name)
