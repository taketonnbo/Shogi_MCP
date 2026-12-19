# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir 配布ビルド設定 (CN-APP-001, CN-APP-004, CN-APP-005, CN-ENG-001).

`Shogi_MCP.exe`（デスクトップ GUI）・`shogi-mcp-bridge.exe`（stdio ブリッジ CLI）・
`shogi-mcp-engine.exe`（内蔵 Rust 将棋エンジン）を単一の `--onedir` フォルダ
`dist/Shogi_MCP/` へまとめ、PySide6 / Qt 6 の LGPL-3.0 動的リンクを維持しつつ不要な
`QtWebEngine*` / `QtPdf*` モジュールを明示除外する。
"""

import shutil
from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).resolve().parent  # noqa: F821
SRC_DIR = PROJECT_ROOT / "src"
PERSONA_ASSETS_DIR = SRC_DIR / "shogi_mcp" / "assets" / "personas"
GUI_DATAS = (
    [(str(PERSONA_ASSETS_DIR), "shogi_mcp/assets/personas")]
    if PERSONA_ASSETS_DIR.is_dir()
    else []
)
ENGINE_RELEASE_EXE = PROJECT_ROOT / "engine" / "target" / "release" / "shogi-mcp-engine.exe"

EXCLUDED_MODULES = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DAnimation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQml",
    "PySide6.QtCharts",
    "PySide6.QtGraphs",
    "PySide6.QtBluetooth",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "tkinter",
]

HIDDEN_IMPORTS = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "anyio._backends._asyncio",
]

gui_a = Analysis(  # noqa: F821
    [str(PROJECT_ROOT / "packaging" / "run_gui.py")],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=GUI_DATAS,
    hiddenimports=HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
)

bridge_a = Analysis(  # noqa: F821
    [str(PROJECT_ROOT / "packaging" / "run_bridge.py")],
    pathex=[str(SRC_DIR)],
    binaries=[],
    datas=[],
    hiddenimports=HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
)

MERGE(  # noqa: F821
    (gui_a, "Shogi_MCP", "Shogi_MCP"),
    (bridge_a, "shogi-mcp-bridge", "shogi-mcp-bridge"),
)

# PySide6 の imageformats プラグイン (qpdf.dll) 経由で引き込まれる Qt6Pdf.dll /
# QtWebEngine 系バイナリ・データも TOC から確実に除外する (CN-APP-004, CN-APP-005)
_EXCLUDED_ARTIFACT_PATTERNS = (
    "qtwebengine",
    "qt6webengine",
    "qtpdf",
    "qt6pdf",
    "qpdf.dll",
)


def _filter_toc(toc):
    return [
        entry
        for entry in toc
        if not any(
            pat in str(entry[0]).lower() or pat in str(entry[1]).lower()
            for pat in _EXCLUDED_ARTIFACT_PATTERNS
        )
    ]


gui_a.binaries = _filter_toc(gui_a.binaries)
gui_a.datas = _filter_toc(gui_a.datas)
bridge_a.binaries = _filter_toc(bridge_a.binaries)
bridge_a.datas = _filter_toc(bridge_a.datas)

gui_pyz = PYZ(gui_a.pure)  # noqa: F821
gui_exe = EXE(  # noqa: F821
    gui_pyz,
    gui_a.scripts,
    [],
    exclude_binaries=True,
    name="Shogi_MCP",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

bridge_pyz = PYZ(bridge_a.pure)  # noqa: F821
bridge_exe = EXE(  # noqa: F821
    bridge_pyz,
    bridge_a.scripts,
    [],
    exclude_binaries=True,
    name="shogi-mcp-bridge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(  # noqa: F821
    gui_exe,
    gui_a.binaries,
    gui_a.datas,
    bridge_exe,
    bridge_a.binaries,
    bridge_a.datas,
    strip=False,
    upx=False,
    name="Shogi_MCP",
)

# PyInstaller 6 (--onedir) では COLLECT 内の BINARY が `_internal/` 配下へ入るため、
# 二重同梱を避けつつ `{app}` 直下（dist/Shogi_MCP/shogi-mcp-engine.exe）1 箇所へ統一配置する
if ENGINE_RELEASE_EXE.is_file():
    dist_bundle_dir = Path(DISTPATH) / "Shogi_MCP"  # noqa: F821
    shutil.copy2(ENGINE_RELEASE_EXE, dist_bundle_dir / "shogi-mcp-engine.exe")
