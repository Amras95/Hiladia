"""Capa 3 en Windows: recibe las pulsaciones, pregunta al motor y envía las del juego.

- Va en un PROCESO APARTE. Así leer la pantalla no retrasa las teclas y, si algo falla, el teclado vuelve a ser normal:
  Windows quita los ganchos de un proceso que termina.
- Los envíos llevan la marca de Windows de «enviado por un programa». No se quita ni se disimula.
- Nunca se apunta en el registro qué tecla se ha pulsado.
- El gancho de ratón no puede impedir que un juego que lee el ratón directamente (Raw Input) vea un clic.
"""
from __future__ import annotations

import ctypes
import logging
import multiprocessing
import os
import time

from . import IS_WINDOWS
from ..onehand.engine import STOPPED, WAITING, Engine, KeyOut, MoveOut
from ..onehand.keys import WHEEL, from_scan, label, scan_of
from ..onehand.profile import Profile

log = logging.getLogger(__name__)

HEARTBEAT_TIMEOUT = 5.0     # sin señal de Hiladia durante este tiempo: soltar todo y terminar
OWN = 0x48494C41            # reconoce nuestros propios envíos para no procesarlos dos veces

if IS_WINDOWS:
    from ctypes import wintypes as W

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    winmm = ctypes.WinDLL("winmm")
    ULONG_PTR, LRESULT = ctypes.c_size_t, ctypes.c_ssize_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("vkCode", W.DWORD), ("scanCode", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("pt", W.POINT), ("mouseData", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                    ("th32DefaultHeapID", ULONG_PTR), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                    ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", W.LONG), ("dwFlags", W.DWORD),
                    ("szExeFile", W.WCHAR * 260)]

    HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, W.WPARAM, W.LPARAM)

    def _sig(fn, restype, *argtypes):
        fn.restype, fn.argtypes = restype, list(argtypes)

    _sig(user32.SendInput, W.UINT, W.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    _sig(user32.SetWindowsHookExW, W.HHOOK, ctypes.c_int, HOOKPROC, W.HINSTANCE, W.DWORD)
    _sig(user32.CallNextHookEx, LRESULT, W.HHOOK, ctypes.c_int, W.WPARAM, W.LPARAM)
    _sig(user32.UnhookWindowsHookEx, W.BOOL, W.HHOOK)
    _sig(user32.GetForegroundWindow, W.HWND)
    _sig(user32.GetWindowThreadProcessId, W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
    _sig(user32.PeekMessageW, W.BOOL, ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT)
    _sig(user32.MsgWaitForMultipleObjects, W.DWORD, W.DWORD, ctypes.c_void_p, W.BOOL, W.DWORD, W.DWORD)
    _sig(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
    _sig(user32.MapVirtualKeyW, W.UINT, W.UINT, W.UINT)
    _sig(user32.GetKeyNameTextW, ctypes.c_int, W.LONG, W.LPWSTR, ctypes.c_int)
    _sig(kernel32.GetModuleHandleW, W.HMODULE, W.LPCWSTR)
    _sig(kernel32.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
    _sig(kernel32.CloseHandle, W.BOOL, W.HANDLE)
    _sig(kernel32.GetCurrentProcess, W.HANDLE)
    _sig(kernel32.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD))
    _sig(kernel32.CreateToolhelp32Snapshot, W.HANDLE, W.DWORD, W.DWORD)
    _sig(kernel32.Process32FirstW, W.BOOL, W.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    _sig(kernel32.Process32NextW, W.BOOL, W.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    _sig(advapi32.OpenProcessToken, W.BOOL, W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE))
    _sig(advapi32.GetTokenInformation, W.BOOL, W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD,
         ctypes.POINTER(W.DWORD))
    _sig(advapi32.GetSidSubAuthorityCount, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_void_p)
    _sig(advapi32.GetSidSubAuthority, ctypes.POINTER(W.DWORD), ctypes.c_void_p, W.DWORD)

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
_QUERY_LIMITED = 0x1000
_BUTTONS = {"mouse:left": (0x2, 0x4, 0), "mouse:right": (0x8, 0x10, 0), "mouse:middle": (0x20, 0x40, 0),
            "mouse:x1": (0x80, 0x100, 1), "mouse:x2": (0x80, 0x100, 2)}
_VK_BUTTONS = {"mouse:left": 1, "mouse:right": 2, "mouse:middle": 4, "mouse:x1": 5, "mouse:x2": 6}


# ---------------------------------------------------------------- consultas
def key_label(k: str) -> str:
    """Nombre de la tecla en el teclado del usuario («Ñ» y no «Ç»)."""
    if IS_WINDOWS and not k.startswith("mouse:"):
        s = scan_of(k)
        buf = ctypes.create_unicode_buffer(64)
        if user32.GetKeyNameTextW((s & 0xFF) << 16 | (1 << 24 if s & 0x100 else 0), buf, 64) > 0:
            name = buf.value
            return name if len(name) == 1 else name.capitalize()
    return label(k)


def running_processes() -> list[str] | None:
    """Nombres de los programas en marcha, o None si Windows no los da."""
    if not IS_WINDOWS:
        return None
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == ctypes.c_void_p(-1).value:
        return None
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        names = []
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            names.append(entry.szExeFile)
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
        return names or None
    finally:
        kernel32.CloseHandle(snap)


def process_path(pid: int) -> str:
    if not IS_WINDOWS or not pid:
        return ""
    h = kernel32.OpenProcess(_QUERY_LIMITED, False, pid)
    if not h:
        return ""
    try:
        size = W.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(h)


def _integrity(process_handle) -> int | None:
    token = W.HANDLE()
    if not advapi32.OpenProcessToken(process_handle, 0x8, ctypes.byref(token)):
        return None
    try:
        size = W.DWORD()
        advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(max(1, size.value))
        if not advapi32.GetTokenInformation(token, 25, buf, size, ctypes.byref(size)):
            return None
        sid = ctypes.c_void_p.from_buffer(buf).value
        last = advapi32.GetSidSubAuthorityCount(sid)[0] - 1
        return int(advapi32.GetSidSubAuthority(sid, last)[0])
    finally:
        kernel32.CloseHandle(token)


def foreground_pid() -> int:
    if not IS_WINDOWS:
        return 0
    pid = W.DWORD()
    hwnd = user32.GetForegroundWindow()
    if hwnd:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def can_send_to(pid: int) -> bool | None:
    """¿Deja Windows enviar teclas a ese programa? No, si tiene más permisos. None = no se ha podido saber."""
    if not IS_WINDOWS:
        return None
    h = kernel32.OpenProcess(_QUERY_LIMITED, False, pid)
    if not h:
        return None
    try:
        theirs, ours = _integrity(h), _integrity(kernel32.GetCurrentProcess())
        return None if theirs is None or ours is None else theirs <= ours
    finally:
        kernel32.CloseHandle(h)


# -------------------------------------------------------------------- envío
def send(outs) -> None:
    if not IS_WINDOWS or not outs:
        return
    events = (INPUT * len(outs))()
    for ev, o in zip(events, outs):
        if isinstance(o, MoveOut):
            ev.type, ev.u.mi = 0, MOUSEINPUT(o.dx, o.dy, 0, 0x1, 0, OWN)
        elif o.key in WHEEL:
            delta = 120 if o.key == "mouse:wheel_up" else -120
            ev.type, ev.u.mi = 0, MOUSEINPUT(0, 0, (delta if o.down else 0) & 0xFFFFFFFF, 0x800, 0, OWN)
        elif o.key in _BUTTONS:
            press, release, data = _BUTTONS[o.key]
            ev.type, ev.u.mi = 0, MOUSEINPUT(0, 0, data, press if o.down else release, 0, OWN)
        else:
            s = scan_of(o.key)
            flags = 0x8 | (0x1 if s & 0x100 else 0) | (0 if o.down else 0x2)
            ev.type, ev.u.ki = 1, KEYBDINPUT(0, s & 0xFF, flags, 0, OWN)
    user32.SendInput(len(outs), events, ctypes.sizeof(INPUT))


def _vk(k: str) -> int:
    if k in _VK_BUTTONS:
        return _VK_BUTTONS[k]
    if k in WHEEL:
        return 0
    s = scan_of(k)
    return user32.MapVirtualKeyW((s & 0xFF) | (0xE000 if s & 0x100 else 0), 3)


def _physically_down(k: str) -> bool:
    vk = _vk(k)
    return bool(vk and user32.GetAsyncKeyState(vk) & 0x8000)


# ------------------------------------------------------------ proceso aparte
class _Worker:  # pragma: no cover - requiere Windows
    """Todo en un hilo: Windows llama a los ganchos mientras este hilo atiende mensajes, así que no hay carreras."""

    def __init__(self, conn, profile: Profile, game_pid: int):
        self.conn, self.profile, self.pid = conn, profile, game_pid
        self.engine = Engine(profile, focused=False)
        self.hooks: list = []
        self.procs = (HOOKPROC(self._keyboard), HOOKPROC(self._mouse))
        self.reason = "closed"
        self.count = [0, 0]               # pulsaciones recibidas y enviadas: solo cuántas, nunca cuáles
        self._sent = None
        self._stale: set[str] = set()     # teclas pulsadas desde antes: no indican que se haya perdido el gancho
        self._lost_since: dict[str, float] = {}
        self._emergency_since: float | None = None

    def hook(self) -> bool:
        self.unhook()
        module = kernel32.GetModuleHandleW(None)
        ids = [(WH_KEYBOARD_LL, self.procs[0])]
        if any(k.startswith("mouse:") for k in self.profile.bindings) or self.profile.mode == "mouse":
            ids.append((WH_MOUSE_LL, self.procs[1]))
        self.hooks = [user32.SetWindowsHookExW(i, p, module, 0) for i, p in ids]
        self._stale = {k for k in self._watched() if _physically_down(k)}
        return all(self.hooks)

    def unhook(self) -> None:
        for h in self.hooks:
            if h:
                user32.UnhookWindowsHookEx(h)
        self.hooks = []

    def _event(self, k: str, down: bool) -> bool:
        self._stale.discard(k)
        new = down and k not in self.engine.down and self.engine.state != WAITING
        block, outs = self.engine.on_key(k, down, time.perf_counter())
        self.count[0] += new
        self._send(outs)
        return block

    def _send(self, outs) -> None:
        send(outs)
        self.count[1] += sum(isinstance(o, KeyOut) and o.down for o in outs)

    def _sent_by_program(self, injected: int, extra: int) -> bool:
        """Lo que envían los programas (este u otros, como un teclado en pantalla) pasa sin cambios."""
        return bool(injected) or extra == OWN

    def _keyboard(self, code, wparam, lparam):
        try:
            if code == 0:
                e = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT))[0]
                if not self._sent_by_program(e.flags & 0x10, e.dwExtraInfo) and e.scanCode & 0xFF:
                    k = from_scan((e.scanCode & 0xFF) | (0x100 if e.flags & 0x1 else 0))
                    if self._event(k, not e.flags & 0x80):
                        return 1
        except Exception:
            log.exception("Error al procesar una tecla")
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _mouse(self, code, wparam, lparam):
        try:
            if code == 0 and wparam != 0x200:                   # 0x200: mover el ratón
                e = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT))[0]
                if not self._sent_by_program(e.flags & 0x1, e.dwExtraInfo):
                    high = e.mouseData >> 16
                    k, down = {0x201: ("mouse:left", True), 0x202: ("mouse:left", False),
                               0x204: ("mouse:right", True), 0x205: ("mouse:right", False),
                               0x207: ("mouse:middle", True), 0x208: ("mouse:middle", False),
                               0x20B: (f"mouse:x{high}", True), 0x20C: (f"mouse:x{high}", False),
                               0x20A: ("mouse:wheel_down" if high & 0x8000 else "mouse:wheel_up", True),
                               }.get(wparam, ("", False))
                    if k and self._event(k, down):
                        return 1
        except Exception:
            log.exception("Error al procesar el ratón")
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _watched(self) -> list[str]:
        return [self.profile.emergency_key, *self.profile.bindings]

    def _check_hook(self, now: float) -> bool:
        """Windows puede quitar el gancho sin avisar. Se nota porque hay teclas pulsadas que no ha visto."""
        if self.engine.state == WAITING:
            self._lost_since.clear()
            self._stale = {k for k in self._watched() if _physically_down(k)}
            return True
        held = set(self.engine.held)
        for k in self._watched():
            if k in WHEEL:
                continue
            seen = k in self.engine.down or k in held
            if _physically_down(k) and not seen and k not in self._stale:
                if now - self._lost_since.setdefault(k, now) > 0.3:
                    return False
            else:
                self._lost_since.pop(k, None)
                if not _physically_down(k):
                    self._stale.discard(k)
        return True

    def _check_emergency(self, now: float) -> None:
        """La parada de emergencia no depende solo del gancho."""
        k = self.profile.emergency_key
        if k in self.engine.held or not _physically_down(k):
            self._emergency_since = None
        elif self._emergency_since is None:
            self._emergency_since = now
        elif now - self._emergency_since >= self.profile.emergency_ms / 1000 + 0.1:
            send(self.engine.stop())

    def _focused(self) -> bool:
        return foreground_pid() == self.pid

    def _report(self) -> None:
        s = self.engine.snapshot()
        now = (s, tuple(self.engine.held), tuple(self.count))
        if now != self._sent:
            self._sent = now
            self.conn.send(("state", s, list(self.engine.held), tuple(self.count)))

    def run(self) -> None:
        winmm.timeBeginPeriod(1)
        msg = W.MSG()
        beat = checked = time.perf_counter()
        try:
            if not self.hook():
                self.reason = "no_hook"
                return
            while True:
                user32.MsgWaitForMultipleObjects(0, None, False, 4 if self.engine.busy else 30, 0x4FF)
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    pass
                now = time.perf_counter()
                send(self.engine.set_focus(self._focused()))
                self._send(self.engine.tick(now))
                self._check_emergency(now)
                while self.conn.poll():
                    order = self.conn.recv()
                    if order == "stop":
                        self.reason = "closed"
                        return
                    if isinstance(order, tuple) and order[0] == "perform":
                        self._send(self.engine.perform(order[1], now))
                    elif isinstance(order, tuple) and order[0] == "hold_turn":
                        self._send(self.engine.hold_turn(order[1], now))
                    elif order == "end_hold":
                        self._send(self.engine.end_hold(now))
                    elif order == "release":
                        self._send(self.engine.release())
                    elif isinstance(order, tuple) and order[0] in ("turn_speed", "turn_px"):
                        setattr(self.profile, *order)
                    elif isinstance(order, tuple) and order[0] == "menu":
                        self._send(self.engine.set_menu(order[1]))
                    elif isinstance(order, tuple) and order[0] == "halt":
                        self._send(self.engine.halt())
                    beat = now
                if now - beat > HEARTBEAT_TIMEOUT:
                    self.reason = "no_heartbeat"
                    return
                if now - checked > 0.1:
                    checked = now
                    if not self._check_hook(now):
                        self.reason = "hook_lost"
                        return
                self._report()
                if self.engine.state == STOPPED:
                    self.reason = "emergency"
                    return
        except (EOFError, OSError):              # Hiladia se ha cerrado
            self.reason = "closed"
        finally:
            send(self.engine.stop())
            self.unhook()
            winmm.timeEndPeriod(1)
            try:
                self.conn.send(("end", self.reason))
            except (OSError, EOFError):
                pass


def _main(conn, profile: Profile, game_pid: int) -> None:  # pragma: no cover - proceso aparte
    _Worker(conn, profile, game_pid).run()


class RemapProcess:
    """El proceso aparte visto desde Hiladia. Hay que llamar a `poll` a menudo: también es la señal de vida."""

    def __init__(self, profile: Profile, game_pid: int):
        ctx = multiprocessing.get_context("spawn")
        self.conn, child = ctx.Pipe()
        self._held: list[str] = []
        self.ended = ""
        self.proc = ctx.Process(target=_main, args=(child, profile, game_pid), name="hiladia-onehand", daemon=True)
        self.proc.start()
        child.close()

    def poll(self) -> list[tuple]:
        """Novedades: ("state", Snapshot, teclas, (recibidas, enviadas)) y, una sola vez, ("end", motivo)."""
        if self.ended:
            return []
        news: list[tuple] = []
        try:
            while self.conn.poll():
                m = self.conn.recv()
                if m[0] == "state":
                    self._held = m[2]
                news.append(m)
            self.conn.send("alive")
        except (EOFError, OSError):
            pass
        end = next((m for m in news if m[0] == "end"), None)
        if end is None and not self.proc.is_alive():
            send([KeyOut(k, False) for k in self._held])     # se cayó sin poder soltar lo que tenía pulsado
            end = ("end", "crashed")
            news.append(end)
        if end:
            self.ended = end[1]
        return news

    def perform(self, action: str) -> None:
        """Pide una acción suelta (probar un giro, la mirada). Solo se hace con el juego delante."""
        self._order(("perform", action))

    def hold_turn(self, action: str) -> None:
        self._order(("hold_turn", action))

    def end_hold(self) -> None:
        self._order("end_hold")

    def release(self) -> None:
        self._order("release")

    def _order(self, order) -> None:
        try:
            self.conn.send(order)
        except (OSError, EOFError):
            pass

    def tune(self, name: str, value: int) -> None:
        """Cambia la velocidad (turn_speed) o el paso (turn_px) de giro, o el modo menú (menu), con la capa activa."""
        try:
            self.conn.send((name, value))
        except (OSError, EOFError):
            pass

    def stop(self) -> None:
        if not self.ended:
            try:
                self.conn.send("stop")
            except (OSError, EOFError):
                pass
            self.proc.join(1.0)
            if self.proc.is_alive():
                self.proc.terminate()
                self.proc.join(1.0)
                send([KeyOut(k, False) for k in self._held])
            self.ended = "closed"
        self.conn.close()


def supported() -> bool:
    return IS_WINDOWS and os.environ.get("QT_QPA_PLATFORM") != "offscreen"
