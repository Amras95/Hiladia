"""Compartir y descargar traducciones de la comunidad.

Qué se sube (solo si el jugador lo acepta; Ajustes → Comunidad):
- la HUELLA del texto original (no el texto: así no se publica el guion del juego, que tiene derechos de autor;
  para reconocer la línea en pantalla basta con la huella),
- la traducción y con qué traductor se hizo (DeepL, Claude, local…),
- el juego y los idiomas, y un identificador aleatorio de la instalación (para no contar dos veces el mismo voto).
No se sube nada que parezca un dato personal (correos, enlaces, @usuarios, números largos), ni lo que salió
de una fan-traducción ya instalada.

El servidor (cloud/worker) guarda, para cada línea, la traducción del mejor traductor y, entre iguales, la que
más jugadores comparten. Al empezar a jugar, la app descarga ese paquete y lo usa como una fan-traducción más.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from pathlib import Path

from ..fan.pack import line_hash, normalize_key

log = logging.getLogger(__name__)

# Dirección del servidor de la comunidad (el Worker de cloud/worker una vez publicado). Vacía = desactivado,
# salvo que se ponga otra en Ajustes → Comunidad.
COMMUNITY_URL = ""

ENGINE_RANK = {"manual": 5, "fan": 5, "claude": 4, "deepl": 4, "deepl-ctx": 4, "llm": 3, "microsoft": 3,
               "google": 2, "local": 1, "argos": 1}

FLUSH_SECONDS = 90
BATCH = 500

_PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.\w+|https?://|www\.|@\w{2,}|\d{5,}", re.I)


def rank_of(engine: str) -> int:
    return ENGINE_RANK.get(engine, 0)


def is_shareable(original: str, translation: str) -> bool:
    """¿Se puede compartir? Texto del juego con traducción de verdad y sin pinta de dato personal."""
    if not original or not translation:
        return False
    k = normalize_key(original)
    if len(k) < 2 or len(original) > 600 or len(translation) > 600:
        return False
    if normalize_key(translation) == k:
        return False  # no se tradujo (nombres, títulos…)
    if _PERSONAL.search(original) or _PERSONAL.search(translation):
        return False  # correos, enlaces, @usuarios, números largos (chats, códigos, cuentas)
    return True


def pack_id_for(game_id: str, tgt: str) -> str:
    return f"comunidad-{game_id}-{tgt.split('-')[0]}"[:80]


def _clean_id(game_id: str) -> str:
    gid = re.sub(r"[^a-z0-9._-]+", "-", (game_id or "").lower()).strip("-.")
    return gid[:80] or "general"


def fetch_pack(base_url: str, game_id: str, src: str, tgt: str, timeout: float = 15.0) -> dict | None:
    """Paquete de la comunidad para ese juego e idioma (formato de fan-traducción), o None si aún no hay."""
    import requests

    from ..glossary.web import USER_AGENT

    url = f"{base_url.rstrip('/')}/v1/pack/{_clean_id(game_id)}/{src}/{tgt}"
    r = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


class CommunityUploader:
    """Va apuntando las líneas traducidas mientras se juega y las sube en lotes, en segundo plano."""

    def __init__(self, base_url: str, client_id: str, game: dict, src: str, tgt: str,
                 resolve, state_path: Path | None = None, session=None):
        """`game`: {"id", "title", "process", "qid"}; `resolve(keys)` -> {texto: (traducción, motor)} con la
        mejor traducción guardada de cada texto (la de la caché)."""
        self.url = base_url.rstrip("/")
        self.client = client_id
        self.game = {**game, "id": _clean_id(game.get("id", ""))}
        self.src = "en" if src in ("", "auto") else src
        self.tgt = tgt
        self.resolve = resolve
        self.state_path = state_path
        self._session = session
        self._lock = threading.Lock()
        self._pending: set[str] = set()
        self._sent: dict[str, int] = {}   # huella -> calidad del traductor de lo ya subido
        self.sent_total = 0
        self.last_error = ""
        self._stop = threading.Event()
        self._load()
        self._thread = threading.Thread(target=self._loop, name="community", daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- estado
    def _state_key(self) -> str:
        return f"{self.game['id']}|{self.src}|{self.tgt}"

    def _load(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            self._sent = {h: int(r) for h, r in data.get(self._state_key(), {}).items()}
        except Exception:
            log.debug("No se pudo leer el estado de la comunidad", exc_info=True)

    def _save(self) -> None:
        if not self.state_path:
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else {}
            data[self._state_key()] = self._sent
            self.state_path.write_text(json.dumps(data), encoding="utf-8")
        except Exception:
            log.debug("No se pudo guardar el estado de la comunidad", exc_info=True)

    # ------------------------------------------------------------------ api
    def note(self, keys) -> None:
        """Textos del juego ya traducidos y estables (se suben en el próximo lote)."""
        with self._lock:
            self._pending.update(k for k in keys if k)

    def flush(self) -> int:
        with self._lock:
            keys, self._pending = list(self._pending), set()
        if not keys:
            return 0
        try:
            best = self.resolve(keys)
        except Exception as exc:
            log.debug("Comunidad: no se pudieron leer las traducciones: %s", exc)
            with self._lock:
                self._pending.update(keys)
            return 0
        lines = []
        for key, (tr, engine) in best.items():
            if not is_shareable(key, tr):
                continue
            h, r = line_hash(key), rank_of(engine)
            if r <= 0 or self._sent.get(h, 0) >= r:
                continue  # ya se subió igual o mejor
            lines.append({"h": h, "t": tr, "e": engine})
        sent = 0
        for i in range(0, len(lines), BATCH):
            chunk = lines[i:i + BATCH]
            if not self._post(chunk):
                with self._lock:  # se reintenta en el próximo lote
                    self._pending.update(k for k in keys)
                break
            for ln in chunk:
                self._sent[ln["h"]] = max(self._sent.get(ln["h"], 0), rank_of(ln["e"]))
            sent += len(chunk)
        if sent:
            self.sent_total += sent
            self._save()
            log.info("Comunidad: %d líneas compartidas de %s", sent, self.game.get("title") or self.game["id"])
        return sent

    def _post(self, lines: list[dict]) -> bool:
        import requests

        from ..glossary.web import USER_AGENT

        if self._session is None:
            self._session = requests.Session()
            self._session.headers["User-Agent"] = USER_AGENT
        body = {"client": self.client, "game": self.game, "src": self.src, "tgt": self.tgt, "lines": lines}
        try:
            r = self._session.post(f"{self.url}/v1/contribute", json=body, timeout=15)
        except Exception as exc:
            self.last_error = f"no se pudo conectar con el servidor de la comunidad ({exc.__class__.__name__})"
            return False
        if r.status_code == 429:
            self.last_error = "límite diario de la comunidad alcanzado"
            return True  # no insistir hoy
        if r.status_code != 200:
            self.last_error = f"el servidor de la comunidad respondió {r.status_code}"
            return False
        self.last_error = ""
        return True

    def _loop(self) -> None:
        while not self._stop.wait(FLUSH_SECONDS):
            self.flush()

    def close(self, wait: float = 3.0) -> None:
        """Último envío (sin bloquear más de `wait` segundos) y parar."""
        self._stop.set()
        t = threading.Thread(target=self.flush, name="community-final", daemon=True)
        t.start()
        t.join(wait)
