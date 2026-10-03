"""¿Es chica o chico? Género de los personajes de cada juego, para elegir la voz al leer sus frases.

Por orden:
1. Lo que diga el jugador (Ajustes → Lectura en voz alta → Voces de los personajes).
2. Wikidata (propiedad "sexo o género" de los personajes del juego), al buscar el juego en internet.
3. El wiki de Fandom del juego: el campo "gender" de la ficha del personaje o, si no lo hay, los pronombres de
   su página ("she/her" frente a "he/his").
Si no se sabe, se usa la voz neutra.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

log = logging.getLogger(__name__)

GENDERS = ("f", "m", "n")

_INFOBOX = re.compile(r"\|\s*(?:gender|sex|género|sexo)\s*=\s*([^\n|}]+)", re.I)
_FEM = re.compile(r"\b(she|her|hers|herself)\b", re.I)
_MASC = re.compile(r"\b(he|him|his|himself)\b", re.I)


def gender_from_wikitext(text: str) -> str | None:
    m = _INFOBOX.search(text)
    if m:
        v = m.group(1).strip().lower()
        if re.search(r"\b(female|woman|girl|femenino|mujer)\b", v):
            return "f"
        if re.search(r"\b(male|man|boy|masculino|hombre)\b", v):
            return "m"
    body = re.sub(r"\{\{.*?\}\}", " ", text, flags=re.S)
    f, m_ = len(_FEM.findall(body)), len(_MASC.findall(body))
    if f >= 3 and f >= 2 * m_:
        return "f"
    if m_ >= 3 and m_ >= 2 * f:
        return "m"
    return None


def fandom_gender(wiki: str, name: str, session=None, timeout: float = 10.0) -> str | None:
    """Busca al personaje en el wiki de Fandom y lee su género de la ficha o de los pronombres."""
    import requests

    from ..glossary.web import USER_AGENT

    s = session or requests.Session()
    s.headers.setdefault("User-Agent", USER_AGENT)
    api = f"https://{wiki}.fandom.com/api.php"
    r = s.get(api, params={"action": "query", "list": "search", "srsearch": name, "srlimit": 1,
                           "format": "json"}, timeout=timeout)
    r.raise_for_status()
    hits = r.json().get("query", {}).get("search", [])
    if not hits:
        return None
    title = hits[0]["title"]
    if name.split()[0].lower() not in title.lower():
        return None  # el primer resultado no es ese personaje
    r = s.get(api, params={"action": "query", "titles": title, "redirects": 1, "prop": "revisions",
                           "rvprop": "content", "rvslots": "main", "rvsection": 0, "format": "json",
                           "formatversion": 2}, timeout=timeout)
    r.raise_for_status()
    pages = r.json().get("query", {}).get("pages", [])
    if not pages or "revisions" not in pages[0]:
        return None
    text = pages[0]["revisions"][0].get("slots", {}).get("main", {}).get("content", "")
    return gender_from_wikitext(text)


class SpeakerBook:
    """Personajes conocidos de cada juego y su voz ("f", "m" o "n")."""

    def __init__(self, path: Path | None):
        self.path = path
        self._lock = threading.Lock()
        self.data: dict[str, dict[str, dict]] = {}
        self._asking: set[tuple[str, str]] = set()
        if path and path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                log.warning("No se pudieron leer las voces de los personajes", exc_info=True)

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            try:
                self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception:
                log.warning("No se pudieron guardar las voces de los personajes", exc_info=True)

    def characters(self, game: str) -> dict[str, dict]:
        return dict(self.data.get(game, {}))

    def set(self, game: str, name: str, gender: str, source: str = "manual") -> None:
        name = name.strip()
        if not name or gender not in GENDERS:
            return
        with self._lock:
            entry = self.data.setdefault(game, {}).get(name)
            if entry and entry.get("src") == "manual" and source != "manual":
                return  # lo que decide el jugador manda
            if entry and source == "seen":
                return  # ya se sabe algo más que "ha salido en el juego"
            self.data[game][name] = {"g": gender, "src": source}
        if source == "manual":
            self.save()

    def add_known(self, game: str, people: dict[str, str], source: str) -> None:
        """Género conocido de varios personajes (p. ej. de Wikidata); también por apellido o nombre suelto."""
        for name, g in people.items():
            if g in ("f", "m"):
                self.set(game, name, g, source)
                parts = name.split()
                if len(parts) > 1:
                    for p in (parts[0], parts[-1]):  # la placa suele poner solo "Edgeworth" o "Kay"
                        if len(p) >= 3 and p not in self.data.get(game, {}):
                            self.set(game, p, g, source)
        self.save()

    def gender(self, game: str, name: str) -> str | None:
        if not name:
            return None
        chars = self.data.get(game, {})
        entry = chars.get(name) or next((v for k, v in chars.items() if k.casefold() == name.casefold()), None)
        if not entry or entry.get("src") == "seen":
            return None  # solo se ha visto el nombre: aún no se sabe
        return entry["g"]

    def seen(self, game: str, name: str) -> None:
        """Apunta un personaje que ha hablado (para poder elegir su voz en Ajustes)."""
        if name and name not in self.data.get(game, {}):
            self.set(game, name, "n", "seen")
            self.save()

    def lookup_async(self, game: str, name: str, wikis: list[str], done=None) -> None:
        """Busca el género en el wiki del juego sin bloquear (una vez por personaje)."""
        key = (game, name)
        if not wikis or key in self._asking or self.gender(game, name) is not None:
            return
        self._asking.add(key)

        def run():
            g = None
            for wiki in wikis[:2]:
                try:
                    g = fandom_gender(wiki, name)
                except Exception as exc:
                    log.info("No se pudo consultar %s en %s: %s", name, wiki, exc)
                if g:
                    break
            if g:
                log.info("Voz de «%s»: %s (wiki %s)", name, {"f": "femenina", "m": "masculina"}[g], wikis[0])
                self.set(game, name, g, "fandom")
                self.save()
            if done:
                done(name, g)

        threading.Thread(target=run, name="speaker-lookup", daemon=True).start()
