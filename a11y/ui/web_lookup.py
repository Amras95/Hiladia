"""Hilo que busca el juego en internet sin bloquear la interfaz."""
from __future__ import annotations

import logging

from PySide6.QtCore import QThread, Signal

from ..glossary.web import GameInfo, lookup_game

log = logging.getLogger(__name__)


class WebLookupThread(QThread):
    progress = Signal(str)
    found = Signal(object)   # GameInfo
    failed = Signal(str)

    def __init__(self, title: str, src: str, tgt: str, parent=None):
        super().__init__(parent)
        self.title, self.src, self.tgt = title, src, tgt

    def run(self) -> None:
        try:
            info: GameInfo = lookup_game(self.title, self.src, self.tgt, self.progress.emit)
            self.found.emit(info)
        except Exception as exc:
            log.warning("Búsqueda web fallida para %s: %s", self.title, exc)
            self.failed.emit(f"No se pudo buscar «{self.title}» en internet ({exc.__class__.__name__})")
