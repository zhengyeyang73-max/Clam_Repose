# -*- coding: utf-8 -*-
"""Clam Repose 精简原型的 PyInstaller 规格：单文件夹（onedir）、无控制台窗口。

构建（项目根目录下执行）：
    .venv\\Scripts\\pyinstaller.exe --noconfirm --clean --distpath dist --workpath build packaging\\ClamRepose.spec

资源根：冻结后是 sys._MEIPASS（即 dist\\ClamRepose\\_internal\\），运行期的 assets_dir() = <资源根>\\assets，
所以下面的目标目录都写成 assets/...。只带运行期需要的资源，不带预览图、源图、工具与测试。
"""
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))
ASSETS = os.path.join(ROOT, 'assets')

datas = [
    (os.path.join(ASSETS, 'pixel'), 'assets/pixel'),
    (os.path.join(ASSETS, 'fonts'), 'assets/fonts'),
    (os.path.join(ASSETS, 'icon', 'icon.png'), 'assets/icon'),
    (os.path.join(ASSETS, 'audio', 'bgm_main.mp3'), 'assets/audio'),
]
datas += collect_data_files('pygame', includes=['*.ttf', '*.bmp'])
binaries = collect_dynamic_libs('pygame')

a = Analysis(
    [os.path.join(ROOT, 'main.py')],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['pgzero', 'pytest', '_pytest'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='ClamRepose',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(ASSETS, 'icon', 'icon.ico'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='ClamRepose',
)
