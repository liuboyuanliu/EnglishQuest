"""Enumerate local Windows processes without starting command-line utilities."""

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path


class ProcessEntry(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("usage", w.DWORD),
        ("pid", w.DWORD),
        ("heap", c.c_size_t),
        ("module", w.DWORD),
        ("threads", w.DWORD),
        ("parent", w.DWORD),
        ("priority", w.LONG),
        ("flags", w.DWORD),
        ("exe", w.WCHAR * 260),
    ]


def processes(names):
    """Return PIDs and resolved image paths for matching executable names."""
    if not hasattr(c, "WinDLL"):
        return []
    kernel = c.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "CreateToolhelp32Snapshot": ([w.DWORD, w.DWORD], w.HANDLE),
        "Process32FirstW": ([w.HANDLE, c.POINTER(ProcessEntry)], w.BOOL),
        "Process32NextW": ([w.HANDLE, c.POINTER(ProcessEntry)], w.BOOL),
        "OpenProcess": ([w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
        "QueryFullProcessImageNameW": ([w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)], w.BOOL),
        "CloseHandle": ([w.HANDLE], w.BOOL),
    }
    for name, (args, result) in signatures.items():
        function = getattr(kernel, name)
        function.argtypes, function.restype = args, result
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    rows = []
    try:
        entry = ProcessEntry()
        entry.size = c.sizeof(entry)
        found = kernel.Process32FirstW(snapshot, c.byref(entry))
        while found:
            if entry.exe.casefold() in names:
                path = None
                handle = kernel.OpenProcess(0x1000, False, entry.pid)
                if handle:
                    try:
                        buffer = c.create_unicode_buffer(32768)
                        size = w.DWORD(len(buffer))
                        if kernel.QueryFullProcessImageNameW(handle, 0, buffer, c.byref(size)):
                            path = Path(buffer.value)
                    finally:
                        kernel.CloseHandle(handle)
                rows.append((entry.pid, path))
            found = kernel.Process32NextW(snapshot, c.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return rows
