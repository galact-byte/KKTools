# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
import os
from runpy import run_path
from shutil import copyfile

bundle = run_path(str(Path(SPECPATH) / 'scripts' / 'build_7zip.py'))
ci = os.environ.get('GITHUB_ACTIONS') == 'true'
if not ci and not (bundle['OUTPUT'] / 'build.json').exists():
    bundle['prepare']()
seven_zip = bundle['prepared_dir'](require_ci=ci)
notices = bundle['NOTICES']
build_info = Path(SPECPATH) / 'core' / 'build_info.json'

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[
        (str(seven_zip / '7z.exe'), '7zip'),
        (str(seven_zip / '7z.dll'), '7zip'),
    ],
    datas=[
        ('web/dist', 'web/dist'),
        ('assets/kktools.ico', 'assets'),
        *([(str(build_info), 'core')] if build_info.is_file() else []),
        ('core/update_helper.ps1', 'core'),
        (str(seven_zip / 'License.txt'), '7zip'),
        (str(notices), '.'),
    ],
    hiddenimports=['webview', 'webview.platforms.edgechromium'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PyQt6', 'PySide6', 'PySide2', 'PyQt5', 'tkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='KKTools',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=['7z.exe', '7z.dll'],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/kktools.ico',
)

copyfile(notices, Path(DISTPATH) / notices.name)
