"""Is a person using Fortnite right now? Windows only; anywhere else the answer is no."""
import ctypes, sys


def in_use(quiet_seconds):
    if sys.platform != 'win32': return False
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    class Last(ctypes.Structure):
        _fields_ = [('size', ctypes.c_uint), ('tick', ctypes.c_uint)]
    last = Last(ctypes.sizeof(Last), 0); u.GetLastInputInfo(ctypes.byref(last))
    idle = ((k.GetTickCount() - last.tick) & 0xFFFFFFFF) / 1000
    if idle > quiet_seconds: return False
    pid = ctypes.c_ulong(); u.GetWindowThreadProcessId(ctypes.c_void_p(u.GetForegroundWindow()), ctypes.byref(pid))
    h = k.OpenProcess(0x1000, False, pid)
    if not h: return False
    name, n = ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
    ok = k.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, name, ctypes.byref(n)); k.CloseHandle(ctypes.c_void_p(h))
    return bool(ok) and 'fortniteclient' in name.value.lower()
