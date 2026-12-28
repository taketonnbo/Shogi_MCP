"""システムテスト補助ツール (generate_system_test_report.py / system_test_env.ps1) の単体テスト."""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import generate_system_test_report as report_mod
from shogi_mcp.domain import KifParseError, parse_kif

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_SCRIPT = REPO_ROOT / "scripts" / "system_test_env.ps1"


def _sample_results() -> dict[str, Any]:
    return {
        "run_id": "20261228_160000",
        "executed_at": "2026-12-28T16:00:00+09:00",
        "environment": {
            "branch": "develop",
            "commit_sha": "abc1234",
            "os_version": "Windows 11",
            "python_version": "3.13.0",
            "mcp_endpoint": "http://127.0.0.1:8765/mcp",
            "display": {
                "name": "DISPLAY1",
                "resolution": "1920x1080",
                "dpi_scale": 1.0,
            },
        },
        "scenarios": [
            {
                "scenario_id": "ST-PLAY-001",
                "title": "平手初期盤面表示",
                "canon_ids": ["CN-PLAY-001"],
                "status": "PASS",
                "duration_sec": 3.5,
                "error_count": 0,
                "evidence_files": ["evidence/ST-PLAY-001_01_init.png"],
                "observations": [
                    {
                        "category": "ui_ux",
                        "severity": "low",
                        "summary": "余白がやや広い",
                        "detail": "1920x1080 時のみ",
                        "suggested_action": "ux_improvement",
                        "evidence_file": "evidence/ST-PLAY-001_01_init.png",
                    }
                ],
                "notes": ["余白がやや広い", "初回表示は問題なし", "初回表示は問題なし"],
            },
            {
                "scenario_id": "ST-MCP-002",
                "area": "MCP",
                "title": "状態取得ツール呼び出し",
                "canon_ids": ["CN-MCP-001", "CN-MCP-002"],
                "status": "FAIL",
                "duration_sec": 1.2,
                "error_count": 1,
                "failure_reason": "接続タイムアウト\n再試行でも失敗",
                "evidence_files": [
                    "evidence/ST-MCP-002_01.png",
                    "evidence/ST-MCP-002_02 error.png",
                ],
                "notes": "  ",
            },
            {
                "scenario_id": "ST-PLAY-006",
                "title": "IME 変換確定テスト",
                "canon_ids": ["CN-PLAY-004"],
                "status": "SKIP",
                "duration_sec": 0.0,
                "error_count": 0,
                "notes": "手動確認へ切り出し",
            },
        ],
        "run_observations": [
            {
                "category": "test_infra",
                "severity": "info",
                "summary": "全体実行は安定",
                "suggested_action": "note_only",
            }
        ],
        "log_summary": {
            "error_count": 1,
            "warning_count": 2,
            "traceback_count": 0,
            "errors_summary_file": "logs/errors_summary.txt",
        },
        "cleanup_summary": {
            "orphan_count": 0,
            "remaining_process_pids": [],
            "restored_verified": True,
            "lock_released": True,
        },
        "manual_items": [
            {
                "scenario_id": "ST-PLAY-006",
                "category": "IME",
                "reason": "変換確定 Enter の区別は Type ツールで再現不可",
                "delegated_to": "ENV-DEV-WIN 手動確認",
            }
        ],
    }


def test_collect_observation_rows_deduplicates_matching_notes() -> None:
    """observations[].summary と完全一致する notes は重複展開されず、固有メモのみ展開される."""
    data = _sample_results()
    rows = report_mod.collect_observation_rows(data["scenarios"], data["run_observations"])

    summaries = [row["summary"] for row in rows]
    assert summaries == [
        "余白がやや広い",
        "初回表示は問題なし",
        "手動確認へ切り出し",
        "全体実行は安定",
    ]
    assert rows[1]["category"] == "other"
    assert rows[1]["severity"] == "info"
    assert rows[1]["suggested_action"] == "note_only"
    assert rows[3]["source"] == "(実行全体)"


def test_compute_summary_and_area_coverage() -> None:
    """合否集計・通過率・observation_count・領域別カバレッジが正しく算出される."""
    data = _sample_results()
    rows = report_mod.collect_observation_rows(data["scenarios"], data["run_observations"])
    summary = report_mod.compute_summary(data["scenarios"], rows)
    assert summary == {
        "total": 3,
        "pass": 1,
        "fail": 1,
        "blocked": 0,
        "skip": 1,
        "pass_rate": 33.3,
        "observation_count": 4,
    }

    areas = report_mod.compute_area_coverage(data["scenarios"])
    assert [a["area"] for a in areas] == ["PLAY", "MCP"]
    assert areas[0]["total"] == 2
    assert areas[0]["pass"] == 1
    assert areas[0]["skip"] == 1
    assert areas[1]["fail"] == 1
    assert areas[1]["canon_ids"] == ["CN-MCP-001", "CN-MCP-002"]


def test_render_report_includes_all_sections_and_log_excerpt(tmp_path: Path) -> None:
    """report.md に全 6 セクション・URL エンコード済みリンク・ログ抜粋省略が含まれる."""
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    summary_lines = [f"line-{i}" for i in range(1, 6)]
    (logs_dir / "errors_summary.txt").write_text("\n".join(summary_lines), encoding="utf-8")

    md = report_mod.render_report(
        _sample_results(),
        base_dir=tmp_path,
        max_log_excerpt_lines=3,
    )
    assert "## 1. 実行サマリ" in md
    assert "## 2. 領域別・原典 ID カバレッジ" in md
    assert "## 3. シナリオ別結果一覧" in md
    assert "### FAIL / BLOCKED 詳細" in md
    assert "## 4. 気づいた点・備考（Observations / Notes）横断集計一覧" in md
    assert "## 5. 異常ログ／孤立プロセス確認サマリ" in md
    assert "### 終了時クリーンアップ・孤立プロセス確認" in md
    assert "## 6. 手動／CI 切り出し残項目" in md
    assert "evidence/ST-MCP-002_02%20error.png" in md
    assert "line-1\nline-2\nline-3" in md
    assert "以降 2 行省略" in md
    assert "ENV-DEV-WIN 手動確認" in md
    assert "| **退避データ復元（SHA-256 検証）** | はい |" in md
    assert "| **排他ロック解放** | はい |" in md
    assert "通過率の算出定義: `PASS / 総数`（`SKIP` を含む）" in md


def test_render_report_blocks_path_traversal_and_expands_fence(tmp_path: Path) -> None:
    """errors_summary_file のパストラバーサル / 絶対パス拒否とバッククォート入り抜粋."""
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("TOP_SECRET_VALUE", encoding="utf-8")
    run_dir = tmp_path / "run"
    run_dir.mkdir()

    for bad_path in ("../secret.txt", str(secret_file)):
        data = _sample_results()
        data["log_summary"]["errors_summary_file"] = bad_path
        md = report_mod.render_report(data, base_dir=run_dir)
        assert "TOP_SECRET_VALUE" not in md

    logs_dir = run_dir / "logs"
    logs_dir.mkdir()
    (logs_dir / "errors_summary.txt").write_text(
        "before\n```\ninside\n```\nafter", encoding="utf-8"
    )
    data_fence = _sample_results()
    md_fence = report_mod.render_report(data_fence, base_dir=run_dir)
    assert "````text\nbefore\n```\ninside\n```\nafter\n````" in md_fence


def test_render_report_escapes_markdown_and_handles_empty_payload() -> None:
    """パイプ・改行・バッククォートのエスケープと最小空ペイロードの安全描画."""
    data: dict[str, Any] = {
        "run_id": "run|1`x",
        "scenarios": [
            {
                "scenario_id": "ST-DOM-001",
                "title": "A|B\nC",
                "status": "PASS",
                "observations": [
                    {
                        "category": "other",
                        "severity": "info",
                        "summary": "a|b\nc",
                        "detail": "d`e",
                    }
                ],
            }
        ],
    }
    md = report_mod.render_report(data)
    assert r"`` run\|1`x ``" in md
    assert r"A\|B<br>C" in md
    assert r"a\|b<br>c" in md

    empty_md = report_mod.render_report({})
    assert "*(対象なし)*" in empty_md
    assert "*(実行シナリオなし)*" in empty_md
    assert "気づいた点・備考はありません。" in empty_md
    assert "記録された手動／CI 切り出し残項目はありません。" in empty_md


def test_generate_report_cli_and_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """CLI (--run-dir / --stdout) および異常入力（不在・不正 JSON・非オブジェクト）."""
    run_dir = tmp_path / "run_001"
    run_dir.mkdir()
    results_path = run_dir / "results.json"
    results_path.write_text(json.dumps(_sample_results(), ensure_ascii=False), encoding="utf-8")

    exit_code = report_mod.main(["--run-dir", str(run_dir)])
    assert exit_code == 0
    out_file = run_dir / "report.md"
    assert out_file.is_file()
    assert "# システムテスト実行レポート" in out_file.read_text(encoding="utf-8")

    exit_stdout = report_mod.main(["--input", str(results_path), "--stdout"])
    assert exit_stdout == 0
    captured = capsys.readouterr()
    assert "## 6. 手動／CI 切り出し残項目" in captured.out

    assert report_mod.main(["--input", str(tmp_path / "missing.json")]) == 1

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    assert report_mod.main(["--input", str(bad_json)]) == 1

    list_json = tmp_path / "list.json"
    list_json.write_text("[]", encoding="utf-8")
    assert report_mod.main(["--input", str(list_json)]) == 1


def _run_env_ps1(*args: str) -> tuple[int, dict[str, Any]]:
    cmd = [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(ENV_SCRIPT),
        *args,
        "-Json",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert proc.stdout.strip(), f"stdout empty; stderr={proc.stderr}"
    return proc.returncode, json.loads(proc.stdout)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 専用スクリプト")
def test_system_test_env_fixtures_match_kif_parser(tmp_path: Path) -> None:
    """system_test_env.ps1 が生成する .kif フィクスチャが実ドメインパーサ仕様に合致する."""
    state_root = tmp_path / "state"
    rc, payload = _run_env_ps1(
        "-Action",
        "GenerateFixtures",
        "-StateRoot",
        str(state_root),
        "-CleanFixtures",
    )
    assert rc == 0
    assert payload["ok"] is True

    fixtures_dir = Path(payload["fixtures_dir"])
    assert (fixtures_dir / "manifest.json").is_file()

    # 正常系 3 種
    for name, expected_enc in [
        ("valid_utf8_nobom.kif", "utf-8"),
        ("valid_utf8_bom.kif", "utf-8-sig"),
        ("valid_shift_jis.kif", "cp932"),
    ]:
        parsed = parse_kif((fixtures_dir / name).read_bytes())
        assert parsed.source_encoding == expected_enc
        assert parsed.total_moves == 4

    # 異常系: 二歩・非対応手合割
    with pytest.raises(KifParseError) as nifu_exc:
        parse_kif((fixtures_dir / "invalid_nifu.kif").read_bytes())
    assert nifu_exc.value.reason_code == "nifu"

    with pytest.raises(KifParseError) as handicap_exc:
        parse_kif((fixtures_dir / "invalid_handicap.kif").read_bytes())
    assert handicap_exc.value.reason_code == "unsupported_handicap"

    # 境界: 0 バイト / 2 MiB 超
    assert (fixtures_dir / "invalid_empty.kif").stat().st_size == 0
    assert (fixtures_dir / "invalid_oversize.kif").stat().st_size > 2 * 1024 * 1024


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 専用スクリプト")
def test_system_test_env_backup_lock_and_restore_cycle(tmp_path: Path) -> None:
    """退避 → クリーン化 → 二重ロック拒否 → Teardown 復元・SHA-256 検証 → 破損ロック復旧."""
    appdata_root = tmp_path / "appdata"
    state_root = tmp_path / "state"
    shogi_dir = appdata_root / "Shogi_MCP"
    history_dir = shogi_dir / "history" / "records"
    history_dir.mkdir(parents=True)
    orig_settings = '{"strength": "matsu"}'
    orig_record = "テスト棋譜"
    (shogi_dir / "engine_settings.json").write_text(orig_settings, encoding="utf-8")
    (history_dir / "sample.kif").write_text(orig_record, encoding="utf-8")

    # Setup
    rc, setup_res = _run_env_ps1(
        "-Action",
        "Setup",
        "-RunId",
        "test_run_01",
        "-AppDataRoot",
        str(appdata_root),
        "-StateRoot",
        str(state_root),
        "-SkipProcessCheck",
        "-SkipPortCheck",
        "-SkipQSettings",
        "-SkipLaunch",
    )
    assert rc == 0
    assert setup_res["ok"] is True
    assert not (shogi_dir / "engine_settings.json").exists()

    # 二重 Setup 拒否
    rc_dup, dup_res = _run_env_ps1(
        "-Action",
        "Setup",
        "-RunId",
        "test_run_02",
        "-AppDataRoot",
        str(appdata_root),
        "-StateRoot",
        str(state_root),
        "-SkipProcessCheck",
        "-SkipPortCheck",
        "-SkipQSettings",
        "-SkipLaunch",
    )
    assert rc_dup == 1
    assert dup_res["error_code"] == "ALREADY_LOCKED"

    # テスト実行中に汚されたファイルとログを配置
    (shogi_dir / "dirty.json").write_text("dirty", encoding="utf-8")
    run_logs = Path(setup_res["test_log_dir"])
    (run_logs / "app.log").write_text("INFO ok\nERROR boom\nWARNING warn\n", encoding="utf-8")

    # Teardown（復元・SHA-256 検証・ログ集計・ロック解放）
    rc_td, td_res = _run_env_ps1(
        "-Action",
        "Teardown",
        "-AppDataRoot",
        str(appdata_root),
        "-StateRoot",
        str(state_root),
        "-SkipProcessCheck",
        "-SkipPortCheck",
        "-SkipQSettings",
    )
    assert rc_td == 0
    assert td_res["lock_released"] is True
    assert td_res["log_summary"]["error_count"] == 1
    assert td_res["log_summary"]["warning_count"] == 1
    assert td_res["restored_targets"][0]["verified"] is True
    assert (shogi_dir / "engine_settings.json").read_text(encoding="utf-8") == orig_settings
    assert (history_dir / "sample.kif").read_text(encoding="utf-8") == orig_record
    assert not (shogi_dir / "dirty.json").exists()

    # 破損ロック状態からの Restore 復旧
    lock_file = state_root / "active_env.lock.json"
    lock_file.write_text("{corrupted", encoding="utf-8")
    (shogi_dir / "engine_settings.json").write_text("BROKEN", encoding="utf-8")
    rc_rst, rst_res = _run_env_ps1(
        "-Action",
        "Restore",
        "-AppDataRoot",
        str(appdata_root),
        "-StateRoot",
        str(state_root),
        "-SkipProcessCheck",
        "-SkipPortCheck",
        "-SkipQSettings",
    )
    assert rc_rst == 0
    assert rst_res["lock_released"] is True
    assert (shogi_dir / "engine_settings.json").read_text(encoding="utf-8") == orig_settings


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell 5.1 専用スクリプト")
def test_system_test_env_qsettings_all_types_and_appdata_guard(tmp_path: Path) -> None:
    """QSettings 全型（Binary / MultiString 0・1・2件含む）復元と AppDataRoot 誤上書き防止."""
    import uuid
    import winreg

    appdata_root = tmp_path / "appdata"
    other_appdata = tmp_path / "other_appdata"
    state_root = tmp_path / "state"
    (appdata_root / "Shogi_MCP").mkdir(parents=True)
    (other_appdata / "Shogi_MCP").mkdir(parents=True)
    (appdata_root / "Shogi_MCP" / "settings.json").write_text('{"a": 1}', encoding="utf-8")
    (other_appdata / "Shogi_MCP" / "keep.txt").write_text("KEEP_ME", encoding="utf-8")

    subkey = rf"Software\Shogi_MCP_SysTest_{uuid.uuid4().hex}"
    reg_path = rf"HKCU:\{subkey}"
    child_subkey = rf"{subkey}\chat"

    orig_binary = b"\x00\x01\x02\xff\x7f"
    orig_empty_binary = b""
    orig_multi_0: list[str] = []
    orig_multi_1 = ["only-one"]
    orig_multi_2 = ["alpha", "beta"]

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            winreg.SetValueEx(key, "str_val", 0, winreg.REG_SZ, "large")
            winreg.SetValueEx(key, "exp_val", 0, winreg.REG_EXPAND_SZ, "%TEMP%\\test")
            winreg.SetValueEx(key, "dword_val", 0, winreg.REG_DWORD, 42)
            winreg.SetValueEx(key, "qword_val", 0, winreg.REG_QWORD, 9_876_543_210)
            winreg.SetValueEx(key, "bin_val", 0, winreg.REG_BINARY, orig_binary)
            winreg.SetValueEx(key, "empty_bin_val", 0, winreg.REG_BINARY, orig_empty_binary)
            winreg.SetValueEx(key, "multi_0", 0, winreg.REG_MULTI_SZ, orig_multi_0)
            winreg.SetValueEx(key, "multi_1", 0, winreg.REG_MULTI_SZ, orig_multi_1)
            winreg.SetValueEx(key, "multi_2", 0, winreg.REG_MULTI_SZ, orig_multi_2)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, child_subkey) as ckey:
            winreg.SetValueEx(ckey, "avatar_size", 0, winreg.REG_SZ, "small")

        rc, setup_res = _run_env_ps1(
            "-Action",
            "Setup",
            "-RunId",
            "qs_all_types",
            "-AppDataRoot",
            str(appdata_root),
            "-StateRoot",
            str(state_root),
            "-QSettingsRegistryPath",
            reg_path,
            "-SkipProcessCheck",
            "-SkipPortCheck",
            "-SkipLaunch",
        )
        assert rc == 0
        assert setup_res["ok"] is True

        # 別 AppDataRoot を明示指定して Teardown すると拒否され、other_appdata が守られる
        rc_mismatch, mismatch_res = _run_env_ps1(
            "-Action",
            "Teardown",
            "-AppDataRoot",
            str(other_appdata),
            "-StateRoot",
            str(state_root),
            "-QSettingsRegistryPath",
            reg_path,
            "-SkipProcessCheck",
            "-SkipPortCheck",
        )
        assert rc_mismatch == 1
        assert "APPDATA_ROOT_MISMATCH" in mismatch_res["message"]
        assert (other_appdata / "Shogi_MCP" / "keep.txt").read_text(encoding="utf-8") == "KEEP_ME"

        # テスト中に QSettings を変更
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            winreg.SetValueEx(key, "str_val", 0, winreg.REG_SZ, "dirty")

        # -AppDataRoot を省略して Teardown しても manifest.source_path (appdata_root) へ復元される
        rc_td, td_res = _run_env_ps1(
            "-Action",
            "Teardown",
            "-StateRoot",
            str(state_root),
            "-QSettingsRegistryPath",
            reg_path,
            "-SkipProcessCheck",
            "-SkipPortCheck",
        )
        assert rc_td == 0
        assert td_res["lock_released"] is True
        assert all(t["verified"] is True for t in td_res["restored_targets"])
        assert (appdata_root / "Shogi_MCP" / "settings.json").read_text(
            encoding="utf-8"
        ) == '{"a": 1}'

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            assert winreg.QueryValueEx(key, "str_val")[0] == "large"
            assert winreg.QueryValueEx(key, "exp_val")[0] == "%TEMP%\\test"
            assert winreg.QueryValueEx(key, "dword_val")[0] == 42
            assert winreg.QueryValueEx(key, "qword_val")[0] == 9_876_543_210
            assert winreg.QueryValueEx(key, "bin_val")[0] == orig_binary
            assert (winreg.QueryValueEx(key, "empty_bin_val")[0] or b"") == orig_empty_binary
            assert list(winreg.QueryValueEx(key, "multi_0")[0]) == orig_multi_0
            assert list(winreg.QueryValueEx(key, "multi_1")[0]) == orig_multi_1
            assert list(winreg.QueryValueEx(key, "multi_2")[0]) == orig_multi_2
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, child_subkey) as ckey:
            assert winreg.QueryValueEx(ckey, "avatar_size")[0] == "small"
    finally:
        for path in (child_subkey, subkey):
            with contextlib.suppress(OSError):
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
