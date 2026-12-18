"""配布パッケージング・ライセンス自動収集・インストーラー定義の単体テスト (CN-APP-004, 005)."""

from __future__ import annotations

from pathlib import Path

from build_installer import read_project_version
from collect_licenses import (
    EXCLUDED_DISTRIBUTION_NAMES,
    collect_runtime_distributions,
    generate_license_bundle,
    normalize_dist_name,
    verify_distribution_dir,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_collect_runtime_distributions_includes_core_and_excludes_dev_and_webengine() -> None:
    """ランタイム推移依存のみを収集し、開発依存および WebEngine/Pdf を除外すること."""
    dists = collect_runtime_distributions("shogi-mcp")
    names = {normalize_dist_name(d.metadata.get("Name") or "") for d in dists}

    # 必須ランタイム依存が含まれること
    for required in ("pyside6", "pyside6-essentials", "mcp", "httpx", "uvicorn"):
        assert required in names, f"{required} がランタイム依存一覧に見つかりません"

    # 除外対象および開発専用ツールが含まれないこと
    for excluded in EXCLUDED_DISTRIBUTION_NAMES | {"pytest", "mypy", "ruff", "pytest-qt"}:
        assert excluded not in names, f"除外対象 {excluded} がランタイム依存へ混入しています"


def test_generate_and_verify_license_bundle(tmp_path: Path) -> None:
    """ライセンスバンドル生成後に MIT / LGPL-3.0 表記と検証合格を満たすこと."""
    dist_dir = tmp_path / "Shogi_MCP"
    records = generate_license_bundle(dist_dir, project_root=PROJECT_ROOT)
    assert len(records) >= 5

    notice_text = (dist_dir / "THIRD_PARTY_LICENSES.txt").read_text(encoding="utf-8")
    assert "MIT License" in notice_text
    assert "LGPL-3.0" in notice_text
    assert "PySide6" in notice_text
    assert "--onedir" in notice_text

    assert verify_distribution_dir(dist_dir, require_executables=False) == []

    # 必須実行ファイル要求時は exe 欠損を検知し、配置すれば合格する
    exe_errors = verify_distribution_dir(dist_dir, require_executables=True)
    assert any("Shogi_MCP.exe" in e for e in exe_errors)
    assert any("shogi-mcp-bridge.exe" in e for e in exe_errors)

    (dist_dir / "Shogi_MCP.exe").write_bytes(b"stub")
    (dist_dir / "shogi-mcp-bridge.exe").write_bytes(b"stub")
    assert verify_distribution_dir(dist_dir, require_executables=True) == []


def test_verify_distribution_dir_detects_missing_files_and_forbidden_modules(
    tmp_path: Path,
) -> None:
    """ライセンス欠損および WebEngine / Pdf 混入を確実にエラー検出すること."""
    dist_dir = tmp_path / "Shogi_MCP"
    generate_license_bundle(dist_dir, project_root=PROJECT_ROOT)

    # 1. 除外対象 DLL の混入検知
    internal_dir = dist_dir / "_internal" / "PySide6"
    internal_dir.mkdir(parents=True)
    bad_webengine = internal_dir / "Qt6WebEngineCore.dll"
    bad_pdf = internal_dir / "Qt6Pdf.dll"
    bad_webengine.write_bytes(b"bad")
    bad_pdf.write_bytes(b"bad")

    errors = verify_distribution_dir(dist_dir)
    assert any("Qt6WebEngineCore.dll" in e for e in errors)
    assert any("Qt6Pdf.dll" in e for e in errors)

    bad_webengine.unlink()
    bad_pdf.unlink()
    assert verify_distribution_dir(dist_dir) == []

    # 2. 本体 LICENSE 欠損検知
    (dist_dir / "LICENSE").unlink()
    missing_errors = verify_distribution_dir(dist_dir)
    assert any("LICENSE" in e for e in missing_errors)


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
        'name="Shogi_MCP"',
        'name="shogi-mcp-bridge"',
        "COLLECT(",
    ):
        assert token in spec_text, f"shogi_mcp.spec に {token} が見当たりません"

    iss_text = iss_path.read_text(encoding="utf-8")
    for token in (
        f'#define MyAppVersion "{version}"',
        '#define MyAppExeName "Shogi_MCP.exe"',
        '#define MyBridgeExeName "shogi-mcp-bridge.exe"',
        "LicenseFile=",
        "THIRD_PARTY_LICENSES.txt",
        "{uninstallexe}",
    ):
        assert token in iss_text, f"shogi_mcp.iss に {token} が見当たりません"
