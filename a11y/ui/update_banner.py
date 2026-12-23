"""Aviso de versión nueva dentro de la ventana. Nunca aparece encima del juego."""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from .. import APP_NAME, VERSION, updater

log = logging.getLogger(__name__)


class _Job(QThread):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int)

    def __init__(self, work, parent=None):
        super().__init__(parent)
        self._work, self.cancel = work, False

    def run(self) -> None:
        try:
            self.done.emit(self._work(self))
        except updater.Cancelled:
            pass
        except updater.UpdateError as exc:
            log.warning("Actualización: %s", exc.__cause__ or exc)
            self.failed.emit(str(exc))
        except Exception:
            log.exception("Actualización: error inesperado")
            self.failed.emit("No se ha podido actualizar.")


class UpdateBanner(QFrame):
    ready = Signal(object)      # instalador descargado y comprobado: hay que instalar y salir

    def __init__(self):
        super().__init__()
        self.setProperty("role", "card")
        self.release: updater.Release | None = None
        self.job: _Job | None = None
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        self.text = QLabel()
        self.text.setTextFormat(Qt.PlainText)               # las notas vienen de internet
        self.text.setWordWrap(True)
        v.addWidget(self.text)
        self.bar = QProgressBar()
        self.bar.setAccessibleName("Descarga de la versión nueva")
        v.addWidget(self.bar)
        row = QHBoxLayout()
        self.go = QPushButton("Actualizar")
        self.go.setProperty("role", "primary")
        self.no = QPushButton("Ahora no")
        row.addWidget(self.go)
        row.addWidget(self.no)
        row.addStretch(1)
        v.addLayout(row)
        self.go.clicked.connect(self._start)
        self.no.clicked.connect(self._dismiss)
        self.hide()

    def check(self, manual: bool = False) -> None:
        """Al abrir, solo avisa si hay algo nuevo. Si lo pide el usuario, contesta siempre."""
        if self.job is not None and self.job.isRunning():
            return
        self._run(lambda _job: updater.check(), lambda rel: self._found(rel, manual), self._message if manual else None)
        if manual:
            self._message("Buscando una versión nueva…")

    def _run(self, work, done, failed) -> None:
        self.job = _Job(work, self)
        self.job.done.connect(done)
        if failed:
            self.job.failed.connect(failed)
        self.job.progress.connect(self.bar.setValue)
        self.job.start()

    def _message(self, text: str) -> None:
        self.text.setText(text)
        self.bar.hide()
        self.go.setVisible(self.release is not None)
        self.no.setText("Cerrar" if self.release is None else "Ahora no")
        self.show()

    def _found(self, rel, manual: bool) -> None:
        self.release = rel
        if rel is None:
            if manual:
                self._message(f"Ya tienes la última versión ({VERSION}).")
            return
        self.go.setText("Actualizar" if updater.can_install() else "Abrir la página de descarga")
        notes = f"\n{rel.notes[:600]}" if rel.notes else ""
        self._message(f"Hay una versión nueva de {APP_NAME}: {rel.version} (tienes la {VERSION}).{notes}\n"
                      f"Se descargan {rel.size // 1_000_000} MB. {APP_NAME} se cerrará y volverá a abrirse. Tus ajustes se conservan.")

    def _start(self) -> None:
        if not updater.can_install():
            QDesktopServices.openUrl(QUrl(updater.PAGE))
            return
        rel = self.release
        self._message(f"Descargando la versión {rel.version}… Puedes seguir usando {APP_NAME}.")
        self.go.hide()
        self.no.setText("Cancelar")
        self.bar.setValue(0)
        self.bar.show()
        self._run(lambda job: updater.download(rel, job.progress.emit, lambda: job.cancel), self.ready.emit, self._message)

    def _dismiss(self) -> None:
        if self.job is not None:
            self.job.cancel = True
        self.hide()

    def close_jobs(self) -> None:
        if self.job is not None and self.job.isRunning():
            self.job.cancel = True
            self.job.blockSignals(True)
            self.job.wait(2000)
