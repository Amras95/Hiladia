"""Glosario por juego, guardado en SQLite.

Estados de un término:
- candidate: visto con mayúscula, aún sin pruebas suficientes.
- learned:   aprendido automáticamente; se protege (no se traduce).
- manual:    añadido o editado por el usuario; se protege y nunca se degrada.
- ignored:   el usuario dijo que NO es un término; nunca se vuelve a aprender.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .extract import extract_candidates, has_uncommon_word, lowercase_occurs
from .protect import TermProtector

ACTIVE = ("learned", "manual", "web")


def _ordinary(word: str, lang: str = "en") -> bool:
    """¿Es una palabra normal del idioma ("Inspecting", resaltada en un tutorial) y no un nombre?"""
    if " " in word:
        return False
    from .extract import word_frequency

    f = word_frequency(word.lower(), lang)
    return f is not None and (f >= 3.0 or (word.lower().endswith(("ing", "ed")) and f >= 2.0))


def _plain_word(t: "Term", lang: str = "en") -> bool:
    """Un término aprendido solo que es una palabra normal: se traduce. Los que pusiste tú o vienen de la wiki del
    juego se respetan siempre."""
    return t.status == "learned" and _ordinary(t.term, lang)
LEARN_RULES_VERSION = 2  # súbelo al cambiar extract.py: lo aprendido con reglas viejas se reinicia
DEFAULT_GAME = "General"


@dataclass
class Term:
    term: str
    translation: str | None
    status: str
    hits: int = 0      # textos distintos donde apareció
    strong: int = 0    # de ellos, con evidencia fuerte (mitad de frase / nombre compuesto)
    lower: int = 0     # textos donde apareció en minúscula (contraevidencia)


class Glossary:
    def __init__(self, path: Path):
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS glossary_terms (
                game TEXT NOT NULL, term TEXT NOT NULL, translation TEXT, status TEXT NOT NULL,
                hits INTEGER NOT NULL DEFAULT 0, strong INTEGER NOT NULL DEFAULT 0,
                lower INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL,
                PRIMARY KEY (game, term));
            CREATE TABLE IF NOT EXISTS glossary_seen (
                game TEXT NOT NULL, h TEXT NOT NULL, PRIMARY KEY (game, h));
            CREATE TABLE IF NOT EXISTS glossary_meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS game_lines (
                game TEXT NOT NULL, text TEXT NOT NULL, first_seen REAL NOT NULL, PRIMARY KEY (game, text));
            """
        )
        self._db.commit()
        self._migrate()
        self._games: dict[str, dict[str, Term]] = {}
        self.version = 0  # sube cada vez que cambian los términos activos
        self._protectors: dict[str, tuple[int, TermProtector]] = {}

    # ------------------------------------------------------------ internals
    def _load(self, game: str) -> dict[str, Term]:
        terms = self._games.get(game)
        if terms is None:
            rows = self._db.execute(
                "SELECT term, translation, status, hits, strong, lower FROM glossary_terms WHERE game=?", (game,)
            ).fetchall()
            terms = {r[0]: Term(*r) for r in rows}
            self._games[game] = terms
        return terms

    def _save(self, game: str, t: Term) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO glossary_terms (game, term, translation, status, hits, strong, lower, updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (game, t.term, t.translation, t.status, t.hits, t.strong, t.lower, time.time()),
        )

    @staticmethod
    def _qualifies(t: Term, threshold: int, terms: dict[str, Term], lang: str) -> bool:
        if not (t.hits >= threshold and t.strong >= 1 and t.lower <= t.hits * 0.25):
            return False
        part_of_name = " " not in t.term and any(
            o.status in ACTIVE and " " in o.term and t.term in o.term.split() for o in terms.values())
        if _ordinary(t.term, lang) and not part_of_name:
            return False   # "Inspecting": palabra normal (aunque salga resaltada), no un nombre
        if has_uncommon_word(t.term, lang):
            return True
        # Palabra común ("Date", "Iris"): solo si forma parte de un nombre ya aprendido ("Kaname Date")
        if " " not in t.term:
            return any(o.status in ACTIVE and " " in o.term and t.term in o.term.split() for o in terms.values())
        return False

    # -------------------------------------------------------------- learning
    def observe(self, game: str, texts: list[str], threshold: int, learn: bool = True,
                lang: str = "en") -> list[str]:
        """Analiza textos nuevos del juego. Devuelve los términos recién aprendidos."""
        learned: list[str] = []
        # `with self._db` cierra siempre la transacción: el INSERT OR IGNORE la abre aunque el texto ya estuviera, y si
        # se queda abierta bloquea la escritura a cualquier otra instancia de la app ("database is locked").
        with self._lock, self._db:
            terms = self._load(game)
            for text in texts:
                h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]
                cur = self._db.execute("INSERT OR IGNORE INTO glossary_seen (game, h) VALUES (?, ?)", (game, h))
                if cur.rowcount == 0:
                    continue  # el mismo texto ya se contó (otra vez en pantalla, otra sesión...)
                touched: set[str] = set()
                for t in terms.values():
                    if t.status != "manual" and lowercase_occurs(t.term, text):
                        t.lower += 1
                        touched.add(t.term)
                for c in extract_candidates(text):
                    t = terms.get(c.term)
                    if t is None:
                        if not c.strong:
                            continue  # "Talk", "Follow Kaname Date": la mayúscula de inicio de frase no basta
                        t = terms[c.term] = Term(c.term, None, "candidate")
                    t.hits += 1
                    t.strong += int(c.strong)
                    touched.add(c.term)
                for name in touched:
                    t = terms[name]
                    if learn and t.status == "candidate" and self._qualifies(t, threshold, terms, lang):
                        t.status = "learned"
                        learned.append(name)
                        self.version += 1
                    elif t.status == "learned" and t.lower > t.hits * 0.25:
                        t.status = "candidate"  # resultó ser una palabra normal ("date")
                        self.version += 1
                    self._save(game, t)
        return learned

    # ------------------------------------------------------------- queries
    def protector(self, game: str, lang: str = "en") -> TermProtector:
        with self._lock:
            cached = self._protectors.get(game)
            if cached and cached[0] == self.version:
                return cached[1]
            terms = self._load(game)
            names = {w for o in terms.values() if o.status in ACTIVE and " " in o.term for w in o.term.split()}
            prot = TermProtector({t.term: t.translation for t in terms.values()
                                  if t.status in ACTIVE and (t.term in names or not _plain_word(t, lang))})
            self._protectors[game] = (self.version, prot)
            return prot

    def entries(self, game: str, include_candidates: bool = False) -> list[Term]:
        with self._lock:
            terms = self._load(game).values()
            out = [t for t in terms if include_candidates or t.status != "candidate"]
        order = {"manual": 0, "web": 1, "learned": 2, "candidate": 3, "ignored": 4}
        return sorted(out, key=lambda t: (order.get(t.status, 9), -t.hits, t.term.lower()))

    def games(self) -> list[str]:
        with self._lock:
            rows = self._db.execute("SELECT DISTINCT game FROM glossary_terms ORDER BY game").fetchall()
        return [r[0] for r in rows]

    # ------------------------------------------------------------- editing
    def set_term(self, game: str, term: str, translation: str | None = None, status: str = "manual") -> None:
        term = term.strip()
        if not term:
            return
        with self._lock:
            terms = self._load(game)
            t = terms.get(term) or Term(term, None, status)
            t.translation = (translation or "").strip() or None
            t.status = status
            terms[term] = t
            self._save(game, t)
            self._db.commit()
            self.version += 1

    def set_status(self, game: str, term: str, status: str) -> None:
        with self._lock:
            t = self._load(game).get(term)
            if t is None:
                return
            t.status = status
            self._save(game, t)
            self._db.commit()
            self.version += 1

    def delete(self, game: str, term: str) -> None:
        with self._lock:
            self._load(game).pop(term, None)
            self._db.execute("DELETE FROM glossary_terms WHERE game=? AND term=?", (game, term))
            self._db.commit()
            self.version += 1

    def _migrate(self) -> None:
        """Si cambian las reglas de aprendizaje, se olvida lo aprendido automáticamente con las viejas
        (lo añadido o corregido a mano se conserva siempre)."""
        row = self._db.execute("SELECT value FROM glossary_meta WHERE key='learn_rules'").fetchone()
        if row is None or int(row[0]) < LEARN_RULES_VERSION:
            self._db.execute("DELETE FROM glossary_terms WHERE status IN ('learned', 'candidate')")
            self._db.execute("DELETE FROM glossary_seen")
            self._db.execute("INSERT OR REPLACE INTO glossary_meta (key, value) VALUES ('learn_rules', ?)",
                             (str(LEARN_RULES_VERSION),))
            self._db.commit()

    # ------------------------------------------------------------ líneas
    def record_lines(self, game: str, texts: list[str]) -> None:
        """Recuerda los textos (estables) vistos en cada juego: es la base del editor de fan-traducciones."""
        if not texts:
            return
        now = time.time()
        with self._lock:
            self._db.executemany("INSERT OR IGNORE INTO game_lines (game, text, first_seen) VALUES (?, ?, ?)",
                                 [(game, t, now) for t in texts])
            self._db.commit()

    def forget_lines(self, game: str) -> int:
        """Olvida las frases vistas en un juego (p. ej. si se guardaron mal con una versión anterior)."""
        with self._lock:
            n = self._db.execute("DELETE FROM game_lines WHERE game=?", (game,)).rowcount
            self._db.commit()
        return n

    def lines(self, game: str) -> list[str]:
        with self._lock:
            rows = self._db.execute("SELECT text FROM game_lines WHERE game=? ORDER BY first_seen, rowid",
                                    (game,)).fetchall()
        return [r[0] for r in rows]

    def manual_terms(self, game: str) -> set[str]:
        with self._lock:
            return {t.term for t in self._load(game).values() if t.status in ("manual", "ignored")}

    # ------------------------------------------------------------- internet
    def add_web_terms(self, game: str, terms, meta: dict) -> int:
        """Guarda los términos encontrados en internet. No pisa lo tuyo ni lo que marcaste como ignorado."""
        added = 0
        with self._lock:
            known = self._load(game)
            for wt in terms:
                t = known.get(wt.term)
                if t is not None and t.status in ("manual", "ignored"):
                    continue
                if t is None:
                    t = known[wt.term] = Term(wt.term, None, "web")
                t.status = "web"
                if wt.translation:
                    t.translation = wt.translation  # nombre oficial en tu idioma (Wikidata)
                self._save(game, t)
                added += 1
            self._db.execute("INSERT OR REPLACE INTO glossary_meta (key, value) VALUES (?, ?)",
                             (f"web:{game}", json.dumps({**meta, "fetched_at": time.time(), "count": added})))
            self._db.commit()
            self.version += 1
        return added

    def web_info(self, game: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT value FROM glossary_meta WHERE key=?", (f"web:{game}",)).fetchone()
        return json.loads(row[0]) if row else None

    def needs_web_lookup(self, game: str, max_age_days: float = 30) -> bool:
        info = self.web_info(game)
        return info is None or time.time() - info.get("fetched_at", 0) > max_age_days * 86400

    def forget_learned(self, game: str) -> None:
        """Olvida lo aprendido automáticamente en un juego (no toca lo tuyo ni lo ignorado)."""
        with self._lock:
            self._games.pop(game, None)
            self._db.execute("DELETE FROM glossary_terms WHERE game=? AND status IN ('learned', 'candidate')",
                             (game,))
            self._db.execute("DELETE FROM glossary_seen WHERE game=?", (game,))
            self._db.commit()
            self.version += 1

    def clear_game(self, game: str) -> None:
        with self._lock:
            self._games.pop(game, None)
            self._db.execute("DELETE FROM glossary_terms WHERE game=?", (game,))
            self._db.execute("DELETE FROM glossary_seen WHERE game=?", (game,))
            self._db.commit()
            self.version += 1

    # ----------------------------------------------------------- import/export
    def export_json(self, game: str) -> str:
        data = {"game": game, "terms": [
            {"term": t.term, "translation": t.translation, "status": t.status}
            for t in self.entries(game, include_candidates=False)]}
        return json.dumps(data, ensure_ascii=False, indent=2)

    def import_json(self, game: str, raw: str) -> int:
        data = json.loads(raw)
        items = data.get("terms", []) if isinstance(data, dict) else data
        n = 0
        with self._lock:
            terms = self._load(game)
            for item in items:
                term = str(item.get("term", "")).strip()
                status = item.get("status", "manual")
                if not term or status not in ("learned", "manual", "ignored"):
                    continue
                t = terms.get(term) or Term(term, None, status)
                if t.status == "manual" and status != "manual":
                    continue  # lo editado a mano tiene prioridad
                t.translation = (item.get("translation") or None)
                t.status = status
                terms[term] = t
                self._save(game, t)
                n += 1
            self._db.commit()
            self.version += 1
        return n

    def close(self) -> None:
        with self._lock:
            self._db.close()


class GlossaryView:
    """Glosario ligado a un juego concreto (lo que usan el pipeline y el traductor)."""

    def __init__(self, glossary: Glossary, game: str, auto_learn: bool = True, threshold: int = 3,
                 enabled: bool = True, lang: str = "en"):
        self.glossary = glossary
        self.lang = "en" if lang in ("", "auto") else lang
        self.extra_terms: dict[str, str | None] = {}   # glosario de las fan-traducciones activas
        self._merged: tuple | None = None
        self.game = game or DEFAULT_GAME
        self.auto_learn = auto_learn
        self.threshold = max(2, int(threshold))
        self.enabled = enabled

    @property
    def version(self) -> int:
        return self.glossary.version

    def protector(self) -> TermProtector:
        if not self.enabled:
            return TermProtector({})
        base = self.glossary.protector(self.game)
        if not self.extra_terms:
            return base
        key = (self.glossary.version, id(self.extra_terms))
        if self._merged is None or self._merged[0] != key:
            # Glosario de la fan-traducción: manda sobre lo aprendido o lo de internet, pero no sobre lo tuyo
            mine = self.glossary.manual_terms(self.game)
            merged = dict(base.terms)
            for term, tr in self.extra_terms.items():
                if term not in mine:
                    merged[term] = tr
            ignored = {t.term for t in self.glossary.entries(self.game) if t.status == "ignored"}
            self._merged = (key, TermProtector({k: v for k, v in merged.items() if k not in ignored}))
        return self._merged[1]

    def observe(self, texts: list[str]) -> list[str]:
        self.glossary.record_lines(self.game, texts)
        if not self.enabled:
            return []
        return self.glossary.observe(self.game, texts, self.threshold, learn=self.auto_learn, lang=self.lang)
