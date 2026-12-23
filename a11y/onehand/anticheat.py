"""Reconoce antitrampas conocidos por el nombre de sus archivos y procesos. Solo mira nombres, no abre nada.

No encontrar ninguno NO significa que reasignar sea seguro: hay juegos que vigilan desde el servidor.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

# trozo del nombre (en minúsculas) -> antitrampas
_MARKS = {"easyanticheat": "Easy Anti-Cheat", "start_protected_game": "Easy Anti-Cheat", "battleye": "BattlEye",
          "beservice": "BattlEye", "eaanticheat": "EA Javelin", "faceitservice": "FACEIT", "faceit ac": "FACEIT",
          "gameguard": "nProtect GameGuard", "xigncode": "XIGNCODE3", "anticheatexpert": "Anti-Cheat Expert",
          "randgrid": "Ricochet", "pnkbstr": "PunkBuster", "equ8": "EQU8"}
# nombres exactos: demasiado cortos para buscarlos como trozo
_EXACT = {"vgc.exe": "Vanguard", "vgk.sys": "Vanguard", "beclient_x64.dll": "BattlEye", "beclient.dll": "BattlEye"}
# Juegos en línea sin rastro visible, o con normas estrictas: se recomienda la guía
ONLINE = {"wow.exe": "World of Warcraft", "wowclassic.exe": "World of Warcraft", "ffxiv_dx11.exe": "Final Fantasy XIV",
          "gw2-64.exe": "Guild Wars 2", "eso64.exe": "The Elder Scrolls Online", "valorant-win64-shipping.exe": "VALORANT",
          "league of legends.exe": "League of Legends", "cs2.exe": "Counter-Strike 2", "dota2.exe": "Dota 2",
          "overwatch.exe": "Overwatch"}
MAX_ENTRIES = 40_000


def match_names(names: Iterable[str]) -> list[str]:
    found = set()
    for name in names:
        n = name.lower()
        if n in _EXACT:
            found.add(_EXACT[n])
        found.update(v for mark, v in _MARKS.items() if mark in n)
    return sorted(found)


def game_root(exe: str) -> Path:
    """Carpeta del juego entero: el ejecutable puede estar varias carpetas más adentro (Unreal, Steam)."""
    folder = Path(exe).parent
    parts = [p.lower() for p in folder.parts]
    if "steamapps" in parts:
        i = parts.index("steamapps")
        if len(parts) > i + 2 and parts[i + 1] == "common":
            return Path(*folder.parts[:i + 3])
    if "binaries" in parts:
        i = len(parts) - 1 - parts[::-1].index("binaries")
        if i >= 3:
            return Path(*folder.parts[:i - 1])
    return folder


def scan_folder(root: Path, depth: int = 3) -> list[str] | None:
    """Antitrampas en la carpeta del juego, o None si no se ha podido mirar."""
    root = Path(root)
    errors: list[OSError] = []
    names: list[str] = []
    base = len(root.parts)
    for folder, dirs, files in os.walk(root, onerror=errors.append):
        names += [*dirs, *files]
        if len(Path(folder).parts) - base >= depth or len(names) > MAX_ENTRIES:
            dirs.clear()
    if not names and errors:
        return None
    return match_names(names)


def online_game(process: str) -> str:
    return ONLINE.get(process.lower(), "")
