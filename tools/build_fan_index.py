"""Genera index.json para un repositorio de fan-traducciones de Ariadna Guide.

Uso (desde la raíz del repositorio de fan-traducciones):
    python build_fan_index.py --base-url https://raw.githubusercontent.com/<usuario>/<repo>/main/packs

Lee packs/*.json, valida cada paquete y escribe index.json. Si algún paquete no es válido, termina
con error (útil en GitHub Actions para revisar las contribuciones).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # para ejecutarlo desde el proyecto

from a11y.fan.pack import FanPack, PackError  # noqa: E402
from a11y.fan.registry import INDEX_FORMAT  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--packs", default="packs")
    ap.add_argument("--base-url", required=True, help="URL pública de la carpeta packs/")
    ap.add_argument("--out", default="index.json")
    args = ap.parse_args()
    entries, errors, ids = [], [], set()
    for f in sorted(Path(args.packs).glob("*.json")):
        try:
            pack = FanPack.from_json(f.read_text(encoding="utf-8"))
        except PackError as exc:
            errors.append(f"{f.name}: {exc}")
            continue
        if f.stem != pack.id:
            errors.append(f"{f.name}: el archivo debe llamarse {pack.id}.json")
            continue
        if pack.id in ids:
            errors.append(f"{f.name}: id repetido")
            continue
        ids.add(pack.id)
        entries.append({**pack.summary(), "url": f"{args.base_url.rstrip('/')}/{f.name}"})
    Path(args.out).write_text(json.dumps({"format": INDEX_FORMAT, "packs": entries}, ensure_ascii=False,
                                         indent=2), encoding="utf-8")
    print(f"{len(entries)} paquetes en {args.out}")
    for e in errors:
        print("ERROR:", e, file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
