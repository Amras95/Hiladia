"""Instala las dependencias si requirements.txt ha cambiado desde la última vez (lo usan run.bat y build_exe.bat)."""
import os
import subprocess
import sys

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
req = os.path.join(root, "requirements.txt")
stamp = os.path.join(sys.prefix, "requirements.stamp")     # dentro del entorno que se esté usando

if not os.path.exists(stamp) or os.path.getmtime(stamp) < os.path.getmtime(req):
    print("Instalando dependencias nuevas (solo esta vez)...")
    code = subprocess.call([sys.executable, "-m", "pip", "install", "-r", req])
    if code == 0:
        with open(stamp, "w", encoding="utf-8") as f:
            f.write("ok")
    sys.exit(code)
