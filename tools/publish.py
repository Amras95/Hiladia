"""Publica en GitHub la versión ya generada (lo llama publicar.bat). Pide confirmación antes de subir nada."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from a11y import DONATE_URL, VERSION  # noqa: E402
from a11y.updater import REPO  # noqa: E402


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def find_gh() -> str:
    path = shutil.which("gh") or str(Path(os.environ.get("ProgramFiles", "")) / "GitHub CLI" / "gh.exe")
    if not Path(path).exists():
        print("Instalando GitHub CLI (solo esta vez)...")
        subprocess.run(["winget", "install", "-e", "--id", "GitHub.cli"], check=True)
    if not Path(path).exists():
        sys.exit("No se encuentra GitHub CLI. Cierra esta ventana y vuelve a abrir publicar.bat.")
    return path


def main(only_check: bool) -> None:
    if git("status", "--porcelain"):
        sys.exit("Hay cambios sin guardar en un commit. Guárdalos antes de publicar.")
    title = git("log", "-1", "--format=%s")
    if not title.startswith(f"{VERSION}:"):
        sys.exit(f"El último commit no es el de la versión {VERSION}: {title}")
    if only_check:
        return
    setup = ROOT / "dist" / f"Hiladia-Setup-{VERSION}.exe"
    if not setup.exists():
        sys.exit(f"Falta {setup}")
    gh = find_gh()
    if subprocess.run([gh, "auth", "status"], capture_output=True).returncode:
        subprocess.run([gh, "auth", "login", "--web", "--hostname", "github.com", "--git-protocol", "https"], check=True)
    seen = subprocess.run([gh, "repo", "view", REPO, "--json", "visibility", "-q", ".visibility"],
                          capture_output=True, text=True).stdout.strip()
    if seen != "PUBLIC":
        sys.exit(f"El repositorio {REPO} no es público: nadie podría descargar la versión.")
    print(f"\nSe va a publicar la versión {VERSION} en {REPO}, a la vista de cualquiera:\n  {title}")
    if input("Escribe SI para continuar: ").strip().upper() not in ("SI", "SÍ"):
        sys.exit("No se ha publicado nada.")
    subprocess.run(["git", "push", "origin", "HEAD:main"], cwd=ROOT, check=True)       # falla si main tiene algo distinto
    subprocess.run([gh, "release", "create", f"v{VERSION}", str(setup), "--repo", REPO, "--target", git("rev-parse", "HEAD"),
                    "--title", f"Hiladia {VERSION}", "--notes", f"{title.split(':', 1)[1].strip()}\n\nHiladia es gratis. Si te ayuda, puedes apoyarla en {DONATE_URL}"], cwd=ROOT, check=True)
    print("\nPublicada.")


if __name__ == "__main__":
    main("--check" in sys.argv)
