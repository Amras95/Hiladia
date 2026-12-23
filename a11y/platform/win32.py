"""Llamadas a la API de Windows mediante ctypes (sin dependencias extra).

Todo lo de este módulo solo funciona en Windows; en otros sistemas las
funciones públicas devuelven valores neutros para que la app siga arrancando.
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
from dataclasses import dataclass
from typing import Callable

import numpy as np

from . import IS_WINDOWS

log = logging.getLogger(__name__)

if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
    except OSError:  # pragma: no cover
        dwmapi = None

    HWND = wintypes.HWND
    LONG_PTR = ctypes.c_ssize_t

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", POINT)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, wintypes.LPARAM)

    def _sig(fn, restype, *argtypes):
        fn.restype = restype
        fn.argtypes = list(argtypes)
        return fn

    _sig(user32.EnumWindows, wintypes.BOOL, WNDENUMPROC, wintypes.LPARAM)
    _sig(user32.IsWindow, wintypes.BOOL, HWND)
    _sig(user32.IsWindowVisible, wintypes.BOOL, HWND)
    _sig(user32.IsIconic, wintypes.BOOL, HWND)
    _sig(user32.GetWindowTextLengthW, ctypes.c_int, HWND)
    _sig(user32.GetWindowTextW, ctypes.c_int, HWND, wintypes.LPWSTR, ctypes.c_int)
    _sig(user32.GetClassNameW, ctypes.c_int, HWND, wintypes.LPWSTR, ctypes.c_int)
    _sig(user32.GetWindowThreadProcessId, wintypes.DWORD, HWND, ctypes.POINTER(wintypes.DWORD))
    _sig(user32.GetWindow, HWND, HWND, wintypes.UINT)
    _sig(user32.GetClientRect, wintypes.BOOL, HWND, ctypes.POINTER(RECT))
    _sig(user32.GetWindowRect, wintypes.BOOL, HWND, ctypes.POINTER(RECT))
    _sig(user32.ClientToScreen, wintypes.BOOL, HWND, ctypes.POINTER(POINT))
    _sig(user32.SetWindowPos, wintypes.BOOL, HWND, HWND, ctypes.c_int, ctypes.c_int,
         ctypes.c_int, ctypes.c_int, wintypes.UINT)
    _sig(user32.SetWindowDisplayAffinity, wintypes.BOOL, HWND, wintypes.DWORD)
    WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, HWND, wintypes.LONG,
                                      wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
    _sig(user32.SetWinEventHook, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
         WINEVENTPROC, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
    _sig(user32.UnhookWinEvent, wintypes.BOOL, wintypes.HANDLE)
    _sig(user32.GetForegroundWindow, HWND)
    shell32 = ctypes.WinDLL("shell32")
    _sig(shell32.SHQueryUserNotificationState, ctypes.c_long, ctypes.POINTER(ctypes.c_int))
    _sig(user32.WindowFromPoint, HWND, POINT)
    _sig(user32.GetAncestor, HWND, HWND, wintypes.UINT)
    _sig(user32.GetDC, wintypes.HDC, HWND)
    _sig(user32.ReleaseDC, ctypes.c_int, HWND, wintypes.HDC)
    _sig(user32.PrintWindow, wintypes.BOOL, HWND, wintypes.HDC, wintypes.UINT)
    _sig(user32.RegisterHotKey, wintypes.BOOL, HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
    _sig(user32.UnregisterHotKey, wintypes.BOOL, HWND, ctypes.c_int)
    _sig(user32.GetMessageW, wintypes.BOOL, ctypes.POINTER(MSG), HWND, wintypes.UINT, wintypes.UINT)
    _sig(user32.PeekMessageW, wintypes.BOOL, ctypes.POINTER(MSG), HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT)
    _sig(user32.PostThreadMessageW, wintypes.BOOL, wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        _GetWindowLongPtr = _sig(user32.GetWindowLongPtrW, LONG_PTR, HWND, ctypes.c_int)
        _SetWindowLongPtr = _sig(user32.SetWindowLongPtrW, LONG_PTR, HWND, ctypes.c_int, LONG_PTR)
    else:  # pragma: no cover - Windows de 32 bits
        _GetWindowLongPtr = _sig(user32.GetWindowLongW, ctypes.c_long, HWND, ctypes.c_int)
        _SetWindowLongPtr = _sig(user32.SetWindowLongW, ctypes.c_long, HWND, ctypes.c_int, ctypes.c_long)

    _sig(kernel32.OpenProcess, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _sig(kernel32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
    _sig(kernel32.QueryFullProcessImageNameW, wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD,
         wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    _sig(kernel32.GetCurrentThreadId, wintypes.DWORD)
    _sig(kernel32.GetCurrentProcess, wintypes.HANDLE)
    _sig(kernel32.SetPriorityClass, wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD)

    _sig(gdi32.CreateCompatibleDC, wintypes.HDC, wintypes.HDC)
    _sig(gdi32.CreateCompatibleBitmap, wintypes.HBITMAP, wintypes.HDC, ctypes.c_int, ctypes.c_int)
    _sig(gdi32.SelectObject, wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ)
    _sig(gdi32.DeleteObject, wintypes.BOOL, wintypes.HGDIOBJ)
    _sig(gdi32.DeleteDC, wintypes.BOOL, wintypes.HDC)
    _sig(gdi32.GetDIBits, ctypes.c_int, wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
         ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT)
    if dwmapi is not None:
        _sig(dwmapi.DwmGetWindowAttribute, ctypes.c_long, HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)

# --------------------------------------------------------------------- consts
GWL_EXSTYLE = -20
GA_ROOT = 2
GW_OWNER = 4
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
DWMWA_CLOAKED = 14
WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x1, 0x2, 0x4, 0x10, 0x200
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
WS_EX_TOPMOST = 0x00000008
EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT, WINEVENT_SKIPOWNPROCESS = 0x0, 0x2
QUNS_RUNNING_D3D_FULL_SCREEN = 3
PW_CLIENTONLY, PW_RENDERFULLCONTENT = 0x1, 0x2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
BELOW_NORMAL_PRIORITY_CLASS = 0x4000
WM_HOTKEY, WM_QUIT, WM_USER = 0x0312, 0x0012, 0x0400
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000

_IGNORED_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                    "Windows.UI.Core.CoreWindow", "ApplicationFrameWindow_Hidden"}


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    process: str
    minimized: bool


# ------------------------------------------------------------------- windows
def _window_text(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_pid(hwnd: int) -> int:
    if not IS_WINDOWS:
        return 0
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def process_name(pid: int) -> str:
    if not IS_WINDOWS or not pid:
        return ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h)


def _is_cloaked(hwnd) -> bool:
    if dwmapi is None:
        return False
    cloaked = wintypes.DWORD()
    res = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return res == 0 and cloaked.value != 0


def list_windows(everything: bool = False) -> list[WindowInfo]:
    """Ventanas de aplicación visibles, filtradas como hace Discord / Alt+Tab.

    Con `everything` salen también las que se suelen descartar (flotantes, ocultas por Windows o sin título): hay juegos así.
    """
    if not IS_WINDOWS:
        return []
    own_pid = os.getpid()
    result: list[WindowInfo] = []

    def callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            title, minimized = _window_text(hwnd).strip(), bool(user32.IsIconic(hwnd))
            if _class_name(hwnd) in _IGNORED_CLASSES:
                return True
            normal = bool(title) and not (user32.GetWindow(hwnd, GW_OWNER) or _is_cloaked(hwnd)
                                          or _GetWindowLongPtr(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW)
            if not normal:
                if not everything:
                    return True
                rect = window_rect(hwnd)             # las diminutas nunca son un juego
                if not minimized and (rect is None or rect[2] < 200 or rect[3] < 150):
                    return True
            pid = window_pid(hwnd)
            if pid == own_pid:
                return True
            process = process_name(pid)
            result.append(WindowInfo(int(hwnd), title or process or "Ventana sin título", process, minimized))
        except Exception:  # nunca dejar que una ventana rara rompa la enumeración
            log.debug("Error enumerando ventana", exc_info=True)
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return result


def extended_frame_bounds(hwnd: int) -> tuple[int, int, int, int] | None:
    """Rectángulo visible de la ventana (sin los bordes invisibles de redimensionado): lo que captura WGC."""
    if not IS_WINDOWS or not hwnd or dwmapi is None:
        return None
    r = RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:  # DWMWA_EXTENDED_FRAME_BOUNDS
        return None
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """Rectángulo de la ventana en píxeles físicos (incluye bordes)."""
    if not IS_WINDOWS or not hwnd:
        return None
    r = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def is_window(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and user32.IsWindow(hwnd))


def is_minimized(hwnd: int) -> bool:
    return bool(IS_WINDOWS and user32.IsIconic(hwnd))


def client_rect_on_screen(hwnd: int) -> tuple[int, int, int, int] | None:
    """Área cliente (sin bordes ni barra de título) en píxeles físicos de pantalla."""
    if not IS_WINDOWS or not is_window(hwnd) or is_minimized(hwnd):
        return None
    rect = RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    pt = POINT(0, 0)
    if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
        return None
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    return pt.x, pt.y, w, h


def print_window(hwnd: int) -> np.ndarray | None:
    """Captura el área cliente con PrintWindow (funciona aunque la ventana esté tapada).

    Devuelve BGR (H, W, 3) o None. Algunos juegos DirectX/Vulkan devuelven negro:
    en ese caso se devuelve None y el llamador usa la captura de pantalla.
    """
    if not IS_WINDOWS or not is_window(hwnd) or is_minimized(hwnd):
        return None
    rect = RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    if w <= 0 or h <= 0:
        return None
    hdc_win = user32.GetDC(hwnd)
    if not hdc_win:
        return None
    mem_dc = gdi32.CreateCompatibleDC(hdc_win)
    bmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    try:
        old = gdi32.SelectObject(mem_dc, bmp)
        ok = user32.PrintWindow(hwnd, mem_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT)
        gdi32.SelectObject(mem_dc, old)  # GetDIBits exige que el bitmap no esté seleccionado
        if not ok:
            return None
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        buf = (ctypes.c_ubyte * (w * h * 4))()
        lines = gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        if lines != h:
            return None
        img = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)[:, :, :3].copy()
        if img.max() < 8:  # todo negro -> PrintWindow no soportado por este juego
            return None
        return img
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hdc_win)


def visible_parts(hwnds: list[int], grid: int = 12) -> list[tuple[int, int, int, int]]:
    """Trozos de las ventanas dadas que se ven realmente en pantalla (no tapados por otras).

    Se usa para no leer con el OCR la propia ventana de la app cuando está encima del
    juego, sin ocultarla de las capturas (así el usuario puede seguir haciendo capturas).
    """
    if not IS_WINDOWS or not hwnds:
        return []
    own = {int(h) for h in hwnds}
    out: list[tuple[int, int, int, int]] = []
    for hwnd in own:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            continue
        r = RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            continue
        w, h = r.right - r.left, r.bottom - r.top
        if w <= 0 or h <= 0:
            continue
        cw, ch = w / grid, h / grid
        for i in range(grid):
            for j in range(grid):
                pt = POINT(int(r.left + (i + 0.5) * cw), int(r.top + (j + 0.5) * ch))
                hit = user32.WindowFromPoint(pt)
                root = user32.GetAncestor(hit, GA_ROOT) if hit else None
                if root and int(root) in own:
                    out.append((int(r.left + i * cw), int(r.top + j * ch), int(cw) + 2, int(ch) + 2))
    return out


# ------------------------------------------------------------------- overlay
def exclude_from_capture(hwnd: int) -> bool:
    """Hace que la ventana NO aparezca en capturas (Windows 10 2004+).

    Así el overlay nunca se lee a sí mismo con el OCR, y tampoco sale en
    grabaciones ni en el stream de Discord/OBS.
    """
    if not IS_WINDOWS:
        return False
    ok = bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
    if not ok:
        log.warning("SetWindowDisplayAffinity falló (error %s). ¿Windows anterior a 10 2004?",
                    ctypes.get_last_error())
    return ok


def include_in_capture(hwnd: int) -> bool:
    """Vuelve a mostrar la ventana en capturas y streams (deshace exclude_from_capture)."""
    return bool(IS_WINDOWS and user32.SetWindowDisplayAffinity(hwnd, WDA_NONE))


def make_noactivate(hwnd: int) -> None:
    if not IS_WINDOWS:
        return
    ex = _GetWindowLongPtr(hwnd, GWL_EXSTYLE)
    _SetWindowLongPtr(hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)


def force_topmost(hwnd: int) -> None:
    if not IS_WINDOWS:
        return
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER)


def is_topmost(hwnd: int) -> bool:
    return bool(IS_WINDOWS and is_window(hwnd) and _GetWindowLongPtr(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)


def remove_topmost(hwnd: int) -> bool:
    """Quita el "siempre encima" a otra ventana (el juego) para que no tape al overlay.

    No cambia su tamaño ni su foco: el juego sigue a pantalla completa y con el teclado.
    """
    if not IS_WINDOWS or not is_window(hwnd):
        return False
    return bool(user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER))


def foreground_window() -> int:
    return int(user32.GetForegroundWindow() or 0) if IS_WINDOWS else 0


def is_game_foreground(game_hwnd: int) -> bool:
    """¿Está el jugador en el juego? Vale cualquier ventana del mismo proceso (o de esta app)."""
    if not IS_WINDOWS or not game_hwnd:
        return True
    fg = foreground_window()
    if not fg:
        return True  # sin información (p. ej. pantalla de bloqueo): no se pausa por si acaso
    pid = window_pid(fg)
    return pid == window_pid(game_hwnd) or pid == os.getpid()


def exclusive_fullscreen_running() -> bool:
    """True si hay un juego Direct3D en pantalla completa EXCLUSIVA (ahí Windows no deja dibujar encima)."""
    if not IS_WINDOWS:
        return False
    state = ctypes.c_int(0)
    try:
        if shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
    except Exception:
        return False
    return state.value == QUNS_RUNNING_D3D_FULL_SCREEN


class ForegroundWatcher:
    """Avisa al instante cuando otra ventana pasa a primer plano (p. ej. al hacer clic en el juego).

    El hook se registra en el hilo que lo crea y necesita su bucle de mensajes: crearlo en
    el hilo de la interfaz de Qt.
    """

    def __init__(self, callback: Callable[[int], None]):
        self._callback = callback
        self._hook = None
        self._proc = None
        if not IS_WINDOWS:
            return

        def proc(_hook, _event, hwnd, _obj, _child, _thread, _time):
            try:
                self._callback(int(hwnd or 0))
            except Exception:
                log.debug("Error en ForegroundWatcher", exc_info=True)

        self._proc = WINEVENTPROC(proc)  # mantener la referencia viva
        self._hook = user32.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, self._proc,
                                            0, 0, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS)

    def close(self) -> None:
        if IS_WINDOWS and self._hook:
            user32.UnhookWinEvent(self._hook)
            self._hook = None


def set_window_rect(hwnd: int, x: int, y: int, w: int, h: int) -> bool:
    """Coloca una ventana en píxeles físicos (evita conversiones de DPI de Qt)."""
    if not IS_WINDOWS:
        return False
    return bool(user32.SetWindowPos(hwnd, HWND_TOPMOST, int(x), int(y), int(w), int(h),
                                    SWP_NOACTIVATE | SWP_NOOWNERZORDER))


def lower_process_priority() -> None:
    if IS_WINDOWS:
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)


# ------------------------------------------------------------------- hotkeys
_SPECIAL_VK = {
    "SPACE": 0x20, "ESC": 0x1B, "ESCAPE": 0x1B, "TAB": 0x09, "RETURN": 0x0D, "ENTER": 0x0D,
    "BACKSPACE": 0x08, "INS": 0x2D, "INSERT": 0x2D, "DEL": 0x2E, "DELETE": 0x2E,
    "HOME": 0x24, "END": 0x23, "PGUP": 0x21, "PAGEUP": 0x21, "PGDOWN": 0x22, "PAGEDOWN": 0x22,
    "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28, "PAUSE": 0x13,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE,
    ",": 0xBC, ".": 0xBE, "/": 0xBF, "\\": 0xDC,
}


def parse_hotkey(text: str) -> tuple[int, int] | None:
    """'Ctrl+Alt+T' -> (modificadores, código virtual). None si no es válido."""
    if not text:
        return None
    parts = [p.strip() for p in text.replace(" ", "").split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    key = None
    for p in parts:
        up = p.upper()
        if up in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif up == "ALT":
            mods |= MOD_ALT
        elif up == "SHIFT":
            mods |= MOD_SHIFT
        elif up in ("WIN", "META", "SUPER"):
            mods |= MOD_WIN
        else:
            key = up
    if key is None:
        return None
    if len(key) == 1 and key.isalnum() and key.isascii():
        vk = ord(key)
    elif key.startswith("F") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    elif key.startswith("NUM") and key[3:].isdigit():
        vk = 0x60 + int(key[3:])
    elif key in _SPECIAL_VK:
        vk = _SPECIAL_VK[key]
    else:
        return None
    return mods, vk


class HotkeyListener(threading.Thread):
    """Atajos globales con RegisterHotKey: funcionan aunque el juego tenga el foco."""

    def __init__(self, bindings: dict[str, str], on_hotkey: Callable[[str], None]):
        super().__init__(name="hotkeys", daemon=True)
        self._bindings = bindings
        self._on_hotkey = on_hotkey
        self._tid = 0
        self._ready = threading.Event()
        self.failed: list[str] = []

    def run(self) -> None:  # pragma: no cover - requiere Windows
        if not IS_WINDOWS:
            self._ready.set()
            return
        self._tid = kernel32.GetCurrentThreadId()
        msg = MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, WM_USER, WM_USER, 0)  # crea la cola de mensajes
        ids: dict[int, str] = {}
        for i, (action, combo) in enumerate(self._bindings.items(), start=1):
            parsed = parse_hotkey(combo)
            if not parsed:
                self.failed.append(f"{action} ({combo}): combinación no válida")
                continue
            mods, vk = parsed
            if user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                ids[i] = action
            else:
                self.failed.append(f"{combo}: ya la usa otra aplicación")
        self._ready.set()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam in ids:
                    try:
                        self._on_hotkey(ids[msg.wParam])
                    except Exception:
                        log.exception("Error en atajo %s", ids[msg.wParam])
        finally:
            for i in ids:
                user32.UnregisterHotKey(None, i)

    def wait_ready(self, timeout: float = 2.0) -> None:
        self._ready.wait(timeout)

    def stop(self) -> None:
        if IS_WINDOWS and self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
