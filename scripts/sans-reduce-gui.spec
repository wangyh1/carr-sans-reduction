# -*- mode: python ; coding: utf-8 -*-
"""One-folder PyInstaller bundle for the Qt workbench."""

from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata


source_root = Path(SPEC).resolve().parent.parent / "src"
entry_point = source_root / "sans_reduction" / "gui" / "__main__.py"
bundle_name = "sans-reduction"

analysis = Analysis(
    [str(entry_point)],
    pathex=[str(source_root)],
    datas=copy_metadata("carr-sans-reduction"),
    hooksconfig={"matplotlib": {"backends": ["QtAgg"]}},
)
archive = PYZ(analysis.pure)
executable = EXE(
    archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name=bundle_name,
    upx=False,
    console=False,
)
bundle = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    upx=False,
    name=bundle_name,
)
