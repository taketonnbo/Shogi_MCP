"""Windows 配布バンドルおよび Inno Setup インストーラーの一気通貫ビルドスクリプト (CN-APP-005).

実行手順:
1. `scripts/check_licenses.py` による GPL-only 禁止検証
2. `uv run --with pyinstaller` による `--onedir` ビルド (`Shogi_MCP.exe` + `shogi-mcp-bridge.exe`)
   ※ GPL/Bootloader 例外付き PyInstaller を `pyproject.toml` 依存へ混入させないためビルド時のみ実行
3. `scripts/collect_licenses.py` によるライセンス同梱および除外モジュール未混入検証
4. `Shogi_MCP.exe --version` および `shogi-mcp-bridge.exe --version` の起動スモーク検証
5. Inno Setup (`ISCC.exe`) による `Shogi_MCP-Setup-<version>.exe` 生成
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from check_licenses import check_installed_distributions
from collect_licenses import generate_license_bundle, verify_distribution_dir


def read_project_version(project_root: Path) -> str:
    """`pyproject.toml` からプロジェクトバージョンを読み取る."""
    pyproject = project_root / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    version = data.get("project", {}).get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError(f"pyproject.toml からバージョンを取得できません: {pyproject}")
    return version.strip()


def find_iscc_executable() -> Path | None:
    """Inno Setup コンパイラ (`ISCC.exe`) のパスを検出する."""
    on_path = shutil.which("ISCC") or shutil.which("iscc")
    if on_path:
        return Path(on_path)

    candidates = [
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Inno Setup 6" / "ISCC.exe")

    for cand in candidates:
        if cand.is_file():
            return cand
    return None


_SMOKE_TEST_TIMEOUT_SEC = 30.0
_CLEAN_ENV_DROP_KEYS: tuple[str, ...] = (
    "VIRTUAL_ENV",
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
)


def _run_checked(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> str:
    result = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"コマンド失敗 (exit={result.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        )
    return result.stdout.strip()


def smoke_test_executables(dist_dir: Path, expected_version: str) -> None:
    """ビルド済み単体実行ファイルが Python 環境非依存で起動・応答することを検証する."""
    env = {k: v for k, v in os.environ.items() if k not in _CLEAN_ENV_DROP_KEYS}
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONUTF8"] = "1"

    # CLI ブリッジ (console=True): --version の終了コード 0 および標準出力を厳密検証
    bridge_exe = dist_dir / "shogi-mcp-bridge.exe"
    bridge_out = _run_checked(
        [str(bridge_exe), "--version"],
        cwd=dist_dir,
        env=env,
        timeout=_SMOKE_TEST_TIMEOUT_SEC,
    )
    expected_bridge = f"shogi-mcp-bridge {expected_version}"
    if expected_bridge not in bridge_out:
        raise RuntimeError(
            "shogi-mcp-bridge.exe --version 出力が想定と不一致: "
            f"expected={expected_bridge!r}, got={bridge_out!r}"
        )

    # GUI 本体 (console=False): --version 正常終了(0) と外部ホスト無断指定拒否(2) を検証
    gui_exe = dist_dir / "Shogi_MCP.exe"
    _run_checked(
        [str(gui_exe), "--version"],
        cwd=dist_dir,
        env=env,
        timeout=_SMOKE_TEST_TIMEOUT_SEC,
    )
    reject_proc = subprocess.run(
        [str(gui_exe), "--host", "0.0.0.0"],
        cwd=dist_dir,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_SMOKE_TEST_TIMEOUT_SEC,
    )
    if reject_proc.returncode != 2:
        raise RuntimeError(
            "Shogi_MCP.exe --host 0.0.0.0 が設定エラー (exit=2) で拒否されませんでした: "
            f"exit={reject_proc.returncode}"
        )


def build_distribution(
    project_root: Path,
    *,
    skip_pyinstaller: bool = False,
    skip_inno: bool = False,
    require_inno: bool = False,
) -> Path:
    """配布バンドル（および Inno Setup インストーラー）をビルドして出力パスを返す."""
    if skip_pyinstaller and require_inno:
        raise ValueError(
            "--skip-pyinstaller と --require-inno は同時指定できません"
            "（実行ファイル未検証のままインストーラーを生成しないため）。"
        )
    version = read_project_version(project_root)
    dist_dir = project_root / "dist" / "Shogi_MCP"

    # 1. GPL-only 禁止チェック
    violations = check_installed_distributions()
    if violations:
        details = "; ".join(f"{v.package}=={v.version}: {v.reason}" for v in violations)
        raise RuntimeError(f"ライセンス検証失敗: {details}")

    # 2. PyInstaller --onedir ビルド
    if not skip_pyinstaller:
        spec_file = project_root / "packaging" / "shogi_mcp.spec"
        _run_checked(
            [
                "uv",
                "run",
                "--with",
                "pyinstaller>=6.10.0",
                "pyinstaller",
                "--noconfirm",
                "--clean",
                str(spec_file),
            ],
            cwd=project_root,
        )

    # 3. ライセンス同梱・検証
    generate_license_bundle(dist_dir, project_root=project_root)
    errors = verify_distribution_dir(dist_dir, require_executables=not skip_pyinstaller)
    if errors:
        raise RuntimeError("配布検証失敗:\n" + "\n".join(f"- {e}" for e in errors))

    # 4. 実行ファイル起動スモーク検証
    if not skip_pyinstaller:
        smoke_test_executables(dist_dir, version)

    # 5. Inno Setup コンパイル（--skip-pyinstaller 時は実行ファイル未構築のためスキップ）
    if skip_inno or skip_pyinstaller:
        return dist_dir

    iscc = find_iscc_executable()
    if iscc is None:
        if require_inno:
            raise FileNotFoundError(
                "Inno Setup (ISCC.exe) が見つかりません。Inno Setup 6 をインストールしてください。"
            )
        print("[INFO] ISCC.exe が未導入のためインストーラー生成をスキップしました。")
        return dist_dir

    iss_file = project_root / "packaging" / "installer" / "shogi_mcp.iss"
    _run_checked(
        [str(iscc), f"/DMyAppVersion={version}", str(iss_file)],
        cwd=project_root,
    )
    installer_exe = project_root / "dist" / "installer" / f"Shogi_MCP-Setup-{version}.exe"
    if not installer_exe.is_file():
        raise FileNotFoundError(f"インストーラー出力が見つかりません: {installer_exe}")
    return installer_exe


def main(argv: list[str] | None = None) -> int:
    """CLI エントリポイント."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Shogi_MCP Windows 配布バンドルおよびインストーラービルドツール"
    )
    parser.add_argument(
        "--skip-pyinstaller",
        action="store_true",
        help="PyInstaller ビルドと exe スモーク検証をスキップし、ライセンス収集のみ実行する",
    )
    parser.add_argument(
        "--skip-inno",
        action="store_true",
        help="Inno Setup インストーラー生成をスキップする",
    )
    parser.add_argument(
        "--require-inno",
        action="store_true",
        help="ISCC.exe が見つからない場合に失敗させる（CI リリース検証用）",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="プロジェクトルートディレクトリ",
    )
    args = parser.parse_args(argv)

    try:
        output_path = build_distribution(
            args.project_root,
            skip_pyinstaller=args.skip_pyinstaller,
            skip_inno=args.skip_inno,
            require_inno=args.require_inno,
        )
    except Exception as exc:
        print(f"[FAIL] 配布ビルドエラー: {exc}", file=sys.stderr)
        return 1

    print(f"[PASS] 配布ビルド完了: {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
