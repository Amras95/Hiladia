"""Paquetes de fan-traducción instalados y búsqueda rápida de líneas."""
from __future__ import annotations

import json
import logging
import threading
from difflib import SequenceMatcher
from pathlib import Path

from .pack import FanPack, PackError, line_hash, normalize_key

log = logging.getLogger(__name__)

FUZZY_RATIO = 0.88


class FanStore:
    """Carpeta %APPDATA%/AriadnaGuide/fanpacks con un .json por paquete y un estado (activado/desactivado)."""

    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._state_path = root / "_state.json"
        self._lock = threading.Lock()
        self._packs: dict[str, FanPack] = {}
        self._enabled: dict[str, bool] = {}
        self.version = 0
        self._load()

    def _load(self) -> None:
        try:
            self._enabled = json.loads(self._state_path.read_text(encoding="utf-8"))
        except Exception:
            self._enabled = {}
        for f in sorted(self.root.glob("*.json")):
            if f.name.startswith("_"):
                continue
            try:
                pack = FanPack.from_json(f.read_text(encoding="utf-8"))
                self._packs[pack.id] = pack
            except PackError as exc:
                log.warning("Paquete de fan-traducción no válido %s: %s", f.name, exc)

    def _save_state(self) -> None:
        self._state_path.write_text(json.dumps(self._enabled, indent=2), encoding="utf-8")

    # ------------------------------------------------------------- gestión
    def install(self, raw: str | bytes | dict) -> FanPack:
        pack = FanPack.from_json(raw)
        with self._lock:
            (self.root / f"{pack.id}.json").write_text(pack.to_json(include_source=True), encoding="utf-8")
            self._packs[pack.id] = pack
            self._enabled.setdefault(pack.id, True)
            self._save_state()
            self.version += 1
        return pack

    def remove(self, pack_id: str) -> None:
        with self._lock:
            self._packs.pop(pack_id, None)
            self._enabled.pop(pack_id, None)
            (self.root / f"{pack_id}.json").unlink(missing_ok=True)
            self._save_state()
            self.version += 1

    def set_enabled(self, pack_id: str, on: bool) -> None:
        with self._lock:
            self._enabled[pack_id] = on
            self._save_state()
            self.version += 1

    def is_enabled(self, pack_id: str) -> bool:
        return self._enabled.get(pack_id, True)

    def packs(self) -> list[FanPack]:
        return sorted(self._packs.values(), key=lambda p: (p.game.title.lower(), p.name.lower()))

    def get(self, pack_id: str) -> FanPack | None:
        return self._packs.get(pack_id)

    def packs_for(self, game_id: str = "", title: str = "", qid: str = "", target_lang: str = "",
                  enabled_only: bool = True) -> list[FanPack]:
        out = []
        for p in self.packs():
            if enabled_only and not self.is_enabled(p.id):
                continue
            if target_lang and p.target_lang.split("-")[0] != target_lang.split("-")[0]:
                continue
            if p.game.matches(game_id=game_id, title=title, qid=qid):
                out.append(p)
        return out


class FanIndex:
    """Búsqueda de líneas de los paquetes activos de un juego (exacta por huella y aproximada por texto)."""

    def __init__(self, packs: list[FanPack], min_rank: int = 0):
        """`min_rank`: de los paquetes de la comunidad, solo las líneas hechas con un traductor al menos tan
        bueno como el que usa este jugador (si traduce con DeepL, no le valen las del traductor local)."""
        from ..cloud.community import rank_of

        packs = sorted(packs, key=lambda p: p.community)  # las fan-traducciones hechas a mano mandan
        self.packs = packs
        self._exact: dict[str, tuple[str, str]] = {}              # huella -> (traducción, id del paquete)
        self._buckets: dict[int, list[tuple[str, str, str]]] = {}  # longitud/8 -> [(clave, traducción, id)]
        self.glossary: dict[str, str | None] = {}
        for pack in packs:  # el primero tiene prioridad
            for ln in pack.lines:
                if pack.community and min_rank and rank_of(ln.e) < min_rank:
                    continue
                self._exact.setdefault(ln.key, (ln.tgt, pack.id))
                if ln.src:
                    k = normalize_key(ln.src)
                    self._buckets.setdefault(len(k) // 8, []).append((k, ln.tgt, pack.id))
            for e in pack.glossary:
                self.glossary.setdefault(e["term"], e.get("translation"))

    def __bool__(self) -> bool:
        return bool(self._exact or self.glossary)

    def __len__(self) -> int:
        return len(self._exact)

    def lookup(self, text: str) -> tuple[str, str] | None:
        hit = self._exact.get(line_hash(text))
        if hit:
            return hit
        k = normalize_key(text)
        if len(k) < 6:
            return None
        best, best_ratio = None, FUZZY_RATIO
        b = len(k) // 8
        for bucket in (b - 1, b, b + 1):
            for cand, tgt, pid in self._buckets.get(bucket, ()):
                if abs(len(cand) - len(k)) > max(3, len(k) // 10):
                    continue
                m = SequenceMatcher(None, cand, k)
                if m.real_quick_ratio() < best_ratio or m.quick_ratio() < best_ratio:
                    continue
                r = m.ratio()
                if r >= best_ratio:
                    best, best_ratio = (tgt, pid), r
        return best
