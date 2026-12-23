"""Limpieza entre pruebas: los overlays de una prueba no siguen vivos (con sus temporizadores) en la siguiente.

Sin esto, los temporizadores de overlays de pruebas anteriores se disparan cuando otra prueba procesa eventos
de Qt, y si el recolector de basura los destruye justo entonces, Qt falla (segfault) al entregar el evento.
"""
import gc
import os
import sys

import pytest

if sys.platform == "win32":
    # En modo "offscreen" Qt no encuentra las fuentes de Windows y mide las letras con unas anchuras inventadas
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))


@pytest.fixture(autouse=True)
def _close_qt_widgets():
    yield
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return
    app = QApplication.instance()
    if app is None:
        return
    for w in list(QApplication.topLevelWidgets()):
        for t in w.findChildren(QTimer):
            t.stop()
        w.hide()
        w.deleteLater()
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()
