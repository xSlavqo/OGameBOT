# -*- mode: python ; coding: utf-8 -*-
"""Jeden OGameBOT.exe — panel + bot. Dane (config/runtime) obok EXE."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all

block_cipher = None
root = Path(SPECPATH)

datas = [
    (str(root / "frontend"), "frontend"),
    (str(root / "VERSION"), "."),
    (
        str(root / "backend" / "integrations" / "discord" / "config.example.json"),
        "backend/integrations/discord",
    ),
]
binaries = []
hiddenimports = [
    "tray_launcher",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "playwright",
    "playwright.sync_api",
    "greenlet",
    "pyee",
    "discord",
    "pystray",
    "PIL",
    "multipart",
]

for pkg in (
    "playwright",
    "fastapi",
    "starlette",
    "uvicorn",
    "discord",
    "aiohttp",
    "pystray",
):
    collected_datas, collected_binaries, collected_hidden = collect_all(pkg)
    datas += collected_datas
    binaries += collected_binaries
    hiddenimports += collected_hidden

a = Analysis(
    [str(root / "main_ogamebot.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="OGameBOT",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
