"""Windows input injection and clipboard access through ctypes.

No third party dependencies: SendInput is the documented way to synthesise
mouse and keyboard events, and it works in almost every application.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------------------------------------------------------------- structures

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", w.LONG),
        ("dy", w.LONG),
        ("mouseData", w.DWORD),
        ("dwFlags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", w.WORD),
        ("wScan", w.WORD),
        ("dwFlags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", w.DWORD), ("wParamL", w.WORD), ("wParamH", w.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _INPUTUNION)]


# ---------------------------------------------------------------- primitives


def _send(*events: INPUT) -> None:
    if not events:
        return
    arr = (INPUT * len(events))(*events)
    user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))


def _mouse_event(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = _MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, None)
    return inp


def _key_event(vk: int, down: bool, extended: bool = False, scan: int = 0, unicode: bool = False) -> INPUT:
    flags = 0
    if not down:
        flags |= KEYEVENTF_KEYUP
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if unicode:
        flags |= KEYEVENTF_UNICODE
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = _KEYBDINPUT(vk if not unicode else 0, scan, flags, 0, None)
    return inp


def virtual_screen() -> tuple[int, int, int, int]:
    """(left, top, width, height) of the whole desktop, all monitors included."""
    g = user32.GetSystemMetrics
    return (
        g(SM_XVIRTUALSCREEN),
        g(SM_YVIRTUALSCREEN),
        g(SM_CXVIRTUALSCREEN),
        g(SM_CYVIRTUALSCREEN),
    )


def cursor_pos() -> tuple[int, int]:
    pt = w.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def mouse_move(x: int, y: int) -> None:
    """Absolute move across the whole virtual desktop."""
    vx, vy, vw, vh = virtual_screen()
    vw = max(vw - 1, 1)
    vh = max(vh - 1, 1)
    nx = int(round((x - vx) * 65535 / vw))
    ny = int(round((y - vy) * 65535 / vh))
    nx = max(0, min(65535, nx))
    ny = max(0, min(65535, ny))
    _send(
        _mouse_event(
            MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny
        )
    )


_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def mouse_button(button: str, down: bool) -> None:
    pair = _BUTTONS.get(button.lower())
    if not pair:
        return
    _send(_mouse_event(pair[0] if down else pair[1]))


def mouse_wheel(delta: int, horizontal: bool = False) -> None:
    if not delta:
        return
    _send(
        _mouse_event(
            MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL,
            data=int(delta) & 0xFFFFFFFF,
        )
    )


def mouse_click(button: str = "left") -> None:
    pair = _BUTTONS.get(button.lower())
    if not pair:
        return
    _send(_mouse_event(pair[0]), _mouse_event(pair[1]))


# ---------------------------------------------------------------- keyboard

VK: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": 0x5B,
    "rwin": 0x5C,
    "apps": 0x5D,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "shiftleft": 0xA0,
    "shiftright": 0xA1,
    "ctrlleft": 0xA2,
    "ctrlright": 0xA3,
    "altleft": 0xA4,
    "altright": 0xA5,
    "minus": 0xBD,
    "equal": 0xBB,
    "lbracket": 0xDB,
    "rbracket": 0xDD,
    "backslash": 0xDC,
    "semicolon": 0xBA,
    "quote": 0xDE,
    "comma": 0xBC,
    "period": 0xBE,
    "slash": 0xBF,
    "grave": 0xC0,
    "multiply": 0x6A,
    "add": 0x6B,
    "subtract": 0x6D,
    "decimal": 0x6E,
    "divide": 0x6F,
}
for _i in range(1, 13):
    VK[f"f{_i}"] = 0x6F + _i
for _i in range(10):
    VK[f"numpad{_i}"] = 0x60 + _i

# Keys that need the extended flag, otherwise some apps misread them.
_EXTENDED = {
    "left",
    "up",
    "right",
    "down",
    "insert",
    "delete",
    "home",
    "end",
    "pageup",
    "pagedown",
    "printscreen",
    "win",
    "rwin",
    "apps",
    "divide",
    "numlock",
    "ctrlright",
    "altright",
}


def resolve_vk(name: str) -> tuple[int, bool] | None:
    key = (name or "").strip().lower()
    if not key:
        return None
    if len(key) == 1:
        ch = key.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch), False
        return None
    vk = VK.get(key)
    if vk is None:
        return None
    return vk, key in _EXTENDED


def key_event(name: str, down: bool) -> bool:
    resolved = resolve_vk(name)
    if not resolved:
        return False
    vk, ext = resolved
    _send(_key_event(vk, down, ext))
    return True


def key_press(name: str) -> bool:
    if not key_event(name, True):
        return False
    key_event(name, False)
    return True


def release_modifiers() -> None:
    for name in ("shift", "ctrl", "alt", "win"):
        key_event(name, False)


def type_text(text: str) -> None:
    """Type arbitrary unicode text (keyboard layouts do not matter)."""
    if not text:
        return
    events: list[INPUT] = []
    units = text.encode("utf-16-le")
    for i in range(0, len(units), 2):
        code = int.from_bytes(units[i : i + 2], "little")
        events.append(_key_event(0, True, scan=code, unicode=True))
        events.append(_key_event(0, False, scan=code, unicode=True))
    # keep batches sane (SendInput accepts large arrays, but be gentle)
    for start in range(0, len(events), 128):
        _send(*events[start : start + 128])
        time.sleep(0.001)


# ---------------------------------------------------------------- clipboard

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def get_clipboard_text() -> str:
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    data = text.encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(ctypes.c_void_p(handle))
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(ctypes.c_void_p(handle))
        user32.SetClipboardData.restype = ctypes.c_void_p
        return bool(user32.SetClipboardData(CF_UNICODETEXT, ctypes.c_void_p(handle)))
    finally:
        user32.CloseClipboard()
