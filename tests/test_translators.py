"""Traductor local (con modelo simulado), reserva automática y limitador de Google."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pytest

from a11y.capture import Frame
from a11y.config import TranslationConfig
from a11y.layers.translation import TranslationPipeline
from a11y.ocr import OcrEngine, OcrLine
from a11y.translate import TranslationError, TranslationService, Translator
from a11y.translate.engines import GoogleTranslator

sentencepiece = pytest.importorskip("sentencepiece")
ctranslate2 = pytest.importorskip("ctranslate2")

from a11y.translate import local as local_mod  # noqa: E402
from a11y.translate.local import LocalTranslator, ModelPackage, ModelStore, split_sentences  # noqa: E402


@pytest.fixture(scope="module")
def sp_model(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("sp")
    corpus = d / "corpus.txt"
    corpus.write_text("\n".join(["Welcome traveler the gate is sealed", "Find the three keys to open it",
                                 "Continue Load Options Gallery Exit Game", "Kaname Date entered the Somnium"] * 50),
                      encoding="utf-8")
    sentencepiece.SentencePieceTrainer.train(input=str(corpus), model_prefix=str(d / "sp"), vocab_size=50,
                                             character_coverage=1.0, model_type="unigram")
    return d / "sp.model"


class FakeCT2:
    """Simula ctranslate2.Translator: devuelve los mismos tokens (con el prefijo si se pide)."""

    instances: list["FakeCT2"] = []

    def __init__(self, path, **kwargs):
        self.path = path
        self.kwargs = kwargs
        self.calls = 0
        FakeCT2.instances.append(self)

    def translate_batch(self, tokens, target_prefix=None, **kw):
        self.calls += 1

        class R:
            def __init__(self, hyp):
                self.hypotheses = [hyp]

        return [R((p or []) + t) for t, p in zip(tokens, target_prefix or [None] * len(tokens))]


def make_package_zip(tmp: Path, sp: Path, name: str, prefix: str = "") -> Path:
    z = tmp / f"{name}.argosmodel"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(f"{name}/model/model.bin", b"fake")
        zf.write(sp, f"{name}/sentencepiece.model")
        zf.writestr(f"{name}/metadata.json", json.dumps({"target_prefix": prefix}))
    return z


@pytest.fixture
def store(tmp_path, sp_model, monkeypatch):
    monkeypatch.setattr(ctranslate2, "Translator", FakeCT2)
    FakeCT2.instances.clear()
    s = ModelStore(tmp_path / "models")
    s._index = [ModelPackage("en", "es", "1.0", ["https://x/en_es"]),
                ModelPackage("ja", "en", "1.1", ["https://x/ja_en"]),
                ModelPackage("en", "ja", "1.1", ["https://x/en_ja"])]

    def fake_download(pkg, progress=None):
        if progress:
            progress(f"Descargando modelo {pkg.from_code}→{pkg.to_code}: 50 %")
        z = make_package_zip(tmp_path, sp_model, pkg.dirname, prefix="__es__" if pkg.to_code == "es" else "")
        return s.install_zip(pkg, z)

    monkeypatch.setattr(s, "download", fake_download)
    return s


def test_route_direct_and_pivot(store):
    assert [p.dirname for p in store.route("en", "es")] == ["translate-en_es-1_0"]
    assert [(p.from_code, p.to_code) for p in store.route("ja", "es")] == [("ja", "en"), ("en", "es")]
    assert store.route("auto", "es")[0].from_code == "en"
    with pytest.raises(TranslationError):
        store.route("ko", "es")


def test_local_translator_downloads_loads_and_translates(store):
    msgs: list[str] = []
    tr = LocalTranslator(store, threads=2, progress=msgs.append)
    assert not tr.ready("ja", "es")
    out = tr.translate_many(["Find the three keys. Continue", "Load"], "ja", "es")
    assert tr.ready("ja", "es")
    assert any("Descargando" in m for m in msgs)
    assert len(FakeCT2.instances) == 2                     # ja→en y en→es encadenados
    assert all(i.kwargs["intra_threads"] == 2 for i in FakeCT2.instances)
    assert out[1] == "Load"                                # el falso modelo devuelve lo mismo
    assert "__es__" not in out[0]                          # se quita el prefijo de idioma
    assert out[0].replace(" ", "") == "Findthethreekeys.Continue"


def test_split_sentences():
    assert split_sentences("Hello there. How are you? Fine!") == ["Hello there.", "How are you?", "Fine!"]
    assert split_sentences("No punctuation") == ["No punctuation"]


def test_bundled_index_has_spanish():
    data = json.loads(local_mod.BUNDLED_INDEX.read_text(encoding="utf-8"))
    assert any(p["from_code"] == "en" and p["to_code"] == "es" for p in data)


# ------------------------------------------------------------- reserva
class Blocked(Translator):
    name = "google"
    online = True

    def __init__(self):
        self.calls = 0

    def translate_many(self, texts, src, tgt):
        self.calls += 1
        raise TranslationError("Google ha limitado", rate_limited=True)


class Offline(Translator):
    name = "local"
    online = False

    def translate_many(self, texts, src, tgt):
        return ["ES " + t for t in texts]


def test_service_switches_to_local_when_blocked():
    primary = Blocked()
    svc = TranslationService(primary, None, "en", "es", fallback=Offline())
    assert svc.translate(["Continue"]) == {"Continue": "ES Continue"}
    assert svc.using_fallback
    assert svc.translate(["Load"]) == {"Load": "ES Load"}
    assert primary.calls == 1  # durante la pausa ni se intenta Google


def test_google_self_limits_before_being_blocked():
    g = GoogleTranslator()
    g.MIN_INTERVAL = 0
    g._history.extend([__import__("time").monotonic()] * g.MAX_PER_MINUTE)
    with pytest.raises(TranslationError) as e:
        g._request("hi", "en", "es")
    assert e.value.rate_limited


# ------------------------------------------------------- ruido del OCR
class NoisyOcr(OcrEngine):
    def __init__(self):
        self.texts = ["Welcome to the Gallery of memories", "Welcome to the Ga1lery of memories",
                      "Welcome to the Gallery of memorles", "You have 3 keys left now",
                      "You have 4 keys left now"]
        self.i = -1

    def recognize(self, img):
        self.i += 1
        return [OcrLine(self.texts[min(self.i, len(self.texts) - 1)], 0, 0, 300, 30, 0.99)]


class Changing:
    def __init__(self):
        self.i = 0

    def grab(self):
        self.i += 1
        return Frame(np.random.default_rng(self.i).integers(0, 255, (80, 200, 3), dtype=np.uint8), 0, 0,
                     (0, 0, 200, 80))

    def close(self):
        pass


class Counting(Translator):
    name = "count"

    def __init__(self):
        self.sent: list[str] = []

    def translate_many(self, texts, src, tgt):
        self.sent.extend(texts)
        return ["ES " + t for t in texts]


def test_ocr_noise_reuses_translation_but_numbers_do_not():
    tr = Counting()
    p = TranslationPipeline(Changing(), NoisyOcr(), TranslationService(tr, None, "en", "es"),
                            TranslationConfig(ignore_dimmed=False, stability_passes=1))
    for _ in range(5):
        p.step()
    assert tr.sent == ["Welcome to the Gallery of memories", "You have 3 keys left now", "You have 4 keys left now"]
