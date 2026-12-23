"""Actualizador: sin internet; las respuestas de GitHub son simuladas."""
import hashlib
import os

import pytest
import requests

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from a11y import updater as u  # noqa: E402

DATA = b"instalador" * 1000


def answer(version="9.0.0", **asset):
    name = f"Hiladia-Setup-{version}.exe"
    a = {"name": name, "size": len(DATA), "digest": "sha256:" + hashlib.sha256(DATA).hexdigest(),
         "browser_download_url": f"https://github.com/{u.REPO}/releases/download/v{version}/{name}"} | asset
    return {"tag_name": f"v{version}", "body": "Arreglos", "assets": [a]}


class Reply:
    def __init__(self, data=None, status=200, body=b""):
        self.data, self.status_code, self.body = data, status, body

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))

    def iter_content(self, n):
        yield from (self.body[i:i + 1000] for i in range(0, len(self.body), 1000))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("A11Y_DATA_DIR", str(tmp_path))


def serve(monkeypatch, reply):
    monkeypatch.setattr(u.requests, "get", lambda *a, **k: reply)


def test_versions_are_compared_as_numbers():
    assert u.newer("0.10.0", "0.9.9") and u.newer("v1.0.0", "0.25.0")
    assert not u.newer("0.25.0", "0.25.0") and not u.newer("0.24.9", "0.25.0") and not u.newer("rara", "0.25.0")


def test_check(monkeypatch):
    serve(monkeypatch, Reply(answer()))
    assert u.check().version == "9.0.0"
    serve(monkeypatch, Reply(answer("0.0.1")))
    assert u.check() is None
    serve(monkeypatch, Reply(status=404))
    assert u.check() is None
    for bad in (Reply(status=500), Reply([])):
        serve(monkeypatch, bad)
        with pytest.raises(u.UpdateError):
            u.check()


@pytest.mark.parametrize("asset", [
    {"browser_download_url": "https://malo.example/Hiladia-Setup-9.0.0.exe"},
    {"browser_download_url": "https://github.com/otro/Hiladia/releases/download/v9.0.0/Hiladia-Setup-9.0.0.exe"},
    {"digest": None}, {"digest": "md5:123"}, {"size": 0}, {"size": 10**12}, {"name": "otro.exe"}])
def test_untrusted_files_are_not_offered(asset):
    assert u.read_release(answer(**asset)) is None


def test_download_checks_the_file(monkeypatch):
    rel, seen = u.read_release(answer()), []
    serve(monkeypatch, Reply(body=DATA))
    f = u.download(rel, seen.append)
    assert f.read_bytes() == DATA and seen[-1] == 100
    u.clean()
    assert not f.exists()
    for body in (DATA[:-1] + b"X", DATA[:-5], DATA + b"mas"):
        serve(monkeypatch, Reply(body=body))
        with pytest.raises(u.UpdateError):
            u.download(rel)
        assert list(u.folder().iterdir()) == []
    serve(monkeypatch, Reply(body=DATA))
    with pytest.raises(u.Cancelled):
        u.download(rel, cancelled=lambda: True)
    assert list(u.folder().iterdir()) == []


def test_only_installed_copies_update_themselves(monkeypatch, tmp_path):
    assert not u.can_install()
    monkeypatch.setattr(u.sys, "frozen", True, raising=False)
    monkeypatch.setattr(u.sys, "executable", str(tmp_path / "Hiladia.exe"))
    assert not u.can_install()
    (tmp_path / "Desinstalar.exe").touch()
    assert u.can_install()


def test_banner(monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from a11y.ui import update_banner as ub
    app = QApplication.instance() or QApplication([])

    def wait(b):
        b.job.wait()
        app.processEvents()

    b, got = ub.UpdateBanner(), []
    b.ready.connect(got.append)
    serve(monkeypatch, Reply(status=500))
    b.check()
    wait(b)
    assert b.isHidden()                                  # al abrir, un fallo de conexión no molesta
    b.check(manual=True)
    wait(b)
    assert "conexión" in b.text.text() and b.go.isHidden()
    serve(monkeypatch, Reply(answer()))
    b.check()
    wait(b)
    assert not b.isHidden() and "9.0.0" in b.text.text() and "Arreglos" in b.text.text() and not got
    monkeypatch.setattr(ub.updater, "can_install", lambda: True)
    serve(monkeypatch, Reply(body=b"roto"))
    b.go.click()
    wait(b)
    assert "dañada" in b.text.text() and not b.go.isHidden() and not got
    serve(monkeypatch, Reply(body=DATA))
    b.go.click()
    wait(b)
    assert len(got) == 1 and got[0].read_bytes() == DATA
