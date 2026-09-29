# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller's console, one-folder definition for sans-reduce.

Build with build_release.ps1. Editable YAML templates are copied beside the
executable by that script, rather than into PyInstaller's _internal directory.
"""

from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata


project_root = Path(SPEC).resolve().parent.parent
source_root = project_root / "src"
entry_point = source_root / "sans_reduction" / "cli.py"

analysis = Analysis(
    [str(entry_point)],
    pathex=[str(source_root)],
    binaries=[],
    datas=copy_metadata("carr-sans-reduction"),
    hiddenimports=["sans_reduction.interactive"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
archive = PYZ(analysis.pure)
executable = EXE(
    archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="sans-reduce",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
bundle = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=False,
    name="sans-reduce",
)
