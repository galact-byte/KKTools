"""Deployment-independent checks before importing files into a game."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

from core.inventory import linked

_GAMES = {'koikatu', 'koikatuvr', 'koikatsusunshine', 'koikatsusunshinevr', 'charastudio',
          'initsetting', 'koikatsu', 'koikatsuvr', 'koikatsu sunshine', 'koikatsu party'}


def ensure_writable(*paths):
    """Reject redirects even when the last component does not yet exist."""
    for raw in paths:
        path = Path(raw).absolute()
        for parent in (*reversed(path.parents), path):
            try:
                st = parent.lstat()
            except FileNotFoundError:
                continue
            if linked(st):
                raise ValueError(f'目标路径包含链接或重解析点，请改选独立目录：{parent}')
        if path.is_file() and path.stat().st_nlink > 1:
            raise ValueError(f'目标文件有多个硬链接：{path}')


def _process_names():
    if os.name != 'nt':
        proc = Path('/proc')
        if not proc.is_dir():
            raise OSError('无法确认游戏进程状态')
        for pid in proc.iterdir():
            if pid.name.isdigit():
                try:
                    yield (pid / 'comm').read_text().strip()
                except (FileNotFoundError, ProcessLookupError):
                    pass
        return
    from ctypes import wintypes as w

    class Process(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD),
                    ('heap', ctypes.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                    ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD),
                    ('exe', w.WCHAR * 260)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    handle = w.HANDLE(handle)
    try:
        info = Process()
        info.size = ctypes.sizeof(info)
        if not kernel.Process32FirstW(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        while True:
            yield info.exe
            if not kernel.Process32NextW(handle, ctypes.byref(info)):
                if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                    raise ctypes.WinError(ctypes.get_last_error())
                break
    finally:
        kernel.CloseHandle(handle)


def ensure_stopped():
    for name in _process_names():
        if name.casefold().removesuffix('.exe') in _GAMES:
            raise ValueError(f'游戏或启动器正在运行，退出后再继续：{name}')
