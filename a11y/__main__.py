"""Punto de entrada:  python -m a11y"""
from __future__ import annotations

import logging
import logging.handlers
import multiprocessing
import sys

from . import APP_ID, APP_NAME, updater
from .config import AppConfig, app_data_dir


def _setup_logging() -> None:
    log_file = app_data_dir() / "app.log"
    handlers: list[logging.Handler] = [
        logging.handlers.RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=2, encoding="utf-8")]
    if sys.stderr:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main() -> int:
    multiprocessing.freeze_support()   # el .exe se vuelve a abrir como proceso aparte (capa 3)
    _setup_logging()
    if sys.platform == "win32":
        import ctypes

        try:  # icono propio en la barra de tareas
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{APP_ID}.app")
        except Exception:
            pass

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)  # sigue viva en la bandeja

    from .ui.main_window import MainWindow, default_target_lang

    first_run = not AppConfig.path().exists()
    cfg = AppConfig.load()
    if first_run:
        cfg.translation.target_lang = default_target_lang()
        cfg.save()

    win = MainWindow(cfg)
    win.show()
    updater.clean()
    if cfg.ui.check_updates:
        win.updates.check()
    app.aboutToQuit.connect(lambda: cfg.save())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
