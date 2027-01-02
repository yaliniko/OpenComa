"""The Windows clipboard. Textual's own one is separate from it and copying out depends on the terminal."""
import ctypes
import time
from ctypes import wintypes

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 2

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
for function, result, arguments in (
        (user32.OpenClipboard, wintypes.BOOL, [wintypes.HWND]), (user32.CloseClipboard, wintypes.BOOL, []),
        (user32.EmptyClipboard, wintypes.BOOL, []), (user32.GetClipboardData, wintypes.HANDLE, [wintypes.UINT]),
        (user32.SetClipboardData, wintypes.HANDLE, [wintypes.UINT, wintypes.HANDLE]),
        (kernel32.GlobalAlloc, wintypes.HGLOBAL, [wintypes.UINT, ctypes.c_size_t]),
        (kernel32.GlobalLock, wintypes.LPVOID, [wintypes.HGLOBAL]), (kernel32.GlobalUnlock, wintypes.BOOL, [wintypes.HGLOBAL]),
        (kernel32.GlobalSize, ctypes.c_size_t, [wintypes.HGLOBAL]), (kernel32.GlobalFree, wintypes.HGLOBAL, [wintypes.HGLOBAL])):
    function.restype, function.argtypes = result, arguments


def _open():
    for _ in range(10):  # another program may be using it for a moment
        if user32.OpenClipboard(None):
            return
        time.sleep(0.01)
    raise OSError("The clipboard is in use by another program.")


def read() -> str:
    """The text on the clipboard, empty if there is none."""
    _open()
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        address = kernel32.GlobalLock(handle) if handle else None
        if not address:
            return ""
        try:
            data = ctypes.string_at(address, kernel32.GlobalSize(handle) // 2 * 2)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
    return data.decode("utf-16-le", "replace").split("\0", 1)[0].replace("\r\n", "\n")


def write(text: str):
    data = (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\0").encode("utf-16-le", "replace")
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    address = kernel32.GlobalLock(handle) if handle else None
    if not address:
        raise OSError("Not enough memory to copy.")
    ctypes.memmove(address, data, len(data))
    kernel32.GlobalUnlock(handle)
    try:
        _open()
    except OSError:
        kernel32.GlobalFree(handle)
        raise
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):  # on success Windows owns the memory
            kernel32.GlobalFree(handle)
            raise OSError("Could not copy.")
    finally:
        user32.CloseClipboard()
