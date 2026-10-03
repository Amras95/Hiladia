"""Voces de Windows para leer las traducciones en voz alta.

1. Windows.Media.SpeechSynthesis (las voces "OneCore" de Windows 10/11: en español de España, Helena y Laura
   —femeninas— y Pablo —masculina—; en México, Sabina y Raúl…). Necesita el paquete
   `winrt-Windows.Media.SpeechSynthesis` (lo instala install.bat / run.bat).
2. Si no está, System.Speech a través de PowerShell (viene con Windows; menos voces y algo más lento).

El audio se genera como WAV y se reproduce con winsound (viene con Python), así que se puede cortar al momento
cuando el jugador pasa a la frase siguiente.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from ..platform import IS_WINDOWS

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    gender: str      # "f" | "m" | ""
    lang: str        # "es-ES", "en-US"…

    @property
    def label(self) -> str:
        g = {"f": "femenina", "m": "masculina"}.get(self.gender, "")
        return f"{self.name} ({self.lang}{', ' + g if g else ''})"


class TtsEngine:
    name = "none"

    @classmethod
    def available(cls) -> bool:
        return False

    def voices(self) -> list[Voice]:
        return []

    def synthesize(self, text: str, voice: Voice | None, rate: float) -> bytes:
        raise NotImplementedError


class WinRtEngine(TtsEngine):
    name = "winrt"

    @classmethod
    def available(cls) -> bool:
        return IS_WINDOWS and importlib.util.find_spec("winrt.windows.media.speechsynthesis") is not None

    def voices(self) -> list[Voice]:
        from winrt.windows.media.speechsynthesis import SpeechSynthesizer, VoiceGender

        out = []
        for v in SpeechSynthesizer.all_voices:
            gender = "f" if v.gender == VoiceGender.FEMALE else ("m" if v.gender == VoiceGender.MALE else "")
            name = v.display_name.replace("Microsoft ", "")
            out.append(Voice(v.id, name, gender, v.language))
        return out

    def synthesize(self, text: str, voice: Voice | None, rate: float) -> bytes:
        import asyncio

        return asyncio.run(self._synth(text, voice, rate))

    @staticmethod
    async def _synth(text: str, voice: Voice | None, rate: float) -> bytes:
        from winrt.windows.media.speechsynthesis import SpeechSynthesizer
        from winrt.windows.storage.streams import DataReader

        synth = SpeechSynthesizer()
        if voice is not None:
            for v in SpeechSynthesizer.all_voices:
                if v.id == voice.id:
                    synth.voice = v
                    break
        try:
            synth.options.speaking_rate = max(0.5, min(3.0, float(rate)))
        except Exception:  # Windows antiguo: sin opciones de velocidad
            pass
        stream = await synth.synthesize_text_to_stream_async(text)
        size = int(stream.size)
        reader = DataReader(stream.get_input_stream_at(0))
        await reader.load_async(size)
        buf = bytearray(size)
        try:
            reader.read_bytes(buf)          # pywinrt 3: rellena el búfer
        except TypeError:
            buf = bytearray(reader.read_bytes(size))  # versiones antiguas: devuelve la lista
        return bytes(buf)


_PS_VOICES = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
foreach ($v in $s.GetInstalledVoices()) { if ($v.Enabled) { $i = $v.VoiceInfo
  Write-Output ($i.Name + '|' + $i.Gender + '|' + $i.Culture.Name) } }
"""

_PS_SPEAK = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($env:ARIADNA_VOICE) { $s.SelectVoice($env:ARIADNA_VOICE) }
$s.Rate = [int]$env:ARIADNA_RATE
$s.SetOutputToWaveFile($env:ARIADNA_OUT)
$s.Speak([IO.File]::ReadAllText($env:ARIADNA_TEXT, [Text.Encoding]::UTF8))
$s.Dispose()
"""


class PowerShellEngine(TtsEngine):
    """System.Speech (SAPI) con PowerShell: no necesita instalar nada."""

    name = "sapi"

    @classmethod
    def available(cls) -> bool:
        return IS_WINDOWS

    @staticmethod
    def _run(script: str, env: dict | None = None, timeout: float = 30.0) -> str:
        flags = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW: sin ventana negra
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=timeout, creationflags=flags,
                           env={**os.environ, **(env or {})}, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip()[:300] or "PowerShell falló")
        return r.stdout

    def voices(self) -> list[Voice]:
        out = []
        for line in self._run(_PS_VOICES, timeout=15).splitlines():
            parts = line.strip().split("|")
            if len(parts) == 3:
                name, gender, lang = parts
                g = {"Female": "f", "Male": "m"}.get(gender, "")
                out.append(Voice(name, name.replace("Microsoft ", ""), g, lang))
        return out

    def synthesize(self, text: str, voice: Voice | None, rate: float) -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "t.txt", Path(tmp) / "o.wav"
            src.write_text(text, encoding="utf-8")
            env = {"ARIADNA_VOICE": voice.id if voice else "", "ARIADNA_TEXT": str(src), "ARIADNA_OUT": str(dst),
                   "ARIADNA_RATE": str(int(max(-10, min(10, round((rate - 1.0) * 8)))))}
            self._run(_PS_SPEAK, env)
            return dst.read_bytes()


def create_engine() -> TtsEngine | None:
    for cls in (WinRtEngine, PowerShellEngine):
        if cls.available():
            return cls()
    return None


def voices_for(voices: list[Voice], lang: str) -> list[Voice]:
    """Voces del idioma (primero las del país exacto: es-ES antes que es-MX)."""
    base = lang.split("-")[0].lower()
    same = [v for v in voices if v.lang.lower().split("-")[0] == base]
    exact = [v for v in same if v.lang.lower() == lang.lower()]
    return exact + [v for v in same if v not in exact]


def pick_defaults(voices: list[Voice], lang: str) -> dict[str, Voice | None]:
    """Voz femenina, masculina y neutra (narración) por defecto para el idioma."""
    mine = voices_for(voices, lang)
    female = next((v for v in mine if v.gender == "f"), None)
    male = next((v for v in mine if v.gender == "m"), None)
    # Neutra: otra voz distinta de las dos anteriores si la hay (p. ej. Laura); si no, la femenina
    neutral = next((v for v in mine if v not in (female, male)), None) or female or male
    return {"f": female, "m": male, "n": neutral}


class Player:
    """Reproduce WAV y se puede cortar en cualquier momento."""

    def __init__(self):
        self._lock = threading.Lock()
        self._files: list[Path] = []
        self._dir = Path(tempfile.gettempdir()) / "AriadnaGuide-voz"
        self._dir.mkdir(exist_ok=True)
        self._n = 0

    def play(self, wav: bytes) -> None:
        if not IS_WINDOWS:
            return
        import winsound

        with self._lock:
            self._n += 1
            path = self._dir / f"frase{self._n % 4}.wav"
            winsound.PlaySound(None, 0)  # corta lo anterior antes de sobrescribir su archivo
            path.write_bytes(wav)
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)

    def stop(self) -> None:
        if not IS_WINDOWS:
            return
        import winsound

        with self._lock:
            winsound.PlaySound(None, 0)
