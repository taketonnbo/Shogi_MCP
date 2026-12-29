"""配布パッケージング・ライセンス自動収集・インストーラー定義の単体テスト (CN-APP-004, 005)."""

from __future__ import annotations

import importlib.util
import io
import os
import sys
from pathlib import Path

import pytest

from build_installer import (
    _find_free_loopback_port,
    _probe_mcp_initialize,
    build_distribution,
    compute_directory_size_bytes,
    read_project_version,
    verify_bundled_tts_models,
)
from collect_licenses import (
    AUDIO_ASSETS_NOTICE_FILENAME,
    EXCLUDED_DISTRIBUTION_NAMES,
    REQUIRED_BGM_FILENAMES,
    REQUIRED_BRANDING_FILENAMES,
    REQUIRED_ICON_FILENAMES,
    REQUIRED_QT_LGPL_FILES,
    REQUIRED_SE_FILENAMES,
    REQUIRED_TTS_MODEL_FILENAMES,
    collect_runtime_distributions,
    generate_license_bundle,
    normalize_dist_name,
    verify_distribution_dir,
)
from collect_licenses import (
    main as collect_licenses_main,
)
from shogi_mcp.application import GameApplicationService
from shogi_mcp.mcp_server import EmbeddedMcpServer

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_collect_runtime_distributions_includes_extras_and_excludes_dev_and_webengine() -> None:
    """ランタイム推移依存（extra 経由含む）を収集し、開発依存および WebEngine/Pdf を除外すること."""
    dists = collect_runtime_distributions("shogi-mcp")
    names = {normalize_dist_name(d.metadata.get("Name") or "") for d in dists}

    # 必須ランタイム依存および mcp -> pyjwt[crypto] 経由・TTS 推移依存が含まれること
    for required in (
        "pyside6",
        "pyside6-essentials",
        "mcp",
        "httpx",
        "uvicorn",
        "pyjwt",
        "cryptography",
        "cffi",
        "pycparser",
        "onnxruntime",
        "numpy",
        "pyopenjtalk-plus",
        "sudachipy",
        "sudachidict-core",
        "protobuf",
        "flatbuffers",
    ):
        assert required in names, f"{required} がランタイム依存一覧に見つかりません"

    # 除外対象および開発専用ツールが含まれないこと
    for excluded in EXCLUDED_DISTRIBUTION_NAMES | {"pytest", "mypy", "ruff", "pytest-qt"}:
        assert excluded not in names, f"除外対象 {excluded} がランタイム依存へ混入しています"


def test_generate_and_verify_license_bundle_includes_lgpl_and_gpl_texts(tmp_path: Path) -> None:
    """MIT・LGPL-3.0/GPL-3.0 全文・全依存ライセンスが同梱され、検証が合格すること."""
    dist_dir = tmp_path / "Shogi_MCP"
    records = generate_license_bundle(dist_dir, project_root=PROJECT_ROOT)
    assert len(records) >= 10

    raw_bytes = (dist_dir / "THIRD_PARTY_LICENSES.txt").read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")  # Inno Setup 6 互換 UTF-8 BOM
    notice_text = raw_bytes.decode("utf-8-sig")
    assert "MIT License" in notice_text
    assert "shogi-mcp-engine" in notice_text
    assert "LGPL-3.0" in notice_text
    assert "PySide6" in notice_text
    assert "cryptography" in notice_text.lower()
    assert "--onedir" in notice_text
    assert "Suno" in notice_text
    assert "NOT covered by the MIT License" in notice_text
    assert "procedurally synthesized" in notice_text
    assert "Kokoro-82M" in notice_text
    assert "Apache-2.0" in notice_text
    assert "GPL-3.0 transitive dependencies" in notice_text

    # LGPL-3.0 Section 4(b) 必須の原文ファイルが同梱されていること
    for fname, title, version in REQUIRED_QT_LGPL_FILES:
        fpath = dist_dir / "licenses" / "qt-lgpl-3.0" / fname
        assert fpath.is_file()
        body = fpath.read_text(encoding="utf-8")
        assert title in body and version in body

    # 音声アセット・Kokoro-82M 表記ファイルが同梱されていること
    audio_notice = dist_dir / "licenses" / "audio-assets" / AUDIO_ASSETS_NOTICE_FILENAME
    assert audio_notice.is_file()
    audio_notice_text = audio_notice.read_text(encoding="utf-8")
    assert "Suno Pro" in audio_notice_text
    assert "NOT covered by the Shogi_MCP source code MIT License" in audio_notice_text
    assert "MIT License" in audio_notice_text
    assert "Kokoro-82M" in audio_notice_text
    assert "Apache License, Version 2.0" in audio_notice_text
    assert "hexgrad/misaki" in audio_notice_text
    assert "thewh1teagle/kokoro-onnx" in audio_notice_text
    assert "GPL-3.0 transitive" in audio_notice_text

    assert verify_distribution_dir(dist_dir, require_executables=False) == []

    # 必須実行ファイル・ブランドアセット要求時は欠損を検知し、配置すれば合格する
    exe_errors = verify_distribution_dir(dist_dir, require_executables=True)
    assert any("Shogi_MCP.exe" in e for e in exe_errors)
    assert any("shogi-mcp-bridge.exe" in e for e in exe_errors)
    assert any("shogi-mcp-engine.exe" in e for e in exe_errors)
    assert any("Shogi_MCP.ico" in e for e in exe_errors)

    (dist_dir / "Shogi_MCP.exe").write_bytes(b"stub")
    (dist_dir / "shogi-mcp-bridge.exe").write_bytes(b"stub")
    (dist_dir / "shogi-mcp-engine.exe").write_bytes(b"stub")
    branding_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "branding"
    branding_dir.mkdir(parents=True)
    for fname in REQUIRED_BRANDING_FILENAMES:
        (branding_dir / fname).write_bytes(b"asset")
    icons_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "icons"
    icons_dir.mkdir(parents=True)
    for fname in REQUIRED_ICON_FILENAMES:
        (icons_dir / fname).write_bytes(b"<svg/>")
    assert verify_distribution_dir(dist_dir, require_executables=True) == []

    # require_audio_assets=True で BGM/SE と QtMultimedia の同梱検証が動作する
    # （直前で branding アセット配置済みのためここでは exe + branding + audio を検査）
    audio_errors = verify_distribution_dir(
        dist_dir, require_executables=True, require_audio_assets=True
    )
    assert any("bgm_home.ogg" in e for e in audio_errors)
    assert any("se_move_normal.wav" in e for e in audio_errors)
    assert any("QtMultimedia" in e for e in audio_errors)

    bgm_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "audio" / "bgm"
    se_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "audio" / "se"
    pyside_dir = dist_dir / "_internal" / "PySide6"
    bgm_dir.mkdir(parents=True)
    se_dir.mkdir(parents=True)
    pyside_dir.mkdir(parents=True)
    for fname in REQUIRED_BGM_FILENAMES:
        (bgm_dir / fname).write_bytes(b"ogg")
    for fname in REQUIRED_SE_FILENAMES:
        (se_dir / fname).write_bytes(b"wav")
    (pyside_dir / "Qt6Multimedia.dll").write_bytes(b"dll")
    assert (
        verify_distribution_dir(dist_dir, require_executables=True, require_audio_assets=True) == []
    )


def test_verify_distribution_dir_detects_missing_texts_dirs_and_forbidden_paths(
    tmp_path: Path,
) -> None:
    """LGPL 原文欠損・空ディレクトリ・ディレクトリ名/ファイル名経由の混入を確実に検知すること."""
    dist_dir = tmp_path / "Shogi_MCP"
    generate_license_bundle(dist_dir, project_root=PROJECT_ROOT)

    # 1. ファイル名およびディレクトリ名経由の除外モジュール混入を検知
    internal_dir = dist_dir / "_internal" / "PySide6"
    internal_dir.mkdir(parents=True)
    bad_files = [
        internal_dir / "Qt6WebEngineCore.dll",
        internal_dir / "Qt6Pdf.dll",
        internal_dir / "qpdf.dll",
    ]
    locales_dir = dist_dir / "_internal" / "qtwebengine_locales"
    locales_dir.mkdir(parents=True)
    bad_locale = locales_dir / "en-US.pak"
    for f in [*bad_files, bad_locale]:
        f.write_bytes(b"bad")

    errors = verify_distribution_dir(dist_dir)
    assert any("Qt6WebEngineCore.dll" in e for e in errors)
    assert any("Qt6Pdf.dll" in e for e in errors)
    assert any("qpdf.dll" in e for e in errors)
    assert any("qtwebengine_locales" in e for e in errors)

    for f in [*bad_files, bad_locale]:
        f.unlink()
    assert verify_distribution_dir(dist_dir) == []

    # 2. LGPL-3.0 / GPL-3.0 原文欠損検知
    lgpl_file = dist_dir / "licenses" / "qt-lgpl-3.0" / "LGPL-3.0-only.txt"
    lgpl_file.unlink()
    lgpl_errors = verify_distribution_dir(dist_dir)
    assert any("LGPL-3.0-only.txt" in e for e in lgpl_errors)

    # 3. 音声アセットライセンス表記欠損検知
    audio_notice = dist_dir / "licenses" / "audio-assets" / AUDIO_ASSETS_NOTICE_FILENAME
    audio_notice.unlink()
    audio_notice_errors = verify_distribution_dir(dist_dir)
    assert any(AUDIO_ASSETS_NOTICE_FILENAME in e for e in audio_notice_errors)

    # 4. 本体 LICENSE 欠損検知
    (dist_dir / "LICENSE").unlink()
    missing_errors = verify_distribution_dir(dist_dir)
    assert any("LICENSE" in e for e in missing_errors)


def test_build_distribution_rejects_skip_pyinstaller_with_require_inno(tmp_path: Path) -> None:
    """--skip-pyinstaller と --require-inno の危険な併用を拒否すること."""
    with pytest.raises(ValueError, match="--skip-pyinstaller"):
        build_distribution(tmp_path, skip_pyinstaller=True, require_inno=True)


def test_packaging_spec_and_inno_setup_consistency() -> None:
    """PyInstaller spec と Inno Setup .iss がバージョン・実行ファイル・除外設定で整合すること."""
    version = read_project_version(PROJECT_ROOT)
    spec_path = PROJECT_ROOT / "packaging" / "shogi_mcp.spec"
    iss_path = PROJECT_ROOT / "packaging" / "installer" / "shogi_mcp.iss"

    assert spec_path.is_file()
    assert iss_path.is_file()

    spec_text = spec_path.read_text(encoding="utf-8")
    for token in (
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtPdf",
        "qpdf.dll",
        "_filter_toc",
        "shogi_mcp/assets/branding",
        "shogi_mcp/assets/icons",
        "shogi_mcp/assets/personas",
        "shogi_mcp/assets/audio/bgm",
        "shogi_mcp/assets/audio/se",
        "shogi_mcp/assets/audio/tts",
        "Shogi_MCP.ico",
        "icon=",
        "kokoro-v1.0.int8.onnx",
        "voices-v1.0.bin",
        "onnxruntime",
        "pyopenjtalk",
        "sudachipy",
        "sudachidict_core",
        "GUI_DATAS",
        "GUI_BINARIES",
        "GUI_HIDDEN_IMPORTS",
        'name="Shogi_MCP"',
        'name="shogi-mcp-bridge"',
        "shogi-mcp-engine.exe",
        "ENGINE_RELEASE_EXE",
        "COLLECT(",
    ):
        assert token in spec_text, f"shogi_mcp.spec に {token} が見当たりません"

    # PySide6.QtMultimedia が EXCLUDED_MODULES に含まれていないこと (PR #108 申し送り)
    import re

    excluded_match = re.search(r"EXCLUDED_MODULES\s*=\s*\[(.*?)\]", spec_text, re.DOTALL)
    assert excluded_match is not None
    assert '"PySide6.QtMultimedia"' not in excluded_match.group(1)
    assert "'PySide6.QtMultimedia'" not in excluded_match.group(1)

    personas_dir = PROJECT_ROOT / "src" / "shogi_mcp" / "assets" / "personas"
    for fname in (
        "alice_standing.png",
        "alice_avatar.png",
        "sebastian_standing.png",
        "sebastian_avatar.png",
        "kanade_standing.png",
        "kanade_avatar.png",
        "alice_normal.png",
        "alice_smug.png",
        "alice_surprised.png",
        "alice_frustrated.png",
        "sebastian_normal.png",
        "sebastian_smug.png",
        "sebastian_surprised.png",
        "sebastian_frustrated.png",
        "kanade_normal.png",
        "kanade_smug.png",
        "kanade_surprised.png",
        "kanade_frustrated.png",
    ):
        assert (personas_dir / fname).is_file(), f"同梱アセットが欠落しています: {fname}"
    # 三面図・ボツ案・JPEG 原本は配布物ディレクトリへ混入させないこと
    assert list(personas_dir.glob("*turnaround*")) == []
    assert list(personas_dir.glob("*concept*")) == []
    assert list(personas_dir.glob("*.jpg")) == []

    audio_dir = PROJECT_ROOT / "src" / "shogi_mcp" / "assets" / "audio"
    for fname in REQUIRED_BGM_FILENAMES:
        assert (audio_dir / "bgm" / fname).is_file(), f"同梱 BGM が欠落しています: {fname}"
    for fname in REQUIRED_SE_FILENAMES:
        assert (audio_dir / "se" / fname).is_file(), f"同梱 SE が欠落しています: {fname}"

    branding_dir = PROJECT_ROOT / "src" / "shogi_mcp" / "assets" / "branding"
    for fname in (
        "app_icon.svg",
        "app_icon.png",
        "Shogi_MCP.ico",
        "brand_logo.svg",
        "brand_logo.png",
        "installer_wizard.bmp",
        "installer_wizard_small.bmp",
    ):
        assert (branding_dir / fname).is_file(), f"同梱ブランドアセットが欠落しています: {fname}"

    iss_text = iss_path.read_text(encoding="utf-8")
    for token in (
        f'#define MyAppVersion "{version}"',
        '#define MyAppExeName "Shogi_MCP.exe"',
        "shogi-mcp-bridge.exe",
        "shogi-mcp-engine.exe",
        "SetupIconFile=",
        "WizardImageFile=",
        "WizardSmallImageFile=",
        "Shogi_MCP.ico",
        "installer_wizard.bmp",
        "installer_wizard_small.bmp",
        "LicenseFile=",
        "THIRD_PARTY_LICENSES.txt",
        "{uninstallexe}",
    ):
        assert token in iss_text, f"shogi_mcp.iss に {token} が見当たりません"


def test_run_gui_ensure_standard_streams_fallbacks_when_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """console=False で sys.stdout/stderr が None のときに os.devnull へフォールバックすること."""
    run_gui_path = PROJECT_ROOT / "packaging" / "run_gui.py"
    spec = importlib.util.spec_from_file_location("test_packaging_run_gui", run_gui_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    with module.ensure_standard_streams():
        assert sys.stdout is not None
        assert sys.stderr is not None
        assert getattr(sys.stdout, "name", None) == os.devnull
        assert getattr(sys.stderr, "name", None) == os.devnull
        sys.stdout.write("stdout fallback check\n")
        sys.stderr.write("stderr fallback check\n")
        assert isinstance(sys.stdout.isatty(), bool)
        assert isinstance(sys.stderr.isatty(), bool)
    assert sys.stdout is None
    assert sys.stderr is None

    # 既存ストリームが有効な場合はそのまま維持されること
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf_out)
    monkeypatch.setattr(sys, "stderr", buf_err)
    with module.ensure_standard_streams():
        assert sys.stdout is buf_out
        assert sys.stderr is buf_err


def test_probe_mcp_initialize_detects_running_server_and_unused_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """スモーク検証用 MCP initialize プローブがプロキシ設定下でも正しく判別すること."""
    # 無効な HTTP_PROXY 設定下でもループバック接続がプロキシをバイパスすること
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")

    unused_port = _find_free_loopback_port()
    assert not _probe_mcp_initialize(f"http://127.0.0.1:{unused_port}/mcp", timeout=0.5)

    svc = GameApplicationService()
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        assert _probe_mcp_initialize(server.endpoint_url, timeout=2.0)


def test_verify_distribution_dir_checks_not_covered_marker_and_tts_models(
    tmp_path: Path,
) -> None:
    """AUDIO_ASSETS_NOTICE の NOT covered マーカーと --require-tts-models を検証すること."""
    dist_dir = tmp_path / "Shogi_MCP"
    generate_license_bundle(dist_dir, project_root=PROJECT_ROOT)

    # 1. AUDIO_ASSETS_NOTICE.txt から "NOT covered" を除いた場合はエラーになる
    audio_notice = dist_dir / "licenses" / "audio-assets" / AUDIO_ASSETS_NOTICE_FILENAME
    original_notice = audio_notice.read_text(encoding="utf-8")
    audio_notice.write_text(original_notice.replace("NOT covered", "covered"), encoding="utf-8")
    marker_errors = verify_distribution_dir(dist_dir)
    assert any("NOT covered" in e for e in marker_errors)
    audio_notice.write_text(original_notice, encoding="utf-8")
    assert verify_distribution_dir(dist_dir) == []

    # 2. require_tts_models=True で欠損・空ファイルを検知し、非空配置で合格する
    missing_errors = verify_distribution_dir(dist_dir, require_tts_models=True)
    for fname in REQUIRED_TTS_MODEL_FILENAMES:
        assert any(fname in e for e in missing_errors)
    assert collect_licenses_main(["--verify-dir", str(dist_dir), "--require-tts-models"]) == 1

    tts_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "audio" / "tts"
    tts_dir.mkdir(parents=True)
    for fname in REQUIRED_TTS_MODEL_FILENAMES:
        (tts_dir / fname).write_bytes(b"")
    empty_errors = verify_distribution_dir(dist_dir, require_tts_models=True)
    assert len(empty_errors) == len(REQUIRED_TTS_MODEL_FILENAMES)
    assert all("空ファイル" in e for e in empty_errors)

    for fname in REQUIRED_TTS_MODEL_FILENAMES:
        (tts_dir / fname).write_bytes(b"model-data")
    assert verify_distribution_dir(dist_dir, require_tts_models=True) == []
    assert collect_licenses_main(["--verify-dir", str(dist_dir), "--require-tts-models"]) == 0


def test_build_installer_tts_model_guards_and_size_helpers(tmp_path: Path) -> None:
    """build_installer の TTS モデル必須ガード・サイズ計測・配置検証が正しく機能すること."""
    with pytest.raises(ValueError, match="--require-tts-models"):
        build_distribution(tmp_path, skip_pyinstaller=True, require_tts_models=True)

    dist_dir = tmp_path / "Shogi_MCP"
    dist_dir.mkdir()
    with pytest.raises(RuntimeError, match="存在しません"):
        verify_bundled_tts_models(dist_dir)

    tts_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "audio" / "tts"
    tts_dir.mkdir(parents=True)
    (tts_dir / "kokoro-v1.0.int8.onnx").write_bytes(b"")
    (tts_dir / "voices-v1.0.bin").write_bytes(b"voices")
    with pytest.raises(RuntimeError, match="空ファイル"):
        verify_bundled_tts_models(dist_dir)

    (tts_dir / "kokoro-v1.0.int8.onnx").write_bytes(b"0123456789")
    sizes = verify_bundled_tts_models(dist_dir)
    assert sizes == {"kokoro-v1.0.int8.onnx": 10, "voices-v1.0.bin": 6}
    assert compute_directory_size_bytes(dist_dir) == 16


def test_installer_workflow_bundles_kokoro_models_with_sha256_and_cache() -> None:
    """installer.yml が固定 URL・SHA-256 検証・キャッシュ・必須検証フラグで整合すること."""
    workflow_path = PROJECT_ROOT / ".github" / "workflows" / "installer.yml"
    assert workflow_path.is_file()
    text = workflow_path.read_text(encoding="utf-8")

    expected_model_sha = "6E742170D309016E5891A994E1CE1559C702A2CCD0075E67EF7157974F6406CB"
    expected_voices_sha = "BCA610B8308E8D99F32E6FE4197E7EC01679264EFED0CAC9140FE9C29F1FBF7D"
    expected_tokens = (
        '"src/shogi_mcp/audio/**"',
        '"src/shogi_mcp/assets/audio/**"',
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0",
        "kokoro-v1.0.int8.onnx",
        expected_model_sha,
        "voices-v1.0.bin",
        expected_voices_sha,
        "actions/cache@v4",
        "path: src/shogi_mcp/assets/audio/tts",
        "KOKORO_MODEL_SHA256",
        "KOKORO_VOICES_SHA256",
        "Get-FileHash",
        "https://",
        "scripts/build_installer.py --require-inno --require-tts-models",
        (
            'scripts/collect_licenses.py --verify-dir "$installDir" '
            "--require-executables --require-audio-assets --require-tts-models"
        ),
        'scripts/build_installer.py --smoke-test-dir "$installDir" --require-tts-models',
    )
    for token in expected_tokens:
        assert token in text, f"installer.yml に必須設定 {token!r} が見当たりません"

    # キャッシュヒット時にも SHA-256 検証が実行されること（continue より前に検証エラー分岐）
    cached_block_start = text.index("if (Test-Path $dest)")
    cached_continue = text.index("continue", cached_block_start)
    cached_block = text[cached_block_start:cached_continue]
    assert "Get-FileHash" in cached_block
    assert "Remove-Item" in cached_block
    assert "throw" in cached_block

    gitignore_text = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "src/shogi_mcp/assets/audio/tts/" in gitignore_text
