"""Lanzador para el ejecutable (PyInstaller necesita un script, no un paquete)."""
import sys

from a11y.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
