"""システムテスト補助ツール (generate_system_test_report.py / system_test_env.ps1) の単体テスト."""

from __future__ import annotations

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
                "notes": ["余白がやや広い", "初回表示は問題なし"],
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
