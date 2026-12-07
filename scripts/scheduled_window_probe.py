"""Read one dedicated CloudShell client frame without starting or controlling it."""

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import struct
import subprocess
import sys


WINDOW_CLASSES = {"endfield": "MaaEnd.CloudShell", "azur": "Azp.CloudShell"}


def check_window(game, pid):
    # PrintWindow is synchronous. A stale window can block the caller, so keep
    # this observation in a child process with a timeout.
    result = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), game, str(pid)],
                            capture_output=True, timeout=8)
    return result.returncode == 0


def bind(dll, name, result, *args):
    function = getattr(dll, name)
    function.argtypes, function.restype = args, result
    return function


def find_window(user, class_name, pid):
    callback_type = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    enumerate_windows = bind(user, "EnumWindows", w.BOOL, callback_type, w.LPARAM)
    window_pid = bind(user, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
    window_class = bind(user, "GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
    matches = []

    @callback_type
    def collect(hwnd, _):
        owner = w.DWORD()
        window_pid(hwnd, c.byref(owner))
        name = c.create_unicode_buffer(128)
        if owner.value == pid and window_class(hwnd, name, len(name)) and name.value == class_name:
            matches.append(hwnd)
        return True

    if enumerate_windows(collect, 0) and len(matches) == 1:
        return matches[0]
    return None


def frame_available(game, pid):
    user, gdi = c.WinDLL("user32"), c.WinDLL("gdi32")
    window_class = WINDOW_CLASSES[game]
    hwnd = find_window(user, window_class, pid)
    rect = w.RECT()
    client_rect = bind(user, "GetClientRect", w.BOOL, w.HWND, c.POINTER(w.RECT))
    if not hwnd or not client_rect(hwnd, c.byref(rect)) or min(rect.right, rect.bottom) <= 0:
        return False
    width, height = rect.right, rect.bottom
    create_dc = bind(gdi, "CreateCompatibleDC", w.HDC, w.HDC)
    delete_dc = bind(gdi, "DeleteDC", w.BOOL, w.HDC)
    create_bitmap = bind(gdi, "CreateDIBSection", w.HANDLE, w.HDC, c.c_void_p, w.UINT,
                         c.POINTER(c.c_void_p), w.HANDLE, w.DWORD)
    select = bind(gdi, "SelectObject", w.HANDLE, w.HDC, w.HANDLE)
    delete = bind(gdi, "DeleteObject", w.BOOL, w.HANDLE)
    print_window = bind(user, "PrintWindow", w.BOOL, w.HWND, w.HDC, w.UINT)
    dc = create_dc(None)
    if not dc:
        return False
    bitmap = previous = None
    try:
        info = c.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0))
        bits = c.c_void_p()
        bitmap = create_bitmap(dc, info, 0, c.byref(bits), None, 0)
        if not bitmap or not bits:
            return False
        previous = select(dc, bitmap)
        # Capture the client area, including the WebView2 compositor surface.
        if not previous or not print_window(hwnd, dc, 0x3) or find_window(user, window_class, pid) != hwnd:
            return False
        pixels = c.cast(bits, c.POINTER(w.DWORD))
        first = pixels[0] & 0xffffff
        return any((pixels[y * width + x] & 0xffffff) != first
                   for y in range(0, height, max(1, height // 32))
                   for x in range(0, width, max(1, width // 32)))
    finally:
        if previous:
            select(dc, previous)
        if bitmap:
            delete(bitmap)
        delete_dc(dc)


if __name__ == "__main__":
    raise SystemExit(0 if frame_available(sys.argv[1], int(sys.argv[2])) else 2)
