"""¿Ha pulsado el jugador algún botón? (teclado, botones del ratón o del mando)

Sirve para distinguir el texto que pasa solo (cinemáticas, diálogos automáticos) del que avanza el jugador.
Mover el ratón o los joysticks NO cuenta: solo pulsar teclas o botones.

- Nunca se guarda QUÉ tecla se pulsó, solo CUÁNDO (y cuántas veces) se pulsó algo.
- No se usan "hooks" del teclado (podrían retrasar las pulsaciones al juego): se consulta el estado de las
  teclas unas 60 veces por segundo, y solo cuando Windows dice que ha habido actividad (GetLastInputInfo).
- Mandos: XInput (mandos de Xbox y la mayoría de mandos con Steam Input).
"""
from __future__ import annotations

import logging
import threading
import time

from . import IS_WINDOWS

log = logging.getLogger(__name__)

TRIGGER = 60          # gatillos analógicos: a partir de aquí cuentan como "pulsar"


class InputWatcher:
    """Hora (time.monotonic) de la última pulsación de una tecla o un botón."""

    def __init__(self, poll_hz: int = 60):
        self.last_press = 0.0
        self.presses = 0
        self.available = False
        self._period = 1.0 / max(10, poll_hz)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ API
    def pressed_since(self, t: float) -> bool:
        """¿Se pulsó algo después del instante `t`?"""
        return self.last_press > t

    def note_press(self, when: float | None = None) -> None:
        self.last_press = time.monotonic() if when is None else when
        self.presses += 1

    def start(self) -> "InputWatcher":
        if not IS_WINDOWS or self._thread is not None:
            return self
        self._thread = threading.Thread(target=self._run, name="input-watch", daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------- Windows
    def _run(self) -> None:  # pragma: no cover - requiere Windows
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        class XINPUT_GAMEPAD(ctypes.Structure):
            _fields_ = [("wButtons", wintypes.WORD), ("bLeftTrigger", ctypes.c_ubyte),
                        ("bRightTrigger", ctypes.c_ubyte), ("sThumbLX", ctypes.c_short),
                        ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short), ("sThumbRY", ctypes.c_short)]

        class XINPUT_STATE(ctypes.Structure):
            _fields_ = [("dwPacketNumber", wintypes.DWORD), ("Gamepad", XINPUT_GAMEPAD)]

        xinput = None
        for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                xinput = getattr(ctypes.windll, name)
                break
            except OSError:
                continue
        get_key = user32.GetAsyncKeyState
        get_key.restype = ctypes.c_short
        lii = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        last_tick = None
        down = set()
        pads: dict[int, tuple[int, bool]] = {}
        pad_check = 0.0
        connected = [True, True, True, True]
        self.available = True
        while not self._stop.is_set():
            now = time.monotonic()
            # teclado y ratón: solo se miran las teclas si Windows dice que ha habido actividad
            if user32.GetLastInputInfo(ctypes.byref(lii)):
                busy = lii.dwTime != last_tick or bool(down)
                last_tick = lii.dwTime
                if busy:
                    pressed = set()
                    for vk in range(1, 255):
                        if vk in (0x10, 0x11, 0x12):   # Shift/Ctrl/Alt genéricos: ya van con sus versiones L/R
                            continue
                        st = get_key(vk)
                        if st & 0x8000 or st & 0x0001:
                            pressed.add(vk)
                    if pressed - down:
                        self.note_press(now)
                    down = {vk for vk in pressed if get_key(vk) & 0x8000}
            # mandos (XInput): botones nuevos o gatillos apretados; los joysticks no cuentan
            if xinput is not None:
                for i in range(4):
                    if not connected[i] and now < pad_check:
                        continue
                    state = XINPUT_STATE()
                    if xinput.XInputGetState(i, ctypes.byref(state)) != 0:
                        connected[i] = False
                        continue
                    connected[i] = True
                    g = state.Gamepad
                    buttons = int(g.wButtons)
                    trig = g.bLeftTrigger > TRIGGER or g.bRightTrigger > TRIGGER
                    prev_b, prev_t = pads.get(i, (buttons, trig))
                    if (buttons & ~prev_b) or (trig and not prev_t):
                        self.note_press(now)
                    pads[i] = (buttons, trig)
                if now >= pad_check:
                    pad_check = now + 2.0   # los mandos desconectados se vuelven a buscar cada 2 s
            kernel32.Sleep(int(self._period * 1000))
