"""Fan-traducciones: formato, reconocimiento de líneas, prioridad, búsqueda en repositorios y glosario."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from a11y.capture import Frame
from a11y.config import TranslationConfig
from a11y.fan import FanIndex, FanPack, FanStore, PackError, line_hash
from a11y.fan import registry
from a11y.glossary import Glossary, GlossaryView
from a11y.layers.translation import TranslationPipeline
from a11y.ocr import OcrEngine, OcrLine
from a11y.translate import TranslationService, Translator

PACK = {
    "format": "ariadna-fantranslation/1", "id": "aai-collection-es-equipo-x",
    "name": "Equipo X", "game": {"title": "Ace Attorney Investigations Collection", "process": ["GK12.exe"],
                                 "wikidata": "Q1"},
    "source_lang": "en", "target_lang": "es", "authors": ["Equipo X"], "version": "1.2",
    "glossary": [{"term": "Logic Chess", "translation": "Ajedrez lógico"}, {"term": "Fender"}],
    "lines": [{"src": "Well... we lost. Von Karma did a real number on us.",
               "tgt": "Pues... hemos perdido. Von Karma nos ha pasado por encima."},
              {"h": line_hash("Resume playing from this saved game data?"), "tgt": "¿Seguir con esta partida?"}],
}


class Machine(Translator):
    name = "machine"

    def __init__(self):
        self.sent = []

    def translate_many(self, texts, src, tgt):
        self.sent += texts
        return ["MÁQUINA " + t for t in texts]


def test_pack_validation_and_roundtrip():
    pack = FanPack.from_json(json.dumps(PACK))
    assert pack.id == PACK["id"] and len(pack.lines) == 2
    again = FanPack.from_json(pack.to_json(include_source=False))
    assert all(not ln.src for ln in again.lines)                   # sin texto original: solo huellas
    assert again.lines[0].key == pack.lines[0].key
    with pytest.raises(PackError):
        FanPack.from_json({"format": "otro"})
    with pytest.raises(PackError):
        FanPack.from_json({**PACK, "id": "Con Espacios"})


def test_index_matches_ocr_variants():
    idx = FanIndex([FanPack.from_json(PACK)])
    # misma frase con mayúsculas/espacios/puntuación distintas -> huella exacta
    assert idx.lookup("Resume playing from this saved game data ?")[0] == "¿Seguir con esta partida?"
    # errores de OCR -> coincidencia aproximada (solo para líneas con texto original)
    assert idx.lookup("Well... we lost. Von Karma dld a real nunber on us.")[0].startswith("Pues...")
    assert idx.lookup("Well... we won. Von Karma did nothing to us.") is None
    assert idx.glossary == {"Logic Chess": "Ajedrez lógico", "Fender": None}


def test_store_enable_and_game_matching(tmp_path):
    store = FanStore(tmp_path / "fan")
    store.install(json.dumps(PACK))
    assert [p.id for p in store.packs_for(game_id="GK12", target_lang="es")] == [PACK["id"]]
    assert store.packs_for(title="ace attorney investigations collection")       # por título
    assert store.packs_for(qid="Q1") and not store.packs_for(game_id="OtroJuego")
    assert not store.packs_for(game_id="GK12", target_lang="fr")                  # otro idioma
    store.set_enabled(PACK["id"], False)
    assert not store.packs_for(game_id="GK12")
    assert FanStore(tmp_path / "fan").packs_for(game_id="GK12", enabled_only=False)  # persiste


def test_fan_line_beats_machine_and_glossary_merges(tmp_path):
    g = Glossary(tmp_path / "g.sqlite")
    g.set_term("GK12", "Fender", "Fénder", status="manual")  # lo tuyo manda sobre el paquete
    view = GlossaryView(g, "GK12")
    idx = FanIndex([FanPack.from_json(PACK)])
    view.extra_terms = idx.glossary
    m = Machine()
    svc = TranslationService(m, None, "en", "es", view, fan=idx)
    out = svc.translate(["Resume playing from this saved game data?", "Play Logic Chess with Fender."])
    assert out["Resume playing from this saved game data?"] == "¿Seguir con esta partida?"
    assert m.sent and "Resume" not in m.sent[0]                    # la línea del fan no se envía al traductor
    assert out["Play Logic Chess with Fender."] == "MÁQUINA Play Ajedrez lógico with Fénder."
    assert svc.stats.fan_hits == 1


class OneLine(OcrEngine):
    def recognize(self, img):
        return [OcrLine("Resume playing from this saved game data?", 10, 10, 500, 30, 0.9)]


class Still:
    img = np.full((80, 600, 3), 20, dtype=np.uint8)

    def grab(self):
        return Frame(self.img, 0, 0, (0, 0, 600, 80))

    def close(self):
        pass


def test_pipeline_shows_fan_line_immediately_and_records_lines(tmp_path):
    g = Glossary(tmp_path / "g.sqlite")
    view = GlossaryView(g, "GK12")
    svc = TranslationService(Machine(), None, "en", "es", view, fan=FanIndex([FanPack.from_json(PACK)]))
    p = TranslationPipeline(Still(), OneLine(), svc, TranslationConfig(stability_passes=3, ignore_dimmed=False))
    assert p.step().items[0].translation == "¿Seguir con esta partida?"  # sin esperar a la estabilidad
    for _ in range(3):
        p.step()
    assert g.lines("GK12") == ["Resume playing from this saved game data?"]  # base del editor


def test_registry_search_and_download(monkeypatch):
    index = {"format": "ariadna-fanindex/1", "packs": [
        {**FanPack.from_json(PACK).summary(), "url": "https://x/packs/aai.json"},
        {"id": "otro-fr", "name": "FR", "game_title": "Ace Attorney Investigations Collection",
         "target_lang": "fr", "url": "https://x/packs/fr.json"},
        {"id": "zelda-es", "name": "Zelda", "game_title": "Zelda", "target_lang": "es", "url": "https://x/z.json"}]}
    monkeypatch.setattr(registry, "_get_json", lambda url, timeout=15: index if url.endswith("index.json") else PACK)
    found, errors = registry.search(["https://x/index.json"], game_id="GK12", target_lang="es")
    assert [e.id for e in found] == [PACK["id"]] and not errors
    assert registry.download(found[0]).name == "Equipo X"
    found_all, _ = registry.search(["https://x/index.json"], title="Ace Attorney Investigations Collection")
    assert {e.id for e in found_all} == {PACK["id"], "otro-fr"}


def test_build_index_tool(tmp_path):
    packs = tmp_path / "packs"
    packs.mkdir()
    (packs / f"{PACK['id']}.json").write_text(json.dumps(PACK), encoding="utf-8")
    tool = Path(__file__).resolve().parents[1] / "tools" / "build_fan_index.py"
    r = subprocess.run([sys.executable, str(tool), "--packs", str(packs), "--base-url", "https://x/packs",
                        "--out", str(tmp_path / "index.json")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    idx = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert idx["packs"][0]["url"] == f"https://x/packs/{PACK['id']}.json" and idx["packs"][0]["lines"] == 2
