"""Read-only file checks and game plugin detection for package imports."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from pathlib import Path

from core.card_scan import ScanCancelled

_CONFIG = 'com.bepis.bepinex.sideloader.cfg'


def check_cancel(event):
    if event is not None and event.is_set():
        raise ScanCancelled('已取消，保留上次完整结果')


def identity(st: os.stat_result) -> str:
    return f'{st.st_dev}:{st.st_ino}'


def path_key(path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def overlaps(a: Path, b: Path) -> bool:
    return a.is_relative_to(b) or b.is_relative_to(a)


def linked(st):
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def walk(root: Path, event=None, *, skip_links=False):
    """默认严格盘点。导入时可忽略链接，但始终不沿链接遍历。"""
    stack = [root]
    while stack:
        check_cancel(event)
        parent = stack.pop()
        if linked(parent.lstat()):
            if skip_links:
                continue
            raise ValueError(f'扫描目录包含链接或重解析点，请用独立目录：{parent}')
        with os.scandir(parent) as entries:
            for entry in sorted(entries, key=lambda e: e.name.casefold()):
                check_cancel(event)
                path = Path(entry.path)
                st = path.lstat()
                if linked(st):
                    if skip_links:
                        continue
                    raise ValueError(f'扫描范围内发现链接或重解析点：{path}')
                if stat.S_ISDIR(st.st_mode):
                    stack.append(path)
                elif stat.S_ISREG(st.st_mode):
                    yield path, st


def fingerprint(path: Path, st=None) -> tuple:
    st = st or path.lstat()
    if linked(st) or not stat.S_ISREG(st.st_mode):
        raise ValueError(f'无法核实文件身份：{path}')
    return identity(st), st.st_size, st.st_mtime_ns


def digest_file(path: Path, event=None) -> str:
    sha = hashlib.sha256()
    with path.open('rb') as src:
        while chunk := src.read(1024 * 1024):
            check_cancel(event)
            sha.update(chunk)
    return sha.hexdigest()


def additional_dirs(root: Path) -> list[str]:
    cfg = root / 'BepInEx' / 'config' / _CONFIG
    if not cfg.is_file():
        return []
    for line in cfg.read_text(encoding='utf-8-sig', errors='replace').splitlines():
        key, sep, value = line.partition('=')
        if sep and key.strip().lower() == 'additional mods directory':
            value = value.strip().strip('"')
            if value:
                return [str((root / value).resolve())]
    return []


def inspect_stiletto(root: Path) -> dict:
    """只采信目标实例最近一次完整加载的证据。绝不执行或导入插件。"""
    def unknown(reason):
        return {'version': '', 'status': reason}

    base = Path(root) / 'BepInEx'
    plugins = base / 'plugins'
    config = base / 'config'
    try:
        if any(p.exists() and linked(p.lstat()) for p in (Path(root), base, plugins, config)):
            return unknown('插件目录无效')
        if not plugins.is_dir():
            return unknown('未安装')
        candidates = [p for p, _ in walk(plugins) if re.fullmatch(r'(?:(?:KK|KKS)[_ -])?Stiletto\.dl[l_]', p.name, re.I)]
        active = [p for p in candidates if p.suffix.lower() == '.dll']
        if not active:
            return unknown('已停用（.dl_）' if candidates else '未安装')
        if len(active) != 1:
            return unknown('检测到多个高跟鞋插件 DLL，无法确认版本')
        dll_stamp = fingerprint(active[0])
        modified = dll_stamp[2]
        cfgs = [Path(root) / 'doorstop_config.ini']
        if config.is_dir():
            cfgs.extend(p for p in config.iterdir() if 'stiletto' in p.name.lower() and p.suffix.lower() == '.cfg')
        for cfg in cfgs:
            if cfg.is_file():
                _, size, mtime = fingerprint(cfg)
                if size > 2**22:
                    return unknown('高跟鞋插件配置过大(>4 MB)')
                text = cfg.read_text(encoding='utf-8-sig', errors='replace')
                if re.search(r'^\s*enable(?:d|[ _-]*(?:plugin|stiletto))?\s*=\s*(?:false|off|0)\b', text, re.I | re.M):
                    return unknown('高跟鞋插件已停用')
                modified = max(modified, mtime)
        log = base / 'LogOutput.log'
        if not log.is_file():
            return unknown('有 DLL，缺少加载日志')
        log_stamp = fingerprint(log)
        if log_stamp[2] < modified:
            return unknown('DLL 或配置已更改，等待新日志')
        versions = set()
        failed = complete = False
        with log.open(encoding='utf-8-sig', errors='replace') as stream:
            for line in stream:
                if re.search(r'BepInEx\]\s*(?:BepInEx \d|Chainloader started)', line, re.I):
                    versions.clear()
                    failed = complete = False
                if 'stiletto' in line.lower():
                    match = re.search(r'BepInEx\]\s*Loading \[(?:KKS?[_ -])?Stiletto v?(\d+\.\d+\.\d+(?:\.\d+)?)\]', line, re.I)
                    if match:
                        versions.add(match[1])
                    elif re.search(r'error|fatal|fail|exception|disabled|skipping|could not', line, re.I):
                        failed = True
                if versions and re.search(r'BepInEx\]\s*Chainloader startup complete', line, re.I):
                    complete = True
        if fingerprint(active[0]) != dll_stamp or fingerprint(log) != log_stamp:
            return unknown('读取期间 DLL 或日志已变化')
        if failed or not complete or len(versions) != 1:
            return unknown('检测到上次启动时，高跟鞋插件加载可能失败')
        return {'version': versions.pop(), 'status': '检测到上次启动时，高跟鞋插件可正常加载'}
    except (OSError, ValueError):
        return unknown('高跟鞋插件可用状态未知')
