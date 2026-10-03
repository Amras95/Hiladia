"""Traducciones de la comunidad: qué se comparte, cómo se aplica y la app contra el servidor de verdad."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

os.environ.setdefault("A11Y_DATA_DIR", tempfile.mkdtemp())

from a11y.cloud import CommunityUploader, fetch_pack, is_shareable, rank_of  # noqa: E402
from a11y.fan import FanIndex, FanPack, line_hash  # noqa: E402
from a11y.translate import TranslationCache, TranslationService, Translator  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_what_is_shared():
    assert is_shareable("Well... we lost.", "Bueno... perdimos.")
    assert not is_shareable("Fender", "Fender")                       # sin traducir
    assert not is_shareable("Mail me at kay@example.com", "Escríbeme a kay@example.com")
    assert not is_shareable("Join discord.gg/abc https://x.y", "Únete")
    assert not is_shareable("Code 123456789", "Código 123456789")    # números largos (cuentas, códigos)
    assert not is_shareable("@Miguel95 says hi", "@Miguel95 saluda")


def test_community_pack_never_beats_handmade_or_better_translator():
    h = line_hash("Well... we lost.")
    fan = FanPack.from_json({"format": "ariadna-fantranslation/1", "id": "equipo-x", "name": "Equipo X",
                             "game": {"title": "AAI"}, "target_lang": "es",
                             "lines": [{"src": "Well... we lost.", "tgt": "FAN"}]})
    com = FanPack.from_json({"format": "ariadna-fantranslation/1", "id": "comunidad-gk12-es", "name": "Com",
                             "game": {"title": "AAI"}, "target_lang": "es", "community": True,
                             "lines": [{"h": h, "tgt": "COMUNIDAD", "e": "local"},
                                       {"h": line_hash("Options"), "tgt": "Opciones", "e": "deepl"}]})
    assert com.community and com.lines[0].e == "local"
    assert FanIndex([com, fan]).lookup("Well... we lost.")[0] == "FAN"      # la hecha a mano manda
    idx = FanIndex([com], min_rank=rank_of("deepl"))                          # este jugador usa DeepL
    assert idx.lookup("Well... we lost.") is None                             # la del traductor local no le vale
    assert idx.lookup("Options")[0] == "Opciones"


class Echo(Translator):
    name = "deepl"

    def translate_many(self, texts, src, tgt):
        return [f"ES:{t}" for t in texts]


def test_best_cached_reports_engine(tmp_path):
    svc = TranslationService(Echo(), TranslationCache(tmp_path / "c.sqlite"), "en", "es")
    svc.translate(["Well... we lost."])
    assert svc.best_cached(["Well... we lost.", "nunca visto"]) == {"Well... we lost.": ("ES:Well... we lost.",
                                                                                          "deepl")}


class FakeSession:
    def __init__(self):
        self.posts = []
        self.headers = {}

    def post(self, url, json=None, timeout=None):
        self.posts.append(json)

        class R:
            status_code = 200
        return R()


def test_uploader_sends_only_new_or_better(tmp_path):
    best = {"Well... we lost.": ("Bueno... perdimos.", "local"), "Fender": ("Fender", "local")}
    sess = FakeSession()
    up = CommunityUploader("https://x", "0123456789abcdef", {"id": "GK12.exe", "title": "AAI"}, "en", "es",
                           resolve=lambda keys: {k: best[k] for k in keys if k in best},
                           state_path=tmp_path / "sent.json", session=sess)
    try:
        up.note(["Well... we lost.", "Fender"])
        assert up.flush() == 1
        body = sess.posts[0]
        assert body["game"]["id"] == "gk12.exe" and body["lines"][0]["e"] == "local"
        assert "Well" not in str(body)                       # el texto original nunca sale del PC
        up.note(["Well... we lost."])
        assert up.flush() == 0                               # ya estaba
        best["Well... we lost."] = ("Bueno... hemos perdido.", "deepl-ctx")
        up.note(["Well... we lost."])
        assert up.flush() == 1                               # la buena sí (sustituye a la rápida)
    finally:
        up.close(0)


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.mark.skipif(shutil.which("node") is None, reason="sin Node.js")
def test_end_to_end_with_the_real_worker(tmp_path):
    port = _free_port()
    proc = subprocess.Popen(["node", "--no-warnings", str(ROOT / "cloud/worker/test/serve.mjs"), str(port)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), 0.1).close()
                break
            except OSError:
                time.sleep(0.1)
        best = {"Well... we lost.": ("Bueno... hemos perdido.", "deepl-ctx"),
                "Options": ("Opciones", "deepl-ctx")}
        for client in ("aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb"):   # dos jugadores
            up = CommunityUploader(url, client, {"id": "gk12", "title": "Ace Attorney Investigations Collection",
                                                 "process": "GK12.exe"}, "en", "es",
                                   resolve=lambda keys: {k: best[k] for k in keys if k in best})
            up.note(best)
            assert up.flush() == 2, up.last_error
            up.close(0)
        data = fetch_pack(url, "gk12", "en", "es")            # un tercer jugador descarga
        pack = FanPack.from_json(data)
        assert pack.community and len(pack.lines) == 2
        idx = FanIndex([pack], min_rank=rank_of("local"))
        assert idx.lookup("WELL... we lost")[0] == "Bueno... hemos perdido."   # reconoce la línea por su huella
        assert fetch_pack(url, "otro-juego", "en", "es") is None
    finally:
        proc.terminate()
        proc.wait(5)


def test_pipeline_notes_finished_translations():
    import numpy as np

    from a11y.capture import Frame
    from a11y.config import TranslationConfig
    from a11y.layers.translation import TranslationPipeline
    from a11y.ocr import OcrEngine, OcrLine

    class O(OcrEngine):
        def recognize(self, img):
            return [OcrLine("Well... we lost. Von Karma got us.", 100, 900, 700, 40, 0.95),
                    OcrLine("Fender", 100, 820, 150, 40, 0.95)]

    class G:
        def grab(self):
            img = np.full((1080, 1920, 3), 40, np.uint8)
            img[900:940, 100:800:7] = 230
            img[820:860, 100:250:7] = 230
            return Frame(img, 0, 0, (0, 0, 1920, 1080))

        def close(self):
            pass

    class Same(Translator):
        name = "t"

        def translate_many(self, t, s, g):
            return [x if x == "Fender" else f"ES:{x}" for x in t]

    noted = []

    class C:
        def note(self, keys):
            noted.extend(keys)

    p = TranslationPipeline(G(), O(), TranslationService(Same(), None, "en", "es"),
                            TranslationConfig(stability_passes=1, ignore_dimmed=False))
    p.community = C()
    p.step()
    assert noted == ["Well... we lost. Von Karma got us."]   # "Fender" no se tradujo: no se comparte
