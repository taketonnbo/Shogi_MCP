# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir 配布ビルド設定 (CN-APP-001, CN-APP-004, CN-APP-005, CN-ENG-001, CN-AUD-INV-003).

`Shogi_MCP.exe`（デスクトップ GUI）・`shogi-mcp-bridge.exe`（stdio ブリッジ CLI）・
`shogi-mcp-engine.exe`（内蔵 Rust 将棋エンジン）を単一の `--onedir` フォルダ
`dist/Shogi_MCP/` へまとめ、PySide6 / Qt 6（`QtMultimedia` 含む）の LGPL-3.0 動的リンクを維持しつつ
不要な `QtWebEngine*` / `QtPdf*` モジュールを明示除外する。
また、BGM 7 曲・SE 9 音および存在時の内蔵 TTS モデル（Kokoro-82M）・非 GPL TTS ランタイムを収集する。
"""

import importlib.util
import shutil
import warnings
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

PROJECT_ROOT = Path(SPECPATH).resolve().parent  # noqa: F821
SRC_DIR = PROJECT_ROOT / "src"
PERSONA_ASSETS_DIR = SRC_DIR / "shogi_mcp" / "assets" / "personas"
BRANDING_ASSETS_DIR = SRC_DIR / "shogi_mcp" / "assets" / "branding"
ICONS_ASSETS_DIR = SRC_DIR / "shogi_mcp" / "assets" / "icons"
AUDIO_ASSETS_DIR = SRC_DIR / "shogi_mcp" / "assets" / "audio"
AUDIO_BGM_ASSETS_DIR = AUDIO_ASSETS_DIR / "bgm"
AUDIO_SE_ASSETS_DIR = AUDIO_ASSETS_DIR / "se"
AUDIO_TTS_ASSETS_DIR = AUDIO_ASSETS_DIR / "tts"
TTS_MODEL_FILES = ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin")

GUI_DATAS = []
GUI_BINARIES = []

if not BRANDING_ASSETS_DIR.is_dir():
    raise FileNotFoundError(
        f"必須ブランドアセットディレクトリが見つかりません: {BRANDING_ASSETS_DIR}"
    )
GUI_DATAS.append((str(BRANDING_ASSETS_DIR), "shogi_mcp/assets/branding"))

if not ICONS_ASSETS_DIR.is_dir():
    raise FileNotFoundError(
        f"必須 UI アイコンディレクトリが見つかりません: {ICONS_ASSETS_DIR}"
    )
GUI_DATAS.append((str(ICONS_ASSETS_DIR), "shogi_mcp/assets/icons"))

if PERSONA_ASSETS_DIR.is_dir():
    GUI_DATAS.append((str(PERSONA_ASSETS_DIR), "shogi_mcp/assets/personas"))

if AUDIO_BGM_ASSETS_DIR.is_dir():
    GUI_DATAS.append((str(AUDIO_BGM_ASSETS_DIR), "shogi_mcp/assets/audio/bgm"))
else:
    warnings.warn(f"BGM アセットディレクトリが見つかりません: {AUDIO_BGM_ASSETS_DIR}", stacklevel=1)

if AUDIO_SE_ASSETS_DIR.is_dir():
    GUI_DATAS.append((str(AUDIO_SE_ASSETS_DIR), "shogi_mcp/assets/audio/se"))
else:
    warnings.warn(f"SE アセットディレクトリが見つかりません: {AUDIO_SE_ASSETS_DIR}", stacklevel=1)

# 大容量 TTS モデルは Git 非追跡。存在する場合のみ安全に同梱し、未配置時は警告を出してスキップする。
_missing_tts_models = [
    fname for fname in TTS_MODEL_FILES if not (AUDIO_TTS_ASSETS_DIR / fname).is_file()
]
if not _missing_tts_models:
    for fname in TTS_MODEL_FILES:
        GUI_DATAS.append((str(AUDIO_TTS_ASSETS_DIR / fname), "shogi_mcp/assets/audio/tts"))
else:
    warnings.warn(
        "内蔵 TTS モデルファイルが未配置のため同梱をスキップしました: "
        f"{', '.join(_missing_tts_models)} ({AUDIO_TTS_ASSETS_DIR})",
        stacklevel=1,
    )

# 非 GPL 内蔵 TTS ランタイムのデータファイル・ネイティブ DLL を安全に収集
_TTS_RUNTIME_PACKAGES = (
    ("onnxruntime", True, True),
    ("numpy", False, True),
    ("pyopenjtalk", True, True),
    ("sudachipy", True, True),
    ("sudachidict_core", True, False),
)


def _safe_collect_package(pkg_name: str, *, include_datas: bool, include_binaries: bool) -> None:
    if importlib.util.find_spec(pkg_name) is None:
        warnings.warn(f"パッケージ {pkg_name!r} が未導入のため収集をスキップします。", stacklevel=1)
        return
    if include_datas:
        try:
            GUI_DATAS.extend(collect_data_files(pkg_name))
        except Exception as exc:
            warnings.warn(f"{pkg_name} のデータファイル収集をスキップしました: {exc}", stacklevel=1)
    if include_binaries:
        try:
            GUI_BINARIES.extend(collect_dynamic_libs(pkg_name))
        except Exception as exc:
            warnings.warn(f"{pkg_name} の動的ライブラリ収集をスキップしました: {exc}", stacklevel=1)


for _pkg_name, _inc_datas, _inc_bins in _TTS_RUNTIME_PACKAGES:
    _safe_collect_package(_pkg_name, include_datas=_inc_datas, include_binaries=_inc_bins)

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

# KokoroOnnxTtsBackend は遅延 importlib.import_module() 経由で読み込むため GUI 側へ明示指定
GUI_HIDDEN_IMPORTS = HIDDEN_IMPORTS + [
    "onnxruntime",
    "numpy",
    "pyopenjtalk",
    "sudachipy",
    "sudachidict_core",
]

gui_a = Analysis(  # noqa: F821
    [str(PROJECT_ROOT / "packaging" / "run_gui.py")],
    pathex=[str(SRC_DIR)],
    binaries=GUI_BINARIES,
    datas=GUI_DATAS,
    hiddenimports=GUI_HIDDEN_IMPORTS,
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

APP_ICON_ICO = BRANDING_ASSETS_DIR / "Shogi_MCP.ico"
if not APP_ICON_ICO.is_file():
    raise FileNotFoundError(f"必須アプリアイコンが見つかりません: {APP_ICON_ICO}")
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
    icon=str(APP_ICON_ICO),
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
