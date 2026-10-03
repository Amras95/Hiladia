"""Formato de paquete de fan-traducción (JSON).

{
  "format": "ariadna-fantranslation/1",
  "id": "aai-collection-es-equipo-x",            # único: juego + idioma + grupo
  "name": "Traducción al español de Equipo X",
  "game": {"title": "Ace Attorney Investigations Collection",
           "process": ["GK12.exe"], "wikidata": "Q123"},
  "source_lang": "en", "target_lang": "es",
  "authors": ["Equipo X"], "version": "1.2", "license": "CC-BY-4.0", "url": "https://…",
  "glossary": [{"term": "Logic Chess", "translation": "Ajedrez lógico"},
               {"term": "Edgeworth"}],             # sin traducción = no traducir
  "lines": [{"src": "Well... we lost.", "tgt": "Bueno... hemos perdido."},
            {"h": "3f2a…", "tgt": "…"}]            # "h" = solo huella del original (sin publicar el texto)
}

Las líneas se reconocen por su texto normalizado (sin mayúsculas, signos ni espacios dobles), así que
pequeños errores de lectura no impiden encontrarlas; si el paquete incluye el texto original ("src"),
además se buscan coincidencias aproximadas.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field

FORMAT = "ariadna-fantranslation/1"
_NON_ALNUM = re.compile(r"[\W_]+", re.UNICODE)


def normalize_key(text: str) -> str:
    """'...And THAT'S it!' y '…and that s it' -> 'andthatsit' (inmune a signos, mayúsculas y espacios)."""
    t = unicodedata.normalize("NFKC", text).casefold()
    return _NON_ALNUM.sub("", t)


def line_hash(text: str) -> str:
    return hashlib.sha1(normalize_key(text).encode("utf-8")).hexdigest()[:20]


class PackError(ValueError):
    pass


@dataclass
class GameRef:
    title: str = ""
    process: list[str] = field(default_factory=list)
    wikidata: str = ""

    def matches(self, game_id: str = "", title: str = "", qid: str = "", process: str = "") -> bool:
        stems = {p.lower().rsplit(".", 1)[0] for p in self.process if p}
        for candidate in (game_id, process):
            if candidate and candidate.lower().rsplit(".", 1)[0] in stems:
                return True
        if qid and self.wikidata and qid == self.wikidata:
            return True
        a, b = normalize_key(self.title), normalize_key(title)
        return bool(a and b and (a == b or (len(a) >= 8 and a in b) or (len(b) >= 8 and b in a)))


@dataclass
class FanLine:
    tgt: str
    src: str = ""
    h: str = ""
    e: str = ""   # paquetes de la comunidad: con qué traductor se hizo (deepl, local…)

    @property
    def key(self) -> str:
        return self.h or line_hash(self.src)


@dataclass
class FanPack:
    id: str
    name: str
    game: GameRef
    source_lang: str
    target_lang: str
    authors: list[str] = field(default_factory=list)
    version: str = "1.0"
    license: str = ""
    url: str = ""
    glossary: list[dict] = field(default_factory=list)
    lines: list[FanLine] = field(default_factory=list)
    community: bool = False   # traducciones automáticas compartidas por los jugadores (no hechas a mano)

    # ------------------------------------------------------------------ io
    @classmethod
    def from_json(cls, raw: str | bytes | dict) -> "FanPack":
        try:
            data = raw if isinstance(raw, dict) else json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PackError(f"No es un JSON válido: {exc}") from exc
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise PackError("No es un paquete de fan-traducción de Ariadna Guide (falta \"format\": "
                            f"\"{FORMAT}\")")
        for k in ("id", "name", "game", "target_lang"):
            if not data.get(k):
                raise PackError(f"Falta el campo obligatorio «{k}»")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,80}", str(data["id"])):
            raise PackError("El «id» solo puede tener minúsculas, números, «.», «_» y «-»")
        g = data["game"] or {}
        lines = []
        for i, ln in enumerate(data.get("lines", [])):
            if not isinstance(ln, dict) or not str(ln.get("tgt", "")).strip():
                continue
            if not ln.get("src") and not ln.get("h"):
                raise PackError(f"La línea {i + 1} no tiene «src» ni «h»")
            lines.append(FanLine(str(ln["tgt"]), str(ln.get("src", "")), str(ln.get("h", "")), str(ln.get("e", ""))))
        glossary = [{"term": str(e["term"]), "translation": e.get("translation") or None}
                    for e in data.get("glossary", []) if isinstance(e, dict) and str(e.get("term", "")).strip()]
        return cls(id=str(data["id"]), name=str(data["name"]),
                   game=GameRef(str(g.get("title", "")), [str(p) for p in g.get("process", [])],
                                str(g.get("wikidata", ""))),
                   source_lang=str(data.get("source_lang", "en")), target_lang=str(data["target_lang"]),
                   authors=[str(a) for a in data.get("authors", [])], version=str(data.get("version", "1.0")),
                   license=str(data.get("license", "")), url=str(data.get("url", "")),
                   glossary=glossary, lines=lines, community=bool(data.get("community", False)))

    def to_dict(self, include_source: bool = True) -> dict:
        d = asdict(self)
        d["lines"] = [({"src": ln.src, "tgt": ln.tgt} if include_source and ln.src
                       else {"h": ln.key, "tgt": ln.tgt}) for ln in self.lines]
        for out, ln in zip(d["lines"], self.lines):
            if ln.e:
                out["e"] = ln.e
        return {"format": FORMAT, **d}

    def to_json(self, include_source: bool = True) -> str:
        return json.dumps(self.to_dict(include_source), ensure_ascii=False, indent=2)

    def summary(self) -> dict:
        """Entrada para el índice de un repositorio."""
        return {"id": self.id, "name": self.name, "game_title": self.game.title, "process": self.game.process,
                "wikidata": self.game.wikidata, "source_lang": self.source_lang, "target_lang": self.target_lang,
                "authors": self.authors, "version": self.version, "license": self.license,
                "lines": len(self.lines)}
