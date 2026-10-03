"""Conocer el juego por internet: nombres de personajes, lugares y conceptos que NO se traducen.

Fuentes abiertas y gratuitas (API de MediaWiki, sin claves):
- Wikidata: el juego, su saga y franquicia, sus personajes (P674) y el nombre OFICIAL de cada
  uno en cada idioma (p. ej. 成歩堂龍一 -> "Phoenix Wright").
- El wiki del juego en Fandom (ID en Wikidata, P4073; si no, se adivina por el nombre):
  categorías de personajes, lugares, organizaciones y terminología.

Solo se guardan nombres: no se descargan guiones ni textos del juego (tienen derechos de autor).
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from .extract import CONNECTORS, has_uncommon_word, is_common_word

log = logging.getLogger(__name__)

WIKIDATA_API = "https://www.wikidata.org/w/api.php"
USER_AGENT = "AriadnaGuide/0.5 (accessibility overlay for games; https://github.com/)"
P_CHARACTERS, P_SERIES, P_FRANCHISE, P_FANDOM, P_GENDER = "P674", "P179", "P8345", "P4073", "P21"
P_PARTS = "P527"  # "tiene partes": los juegos de una colección
# sexo o género en Wikidata: mujer, mujer trans / hombre, hombre trans
GENDER_IDS = {"Q6581072": "f", "Q1052281": "f", "Q6581097": "m", "Q2449503": "m"}
FANDOM_CATEGORIES = ("Characters", "Locations", "Places", "Organizations", "Groups", "Terminology", "Concepts",
                     "Factions", "Races", "Species", "Cities", "Countries", "Regions")
GAME_WORDS = ("video game", "videojuego", "game", "juego", "visual novel", "compilation")
_WD_LANG = {"zh-CN": "zh-hans", "zh-TW": "zh-hant", "auto": "en"}

Progress = Callable[[str], None]


@dataclass
class WebTerm:
    term: str
    translation: str | None
    source: str        # "wikidata" | "fandom:<wiki>"
    kind: str          # "character" | "place" | "term"
    gender: str = ""   # personajes: "f" | "m" | "" (para elegir la voz al leerlo en voz alta)


@dataclass
class GameInfo:
    query: str
    qid: str = ""
    label: str = ""
    fandom_wikis: list[str] = field(default_factory=list)
    terms: list[WebTerm] = field(default_factory=list)
    titles: list[str] = field(default_factory=list)  # nombres del juego, sus partes y su saga (logotipos)


def clean_game_title(title: str) -> str:
    """'Ace Attorney Investigations Collection - Episode 3 (DX11)' -> 'Ace Attorney Investigations Collection'."""
    t = re.split(r"\s+[-–|:]\s+", title.strip())[0]
    t = re.sub(r"\s*[\(\[].*?[\)\]]\s*", " ", t)
    t = re.sub(r"\b(v?\d+\.\d+(\.\d+)*|DX\d+|Vulkan|OpenGL|64-?bit|Steam|Demo)\b", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def clean_page_title(title: str) -> str:
    t = re.sub(r"\s*\(.*?\)\s*", " ", title)  # "Gumshoe (Ace Attorney)" -> "Gumshoe"
    return re.sub(r"\s+", " ", t).strip()


def _plausible_name(term: str) -> bool:
    if not term or len(term) > 40 or ":" in term or "/" in term or term.lower().startswith(("list of", "category")):
        return False
    words = term.split()
    return 1 <= len(words) <= 4 and any(ch.isalpha() for ch in term)


class GameLookup:
    def __init__(self, src_lang: str = "en", tgt_lang: str = "es", progress: Progress | None = None,
                 session=None, timeout: float = 15.0):
        self.src = _WD_LANG.get(src_lang, (src_lang or "en").split("-")[0])
        self.tgt = _WD_LANG.get(tgt_lang, (tgt_lang or "es").split("-")[0])
        self.progress = progress or (lambda _m: None)
        self.timeout = timeout
        self._session = session

    # ------------------------------------------------------------------ http
    def _get(self, url: str, params: dict) -> dict:
        import requests

        if self._session is None:
            self._session = requests.Session()
            self._session.headers["User-Agent"] = USER_AGENT
        r = self._session.get(url, params={**params, "format": "json"}, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    # -------------------------------------------------------------- wikidata
    def find_game(self, name: str) -> tuple[str, str] | None:
        data = self._get(WIKIDATA_API, {"action": "wbsearchentities", "search": name, "language": "en",
                                        "type": "item", "limit": 7})
        results = data.get("search", [])
        if not results:
            return None
        for r in results:
            desc = (r.get("description") or "").lower()
            if any(w in desc for w in GAME_WORDS):
                return r["id"], r.get("label", name)
        return results[0]["id"], results[0].get("label", name)

    def entities(self, ids: list[str], props: str = "labels|claims") -> dict:
        out: dict = {}
        langs = "|".join(dict.fromkeys([self.src, self.tgt, "en"]))
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            data = self._get(WIKIDATA_API, {"action": "wbgetentities", "ids": "|".join(chunk), "props": props,
                                            "languages": langs})
            out.update(data.get("entities", {}))
        return out

    @staticmethod
    def claim_values(entity: dict, prop: str) -> list[str]:
        vals = []
        for c in entity.get("claims", {}).get(prop, []):
            v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
            if isinstance(v, dict) and "id" in v:
                vals.append(v["id"])
            elif isinstance(v, str):
                vals.append(v)
        return vals

    def _label(self, entity: dict, lang: str) -> str:
        return entity.get("labels", {}).get(lang, {}).get("value", "")

    # ---------------------------------------------------------------- fandom
    def fandom_titles(self, wiki: str, max_per_cat: int = 1000) -> list[tuple[str, str]]:
        api = f"https://{wiki}.fandom.com/api.php"
        found: list[tuple[str, str]] = []
        for cat in FANDOM_CATEGORIES:
            params = {"action": "query", "list": "categorymembers", "cmtitle": f"Category:{cat}",
                      "cmlimit": 500, "cmnamespace": 0}
            got = 0
            while got < max_per_cat:
                try:
                    data = self._get(api, params)
                except Exception:
                    break
                members = data.get("query", {}).get("categorymembers", [])
                kind = "character" if cat == "Characters" else ("term" if cat in ("Terminology", "Concepts")
                                                                else "place")
                found += [(m["title"], kind) for m in members if m.get("ns", 0) == 0]
                got += len(members)
                cont = data.get("continue", {}).get("cmcontinue")
                if not cont or not members:
                    break
                params["cmcontinue"] = cont
        return found

    def fandom_exists(self, wiki: str) -> bool:
        try:
            data = self._get(f"https://{wiki}.fandom.com/api.php", {"action": "query", "meta": "siteinfo"})
            return "query" in data
        except Exception:
            return False

    # ------------------------------------------------------------------ main
    def lookup(self, game_title: str) -> GameInfo:
        query = clean_game_title(game_title)
        info = GameInfo(query)
        self.progress(f"Buscando «{query}» en Wikidata…")
        found = self.find_game(query)
        related: dict = {}
        if found:
            info.qid, info.label = found
            game = self.entities([info.qid]).get(info.qid, {})
            parents = self.claim_values(game, P_SERIES) + self.claim_values(game, P_FRANCHISE)
            parts = self.claim_values(game, P_PARTS)[:12]
            related = {info.qid: game, **(self.entities(parents + parts) if parents or parts else {})}
            for ent in related.values():  # el logotipo de cada juego de la colección no se traduce
                name = self._label(ent, "en") or self._label(ent, self.src)
                if name and name not in info.titles:
                    info.titles.append(name)
            char_ids: list[str] = []
            for ent in related.values():
                char_ids += self.claim_values(ent, P_CHARACTERS)
                info.fandom_wikis += self.claim_values(ent, P_FANDOM)
            char_ids = list(dict.fromkeys(char_ids))
            if char_ids:
                self.progress(f"Leyendo {len(char_ids)} personajes de Wikidata…")
                for ent in self.entities(char_ids, props="labels|claims").values():
                    src_name = self._label(ent, self.src) or self._label(ent, "en")
                    tgt_name = self._label(ent, self.tgt)
                    if _plausible_name(src_name):
                        tr = tgt_name if tgt_name and tgt_name != src_name else None
                        gender = next((GENDER_IDS[g] for g in self.claim_values(ent, P_GENDER) if g in GENDER_IDS), "")
                        info.terms.append(WebTerm(src_name, tr, "wikidata", "character", gender))
        if not info.fandom_wikis:  # adivinar el subdominio: "aceattorney", "aceattorneyinvestigations"…
            names = [info.label or query] + [self._label(e, "en") for e in related.values()]
            for n in names:
                slug = re.sub(r"[^a-z0-9]", "", (n or "").lower())
                if slug and slug not in info.fandom_wikis and self.fandom_exists(slug):
                    info.fandom_wikis.append(slug)
                    break
        for wiki in list(dict.fromkeys(info.fandom_wikis))[:2]:
            self.progress(f"Leyendo el wiki de Fandom «{wiki}»…")
            for title, kind in self.fandom_titles(wiki):
                name = clean_page_title(title)
                if _plausible_name(name):
                    info.terms.append(WebTerm(name, None, f"fandom:{wiki}", kind))
        info.terms = self._filter(info.terms)
        return info

    def _filter(self, terms: list[WebTerm]) -> list[WebTerm]:
        """Quita palabras corrientes ("Courtroom", "Detention Center") y añade apellidos sueltos raros."""
        out: dict[str, WebTerm] = {}
        for t in terms:
            if t.kind != "character" and not has_uncommon_word(t.term, self.src):
                continue  # un lugar con palabras corrientes se traduce ("Prosecutor's Office")
            prev = out.get(t.term)
            if prev is None or (t.translation and not prev.translation):
                out[t.term] = t
            if t.kind == "character" and " " in t.term:
                # "Miles Edgeworth" -> también "Edgeworth" (en el juego se le llama así), pero no "Miles"
                for part in t.term.split():
                    if (len(part) >= 4 and part[:1].isupper() and part.lower() not in CONNECTORS
                            and not is_common_word(part, self.src) and part not in out):
                        out[part] = WebTerm(part, None, t.source, "character", t.gender)
        return list(out.values())


def lookup_game(title: str, src: str, tgt: str, progress: Progress | None = None) -> GameInfo:
    t0 = time.perf_counter()
    info = GameLookup(src, tgt, progress).lookup(title)
    log.info("Búsqueda web de «%s»: %s, %d términos en %.1f s", title, info.qid or "sin Wikidata",
             len(info.terms), time.perf_counter() - t0)
    return info
