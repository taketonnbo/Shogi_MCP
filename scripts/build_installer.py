"""Windows 配布バンドルおよび Inno Setup インストーラーの一気通貫ビルドスクリプト.

対応原典: CN-APP-005, CN-ENG-001
実行手順:
1. `scripts/check_licenses.py` による Python 依存および Rust エンジンの GPL-only 禁止検証
2. `cargo build --release --manifest-path engine/Cargo.toml` による `shogi-mcp-engine.exe` ビルド
3. `uv run --with pyinstaller` による `--onedir` ビルド
   (`Shogi_MCP.exe` + `shogi-mcp-bridge.exe` + `shogi-mcp-engine.exe`)
   ※ GPL/Bootloader 例外付き PyInstaller を `pyproject.toml` 依存へ混入させないためビルド時のみ実行
4. `scripts/collect_licenses.py` によるライセンス同梱および除外モジュール未混入検証
5. `Shogi_MCP.exe`・`shogi-mcp-bridge.exe`・`shogi-mcp-engine.exe` の起動スモーク検証
6. Inno Setup (`ISCC.exe`) による `Shogi_MCP-Setup-<version>.exe` 生成
"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

from check_licenses import check_installed_distributions, check_rust_engine_license
from collect_licenses import (
    REQUIRED_TTS_MODEL_FILENAMES,
    generate_license_bundle,
    verify_distribution_dir,
)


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
_GUI_MCP_STARTUP_TIMEOUT_SEC = 30.0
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


def _find_free_loopback_port() -> int:
    """ローカルループバック上で一時的に利用可能なポート番号を取得する."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _probe_mcp_initialize(url: str, *, timeout: float = 1.0) -> bool:
    """Streamable HTTP MCP エンドポイントへ initialize を送信し正常応答を確認する."""
    payload = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "shogi-mcp-smoke", "version": "0.1.0"},
            },
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            body = resp.read().decode("utf-8", errors="replace")
            return '"protocolVersion"' in body
    except (OSError, urllib.error.URLError, http.client.HTTPException):
        return False


def _smoke_test_gui_embedded_mcp(
    gui_exe: Path,
    *,
    cwd: Path,
    env: dict[str, str],
) -> None:
    """console=False の Shogi_MCP.exe が内蔵 MCP サーバを起動・応答することを検証する."""
    port = _find_free_loopback_port()
    endpoint_url = f"http://127.0.0.1:{port}/mcp"
    creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    # 実環境と同じコンソール非接続起動を再現するため標準ストリームをリダイレクトしない
    proc = subprocess.Popen(
        [str(gui_exe), "--host", "127.0.0.1", "--port", str(port)],
        cwd=cwd,
        env=env,
        creationflags=creationflags,
    )
    try:
        deadline = time.monotonic() + _GUI_MCP_STARTUP_TIMEOUT_SEC
        while time.monotonic() < deadline:
            exit_code = proc.poll()
            if exit_code is not None:
                raise RuntimeError(
                    f"Shogi_MCP.exe が内蔵 MCP サーバ起動前に終了しました: exit={exit_code}"
                )
            if _probe_mcp_initialize(endpoint_url):
                return
            time.sleep(0.2)
        raise RuntimeError(
            f"Shogi_MCP.exe の内蔵 MCP サーバ ({endpoint_url}) が "
            f"{_GUI_MCP_STARTUP_TIMEOUT_SEC:.0f} 秒以内に応答しませんでした。"
        )
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5.0)


def _smoke_test_rust_engine(
    engine_exe: Path,
    *,
    cwd: Path,
    env: dict[str, str],
) -> None:
    """同梱された `shogi-mcp-engine.exe` が USI ハンドシェイクに応答し正常終了することを検証する."""
    proc = subprocess.run(
        [str(engine_exe)],
        input="usi\nisready\nquit\n",
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_SMOKE_TEST_TIMEOUT_SEC,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"shogi-mcp-engine.exe の USI スモーク検証が異常終了しました: exit={proc.returncode}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    if "usiok" not in proc.stdout or "readyok" not in proc.stdout:
        raise RuntimeError(
            "shogi-mcp-engine.exe が usiok / readyok を返しませんでした:\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def compute_directory_size_bytes(directory: Path) -> int:
    """ディレクトリ配下の全ファイル合計サイズ（バイト）を算出する."""
    return sum(p.stat().st_size for p in directory.rglob("*") if p.is_file())


def verify_bundled_tts_models(dist_dir: Path) -> dict[str, int]:
    """PyInstaller `--onedir` 配布物内の TTS モデル配置・非空性を検証しサイズ辞書を返す.

    冷凍実行時は `sys._MEIPASS == <dist_dir>/_internal` となるため、
    `resolve_tts_model_paths()` が参照する
    `_internal/shogi_mcp/assets/audio/tts/` 配下に 2 ファイルが非空で存在する契約を確認する。
    """
    tts_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "audio" / "tts"
    sizes: dict[str, int] = {}
    for fname in REQUIRED_TTS_MODEL_FILENAMES:
        model_path = tts_dir / fname
        if not model_path.is_file():
            raise RuntimeError(f"内蔵 TTS モデルが配布ディレクトリに存在しません: {model_path}")
        size = model_path.stat().st_size
        if size <= 0:
            raise RuntimeError(f"内蔵 TTS モデルが空ファイルです: {model_path}")
        sizes[fname] = size
    return sizes


def smoke_test_executables(
    dist_dir: Path,
    expected_version: str,
    *,
    require_tts_models: bool = False,
) -> None:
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

    # GUI 本体 (console=False): コンソール非接続起動で内蔵 MCP サーバが応答することを検証
    _smoke_test_gui_embedded_mcp(gui_exe, cwd=dist_dir, env=env)

    # 内蔵将棋エンジン (shogi-mcp-engine.exe): USI ハンドシェイク・終了スモーク検証
    engine_exe = dist_dir / "shogi-mcp-engine.exe"
    _smoke_test_rust_engine(engine_exe, cwd=dist_dir, env=env)

    # 内蔵 TTS モデル解決パス整合・非空検証（--require-tts-models 指定時）
    if require_tts_models:
        model_sizes = verify_bundled_tts_models(dist_dir)
        detail = ", ".join(
            f"{name}={size / (1024 * 1024):.2f} MB" for name, size in model_sizes.items()
        )
        print(f"[OK] 内蔵 TTS モデル配置・サイズ検証合格: {detail}")

    bundle_mb = compute_directory_size_bytes(dist_dir) / (1024 * 1024)
    print(f"[INFO] 配布ディレクトリ合計サイズ: {bundle_mb:.2f} MB ({dist_dir})")


def build_rust_engine(project_root: Path) -> Path:
    """同梱用の自作 Rust 将棋エンジン (`shogi-mcp-engine.exe`) を release ビルドしてパスを返す."""
    manifest_path = project_root / "engine" / "Cargo.toml"
    _run_checked(
        ["cargo", "build", "--release", "--manifest-path", str(manifest_path)],
        cwd=project_root,
    )
    exe_name = "shogi-mcp-engine.exe" if sys.platform == "win32" else "shogi-mcp-engine"
    built_exe = project_root / "engine" / "target" / "release" / exe_name
    if not built_exe.is_file():
        raise FileNotFoundError(f"Rust 将棋エンジンビルド成果物が見つかりません: {built_exe}")
    return built_exe


def build_distribution(
    project_root: Path,
    *,
    skip_pyinstaller: bool = False,
    skip_inno: bool = False,
    require_inno: bool = False,
    require_tts_models: bool = False,
) -> Path:
    """配布バンドル（および Inno Setup インストーラー）をビルドして出力パスを返す."""
    if skip_pyinstaller and require_inno:
        raise ValueError(
            "--skip-pyinstaller と --require-inno は同時指定できません"
            "（実行ファイル未検証のままインストーラーを生成しないため）。"
        )
    if skip_pyinstaller and require_tts_models:
        raise ValueError(
            "--skip-pyinstaller と --require-tts-models は同時指定できません"
            "（バンドル未生成のまま TTS モデル同梱検証をスキップしないため）。"
        )
    version = read_project_version(project_root)
    dist_dir = project_root / "dist" / "Shogi_MCP"

    # 1. GPL-only 禁止チェック（Python 依存 + Rust エンジン）
    violations = check_installed_distributions() + check_rust_engine_license(project_root)
    if violations:
        details = "; ".join(f"{v.package}=={v.version}: {v.reason}" for v in violations)
        raise RuntimeError(f"ライセンス検証失敗: {details}")

    # 2. Rust 将棋エンジン release ビルド + PyInstaller --onedir ビルド
    if not skip_pyinstaller:
        engine_exe = build_rust_engine(project_root)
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
        # PyInstaller spec 末尾の配置と統一し、dist_dir 直下 1 箇所のみへ最新ビルドを同期する
        bundled_engine = dist_dir / engine_exe.name
        if not bundled_engine.is_file():
            shutil.copy2(engine_exe, bundled_engine)
        # `_internal/` 側への誤った二重同梱を防止
        duplicate_internal = dist_dir / "_internal" / engine_exe.name
        if duplicate_internal.is_file():
            duplicate_internal.unlink()

    # 3. ライセンス同梱・検証
    generate_license_bundle(dist_dir, project_root=project_root)
    errors = verify_distribution_dir(
        dist_dir,
        require_executables=not skip_pyinstaller,
        require_audio_assets=not skip_pyinstaller,
        require_tts_models=require_tts_models,
    )
    if errors:
        raise RuntimeError("配布検証失敗:\n" + "\n".join(f"- {e}" for e in errors))

    # 4. 実行ファイル起動スモーク検証
    if not skip_pyinstaller:
        smoke_test_executables(dist_dir, version, require_tts_models=require_tts_models)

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
    installer_mb = installer_exe.stat().st_size / (1024 * 1024)
    print(f"[INFO] インストーラーサイズ: {installer_mb:.2f} MB ({installer_exe.name})")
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
        "--require-tts-models",
        action="store_true",
        help=(
            "内蔵 TTS モデル（kokoro-v1.0.int8.onnx / voices-v1.0.bin）の"
            "非空同梱検証を必須とする（CI リリースビルド用）"
        ),
    )
    parser.add_argument(
        "--smoke-test-dir",
        type=Path,
        default=None,
        help="指定ディレクトリ内のビルド済み／導入済み実行ファイルに対してスモーク検証のみを実行する",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="プロジェクトルートディレクトリ",
    )
    args = parser.parse_args(argv)

    if args.smoke_test_dir is not None:
        try:
            version = read_project_version(args.project_root)
            smoke_test_executables(
                args.smoke_test_dir,
                version,
                require_tts_models=args.require_tts_models,
            )
        except Exception as exc:
            print(f"[FAIL] 実行ファイルスモーク検証エラー: {exc}", file=sys.stderr)
            return 1
        print(f"[PASS] 実行ファイルスモーク検証完了: {args.smoke_test_dir}")
        return 0

    try:
        output_path = build_distribution(
            args.project_root,
            skip_pyinstaller=args.skip_pyinstaller,
            skip_inno=args.skip_inno,
            require_inno=args.require_inno,
            require_tts_models=args.require_tts_models,
        )
    except Exception as exc:
        print(f"[FAIL] 配布ビルドエラー: {exc}", file=sys.stderr)
        return 1

    print(f"[PASS] 配布ビルド完了: {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
