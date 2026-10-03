"""Repositorios de fan-traducciones: un índice JSON publicado en internet (p. ej. en GitHub).

index.json:
{
  "format": "ariadna-fanindex/1",
  "packs": [
    {"id": "...", "name": "...", "game_title": "...", "process": ["GK12.exe"], "wikidata": "Q…",
     "source_lang": "en", "target_lang": "es", "authors": ["…"], "version": "1.2", "lines": 5321,
     "url": "https://raw.githubusercontent.com/<usuario>/<repo>/main/packs/<id>.json"}
  ]
}
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .pack import FanPack, GameRef

log = logging.getLogger(__name__)

INDEX_FORMAT = "ariadna-fanindex/1"


@dataclass
class RegistryEntry:
    id: str
    name: str
    game: GameRef
    source_lang: str
    target_lang: str
    authors: list[str]
    version: str
    lines: int
    url: str
    registry: str

    @property
    def label(self) -> str:
        by = f" · {', '.join(self.authors)}" if self.authors else ""
        return f"{self.name} ({self.source_lang}→{self.target_lang}, v{self.version}, {self.lines} líneas){by}"


def parse_index(data: dict, registry_url: str) -> list[RegistryEntry]:
    if not isinstance(data, dict) or data.get("format") != INDEX_FORMAT:
        raise ValueError("El repositorio no tiene un índice de Ariadna Guide válido")
    out = []
    for p in data.get("packs", []):
        try:
            out.append(RegistryEntry(
                id=str(p["id"]), name=str(p.get("name", p["id"])),
                game=GameRef(str(p.get("game_title", "")), [str(x) for x in p.get("process", [])],
                             str(p.get("wikidata", ""))),
                source_lang=str(p.get("source_lang", "en")), target_lang=str(p.get("target_lang", "")),
                authors=[str(a) for a in p.get("authors", [])], version=str(p.get("version", "1.0")),
                lines=int(p.get("lines", 0)), url=str(p["url"]), registry=registry_url))
        except (KeyError, TypeError, ValueError):
            log.warning("Entrada no válida en %s: %r", registry_url, p)
    return out


def _get_json(url: str, timeout: float = 15):
    import requests

    r = requests.get(url, timeout=timeout, headers={"User-Agent": "AriadnaGuide"})
    r.raise_for_status()
    return r.json()


def search(registries: list[str], game_id: str = "", title: str = "", qid: str = "",
           target_lang: str = "") -> tuple[list[RegistryEntry], list[str]]:
    """Devuelve (paquetes que encajan con el juego, errores por repositorio)."""
    found: list[RegistryEntry] = []
    errors: list[str] = []
    for url in [u.strip() for u in registries if u.strip()]:
        try:
            entries = parse_index(_get_json(url), url)
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            continue
        for e in entries:
            if target_lang and e.target_lang.split("-")[0] != target_lang.split("-")[0]:
                continue
            if e.game.matches(game_id=game_id, title=title, qid=qid):
                found.append(e)
    return found, errors


def download(entry: RegistryEntry) -> FanPack:
    data = _get_json(entry.url, timeout=60)
    pack = FanPack.from_json(data)
    if pack.id != entry.id:
        raise ValueError(f"El paquete descargado ({pack.id}) no coincide con el índice ({entry.id})")
    return pack
