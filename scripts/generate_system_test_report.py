#!/usr/bin/env python3
"""システムテスト実行結果 (results.json) から report.md を自動生成するツール.

標準ライブラリのみで動作し、以下の 6 セクションを出力する:
  1. 実行サマリ（実行環境情報・合否集計・通過率・気づき件数）
  2. 領域別・原典 ID カバレッジ（results.json 内の <AREA> から動的集計）
  3. シナリオ別結果一覧（+ FAIL / BLOCKED 詳細）
  4. 気づいた点・備考（Observations / Notes）横断集計一覧（重複なし展開）
  5. 異常ログ／孤立プロセス確認サマリ（+ errors_summary.txt 抜粋）
  6. 手動／CI 切り出し残項目
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

SCENARIO_AREA_PATTERN = re.compile(r"^ST-([A-Za-z0-9_]+)-\d+", re.IGNORECASE)
KNOWN_STATUSES = ("PASS", "FAIL", "BLOCKED", "SKIP")
DEFAULT_MAX_LOG_EXCERPT_LINES = 50


def _as_str(value: Any, default: str = "-") -> str:
    """値を文字列へ変換する。None・空文字・空白のみの場合は default を返す."""
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _as_int(value: Any, default: int = 0) -> int:
    """値を整数へ変換する。bool または変換不能時は default を返す."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any) -> float | None:
    """値を浮動小数点数へ変換する。bool または変換不能時は None を返す."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_bool_label(value: Any, default: str = "-") -> str:
    """真偽値を表示ラベルへ変換する."""
    if isinstance(value, bool):
        return "はい" if value else "いいえ"
    return default


def _escape_md_cell(text: Any, empty_fallback: str = "-") -> str:
    """Markdown テーブルセル向けにパイプ文字・改行をエスケープする."""
    if text is None:
        return empty_fallback
    raw = str(text)
    if not raw.strip():
        return empty_fallback
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    return normalized.replace("|", r"\|").replace("\n", "<br>")


def _escape_inline_code(text: Any, empty_fallback: str = "-") -> str:
    """インラインコードスパン向けにバッククォート・パイプ・改行を処理する."""
    if text is None:
        return empty_fallback
    raw = str(text).strip()
    if not raw:
        return empty_fallback
    cleaned = raw.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    cleaned = cleaned.replace("|", r"\|")
    if "`" in cleaned:
        return f"`` {cleaned} ``"
    return f"`{cleaned}`"


def _format_md_link(label: str, rel_path: str) -> str:
    """相対パスを Markdown リンクへ整形する（パス区切り正規化・URL エンコード対応）."""
    normalized = rel_path.replace("\\", "/").strip()
    encoded = quote(normalized, safe="/:._-~")
    return f"[{_escape_md_cell(label)}]({encoded})"


def _extract_area(scenario: dict[str, Any]) -> str:
    """シナリオの領域コード <AREA> を取得する（省略時は scenario_id から抽出）."""
    area = scenario.get("area")
    if isinstance(area, str) and area.strip():
        return area.strip().upper()
    scenario_id = str(scenario.get("scenario_id") or "").strip()
    match = SCENARIO_AREA_PATTERN.match(scenario_id)
    if match:
        return match.group(1).upper()
    return "UNKNOWN"


def _normalize_str_list(raw: Any) -> list[str]:
    """文字列または文字列配列を非空文字列リストへ正規化する."""
    if raw is None:
        return []
    if isinstance(raw, str):
        stripped = raw.strip()
        return [stripped] if stripped else []
    if not isinstance(raw, list):
        return []
    result: list[str] = []
    for item in raw:
        if item is None:
            continue
        stripped = str(item).strip()
        if stripped:
            result.append(stripped)
    return result


def _normalize_observations(raw_observations: Any) -> list[dict[str, Any]]:
    """observations / run_observations を dict リストへ正規化する."""
    if not isinstance(raw_observations, list):
        return []
    return [obs for obs in raw_observations if isinstance(obs, dict)]


def _normalize_evidence_path(raw: Any) -> str | None:
    """単一エビデンス相対パスを正規化する."""
    if raw is None:
        return None
    stripped = str(raw).strip()
    return stripped if stripped else None


def collect_observation_rows(
    scenarios: list[dict[str, Any]],
    run_observations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """全シナリオの observations / 非空 notes および run_observations を横断行へ展開する.

    重複防止規約:
      - scenarios[].observations[] の各要素を展開する
      - scenarios[].notes の各非空メモは category=other, severity=info,
        suggested_action=note_only, detail="-" として展開する
      - 同一シナリオの observations[].summary と完全一致する notes 文字列は重複展開しない
      - run_observations[] の各要素は発生元 "(実行全体)" として展開する
    """
    rows: list[dict[str, Any]] = []

    for scenario in scenarios:
        scenario_id = _as_str(scenario.get("scenario_id"), "(不明)")
        status = _as_str(scenario.get("status"), "UNKNOWN").upper()
        source_label = f"{_escape_inline_code(scenario_id)} ({_escape_inline_code(status)})"

        obs_summaries: set[str] = set()
        for obs in _normalize_observations(scenario.get("observations")):
            summary_text = _as_str(obs.get("summary"), "-")
            if summary_text != "-":
                obs_summaries.add(summary_text)
            rows.append(
                {
                    "source": source_label,
                    "category": _as_str(obs.get("category"), "other"),
                    "severity": _as_str(obs.get("severity"), "info"),
                    "summary": summary_text,
                    "detail": _as_str(obs.get("detail"), "-"),
                    "suggested_action": _as_str(obs.get("suggested_action"), "note_only"),
                    "evidence_file": _normalize_evidence_path(obs.get("evidence_file")),
                }
            )

        for note_text in _normalize_str_list(scenario.get("notes")):
            if note_text in obs_summaries:
                continue
            obs_summaries.add(note_text)
            rows.append(
                {
                    "source": source_label,
                    "category": "other",
                    "severity": "info",
                    "summary": note_text,
                    "detail": "-",
                    "suggested_action": "note_only",
                    "evidence_file": None,
                }
            )

    for obs in run_observations:
        rows.append(
            {
                "source": "(実行全体)",
                "category": _as_str(obs.get("category"), "other"),
                "severity": _as_str(obs.get("severity"), "info"),
                "summary": _as_str(obs.get("summary"), "-"),
                "detail": _as_str(obs.get("detail"), "-"),
                "suggested_action": _as_str(obs.get("suggested_action"), "note_only"),
                "evidence_file": _normalize_evidence_path(obs.get("evidence_file")),
            }
        )

    return rows


def compute_summary(
    scenarios: list[dict[str, Any]],
    observation_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """scenarios と展開済み observation_rows から summary 指標を計算する."""
    total = len(scenarios)
    counts = {status: 0 for status in KNOWN_STATUSES}
    for scenario in scenarios:
        status = _as_str(scenario.get("status"), "").upper()
        if status in counts:
            counts[status] += 1

    pass_rate = round((counts["PASS"] / total) * 100.0, 1) if total > 0 else 0.0
    return {
        "total": total,
        "pass": counts["PASS"],
        "fail": counts["FAIL"],
        "blocked": counts["BLOCKED"],
        "skip": counts["SKIP"],
        "pass_rate": pass_rate,
        "observation_count": len(observation_rows),
    }


def compute_area_coverage(scenarios: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """results.json 内の <AREA> を出現順に動的集計する."""
    area_map: dict[str, dict[str, Any]] = {}
    for scenario in scenarios:
        area = _extract_area(scenario)
        if area not in area_map:
            area_map[area] = {
                "area": area,
                "total": 0,
                "pass": 0,
                "fail": 0,
                "blocked": 0,
                "skip": 0,
                "canon_ids": [],
            }
        entry = area_map[area]
        entry["total"] += 1
        status = _as_str(scenario.get("status"), "").upper()
        if status == "PASS":
            entry["pass"] += 1
        elif status == "FAIL":
            entry["fail"] += 1
        elif status == "BLOCKED":
            entry["blocked"] += 1
        elif status == "SKIP":
            entry["skip"] += 1

        for cid in _normalize_str_list(scenario.get("canon_ids")):
            if cid not in entry["canon_ids"]:
                entry["canon_ids"].append(cid)

    return list(area_map.values())


def _format_evidence_links(evidence_files: list[str]) -> str:
    """シナリオの evidence_files を Markdown リンク列へ整形する."""
    if not evidence_files:
        return "-"
    if len(evidence_files) == 1:
        return _format_md_link("PNG", evidence_files[0])
    return ", ".join(
        _format_md_link(f"PNG{idx}", path) for idx, path in enumerate(evidence_files, start=1)
    )


def _format_scenario_note_excerpt(scenario: dict[str, Any]) -> str:
    """シナリオ一覧表の「備考抜粋」セル文字列を生成する（重複除外）."""
    snippets: list[str] = []
    seen: set[str] = set()
    for obs in _normalize_observations(scenario.get("observations")):
        summary = obs.get("summary")
        if summary is not None and str(summary).strip():
            text = str(summary).strip()
            if text not in seen:
                seen.add(text)
                snippets.append(text)
    for note_text in _normalize_str_list(scenario.get("notes")):
        if note_text not in seen:
            seen.add(note_text)
            snippets.append(note_text)
    if not snippets:
        return "-"
    return _escape_md_cell(" / ".join(snippets))


def _read_errors_summary_excerpt(
    base_dir: Path | None,
    errors_summary_file: str,
    max_lines: int,
) -> tuple[str | None, int]:
    """errors_summary.txt が base_dir 配下に実在する場合のみ抜粋テキストと省略行数を返す."""
    if base_dir is None or max_lines <= 0 or not errors_summary_file:
        return None, 0
    candidate = Path(errors_summary_file)
    if candidate.is_absolute():
        return None, 0
    resolved_base = base_dir.resolve()
    try:
        resolved_target = (resolved_base / candidate).resolve()
    except OSError:
        return None, 0
    if not resolved_target.is_relative_to(resolved_base):
        return None, 0
    if not resolved_target.is_file():
        return None, 0
    try:
        content = resolved_target.read_text(encoding="utf-8-sig")
    except OSError:
        return None, 0
    lines = content.splitlines()
    if not lines:
        return None, 0
    omitted = max(0, len(lines) - max_lines)
    return "\n".join(lines[:max_lines]), omitted


def _render_manual_items_section(lines: list[str], raw_manual_items: Any) -> None:
    """手動／CI 切り出し残項目セクションを描画する."""
    lines.append("## 6. 手動／CI 切り出し残項目")
    lines.append("")
    items = (
        [item for item in raw_manual_items if isinstance(item, dict)]
        if isinstance(raw_manual_items, list)
        else []
    )
    if not items:
        lines.append("記録された手動／CI 切り出し残項目はありません。")
        lines.append("")
        return

    lines.append("| 対象 / シナリオ ID | カテゴリ | 切り出し理由 | 委譲先 |")
    lines.append("| :--- | :---: | :--- | :--- |")
    for item in items:
        target = _escape_md_cell(item.get("scenario_id") or item.get("target"))
        category = _escape_inline_code(item.get("category"), "-")
        reason = _escape_md_cell(item.get("reason"))
        delegation = _escape_md_cell(item.get("delegated_to"))
        lines.append(f"| {target} | {category} | {reason} | {delegation} |")
    lines.append("")


def render_report(
    data: dict[str, Any],
    base_dir: Path | None = None,
    max_log_excerpt_lines: int = DEFAULT_MAX_LOG_EXCERPT_LINES,
) -> str:
    """results.json の辞書データから report.md の Markdown 文字列を生成する."""
    if not isinstance(data, dict):
        raise ValueError("results.json のトップレベルは JSON オブジェクトである必要があります。")

    run_id = _as_str(data.get("run_id"), "unknown")
    executed_at = _as_str(data.get("executed_at"), "-")

    env = data.get("environment")
    if not isinstance(env, dict):
        env = {}
    branch = _as_str(env.get("branch"), "-")
    commit_sha = _as_str(env.get("commit_sha"), "-")
    os_version = _as_str(env.get("os_version"), "-")
    python_version = _as_str(env.get("python_version"), "-")
    mcp_endpoint = _as_str(env.get("mcp_endpoint"), "http://127.0.0.1:8765/mcp")

    display = env.get("display")
    if not isinstance(display, dict):
        display = {}
    display_name = _as_str(display.get("name"), "-")
    display_resolution = _as_str(display.get("resolution"), "-")
    dpi_val = _as_float(display.get("dpi_scale"))
    dpi_str = f"{dpi_val:g}x" if dpi_val is not None else "-"
    display_summary = (
        f"{_escape_inline_code(display_name)} "
        f"({_escape_md_cell(display_resolution)}, DPI {_escape_md_cell(dpi_str)})"
    )

    raw_scenarios = data.get("scenarios")
    scenarios = (
        [item for item in raw_scenarios if isinstance(item, dict)]
        if isinstance(raw_scenarios, list)
        else []
    )
    run_observations = _normalize_observations(data.get("run_observations"))

    observation_rows = collect_observation_rows(scenarios, run_observations)
    summary = compute_summary(scenarios, observation_rows)
    area_rows = compute_area_coverage(scenarios)

    lines: list[str] = []
    lines.append(f"# システムテスト実行レポート ({_escape_inline_code(run_id)})")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 1. 実行サマリ
    lines.append("## 1. 実行サマリ")
    lines.append("")
    lines.append("| 項目 | 値 |")
    lines.append("| :--- | :--- |")
    lines.append(f"| **Run ID** | {_escape_inline_code(run_id)} |")
    lines.append(f"| **実行日時** | {_escape_md_cell(executed_at)} |")
    lines.append(
        f"| **ブランチ / コミット** | {_escape_inline_code(branch)} "
        f"({_escape_inline_code(commit_sha)}) |"
    )
    lines.append(
        f"| **OS / Python** | {_escape_md_cell(os_version)} / {_escape_md_cell(python_version)} |"
    )
    lines.append(f"| **MCP エンドポイント** | {_escape_inline_code(mcp_endpoint)} |")
    lines.append(f"| **ディスプレイ / DPI** | {display_summary} |")
    lines.append("")
    lines.append("### 合否集計")
    lines.append("")
    lines.append("| 総数 | PASS | FAIL | BLOCKED | SKIP | 通過率 | 気づき・備考件数 |")
    lines.append("| :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    lines.append(
        f"| `{summary['total']}` | `{summary['pass']}` | `{summary['fail']}` | "
        f"`{summary['blocked']}` | `{summary['skip']}` | `{summary['pass_rate']:.1f}%` | "
        f"`{summary['observation_count']}` |"
    )
    lines.append("")
    lines.append("*通過率の算出定義: `PASS / 総数`（`SKIP` を含む）*")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 2. 領域別・原典 ID カバレッジ
    lines.append("## 2. 領域別・原典 ID カバレッジ")
    lines.append("")
    lines.append("| 領域 (`<AREA>`) | 総数 | PASS | FAIL | BLOCKED | SKIP | 検証済み原典 ID |")
    lines.append("| :---: | :---: | :---: | :---: | :---: | :---: | :--- |")
    if not area_rows:
        lines.append("| *(対象なし)* | `0` | `0` | `0` | `0` | `0` | - |")
    else:
        for area_row in area_rows:
            canon_text = (
                ", ".join(_escape_inline_code(cid) for cid in area_row["canon_ids"])
                if area_row["canon_ids"]
                else "-"
            )
            lines.append(
                f"| {_escape_inline_code(area_row['area'])} | `{area_row['total']}` | "
                f"`{area_row['pass']}` | `{area_row['fail']}` | `{area_row['blocked']}` | "
                f"`{area_row['skip']}` | {canon_text} |"
            )
    lines.append("")
    lines.append("---")
    lines.append("")

    # 3. シナリオ別結果一覧
    lines.append("## 3. シナリオ別結果一覧")
    lines.append("")
    lines.append(
        "| シナリオ ID | 領域 | タイトル | 関連原典 ID | 結果 | 所要時間 (s) | "
        "異常ログ件数 | エビデンス | 備考抜粋 |"
    )
    lines.append("| :--- | :---: | :--- | :--- | :---: | :---: | :---: | :--- | :--- |")

    failed_or_blocked: list[tuple[str, str, str]] = []
    if not scenarios:
        lines.append("| *(実行シナリオなし)* | - | - | - | - | - | - | - | - |")
    else:
        for scenario in scenarios:
            scenario_id = _as_str(scenario.get("scenario_id"), "(不明)")
            area = _extract_area(scenario)
            title = _escape_md_cell(scenario.get("title"))
            canon_ids = _normalize_str_list(scenario.get("canon_ids"))
            canon_cell = (
                ", ".join(_escape_inline_code(cid) for cid in canon_ids) if canon_ids else "-"
            )
            status = _as_str(scenario.get("status"), "UNKNOWN").upper()
            duration = _as_float(scenario.get("duration_sec"))
            duration_cell = f"`{duration:.1f}`" if duration is not None else "-"
            error_count = _as_int(scenario.get("error_count"), 0)
            evidence_cell = _format_evidence_links(
                _normalize_str_list(scenario.get("evidence_files"))
            )
            note_excerpt = _format_scenario_note_excerpt(scenario)

            lines.append(
                f"| {_escape_inline_code(scenario_id)} | {_escape_inline_code(area)} | "
                f"{title} | {canon_cell} | {_escape_inline_code(status)} | "
                f"{duration_cell} | `{error_count}` | {evidence_cell} | {note_excerpt} |"
            )

            if status in ("FAIL", "BLOCKED"):
                reason = _as_str(scenario.get("failure_reason"), "理由未記載")
                failed_or_blocked.append((scenario_id, status, reason))

    if failed_or_blocked:
        lines.append("")
        lines.append("### FAIL / BLOCKED 詳細")
        lines.append("")
        for scenario_id, status, reason in failed_or_blocked:
            reason_single = reason.replace("\r\n", "\n").replace("\r", "\n").replace("\n", " ")
            lines.append(
                f"- **{_escape_inline_code(scenario_id)} ({_escape_inline_code(status)})**: "
                f"{reason_single}"
            )

    lines.append("")
    lines.append("---")
    lines.append("")

    # 4. 気づいた点・備考横断一覧
    lines.append("## 4. 気づいた点・備考（Observations / Notes）横断集計一覧")
    lines.append("")
    if not observation_rows:
        lines.append("気づいた点・備考はありません。")
    else:
        lines.append(
            "| # | 発生元 | 種別 (`category`) | 重要度 (`severity`) | 要約 (`summary`) | "
            "詳細 (`detail`) | 推奨アクション | エビデンス |"
        )
        lines.append("| :---: | :--- | :---: | :---: | :--- | :--- | :---: | :--- |")
        for idx, row in enumerate(observation_rows, start=1):
            evidence_cell = (
                _format_md_link("PNG", row["evidence_file"]) if row["evidence_file"] else "-"
            )
            lines.append(
                f"| {idx} | {row['source']} | {_escape_inline_code(row['category'])} | "
                f"{_escape_inline_code(row['severity'])} | {_escape_md_cell(row['summary'])} | "
                f"{_escape_md_cell(row['detail'])} | "
                f"{_escape_inline_code(row['suggested_action'])} | "
                f"{evidence_cell} |"
            )
    lines.append("")
    lines.append("---")
    lines.append("")

    # 5. 異常ログ／孤立プロセス確認サマリ
    lines.append("## 5. 異常ログ／孤立プロセス確認サマリ")
    lines.append("")
    log_summary = data.get("log_summary")
    if not isinstance(log_summary, dict):
        log_summary = {}

    raw_errors_file = log_summary.get("errors_summary_file")
    errors_summary_file = (
        str(raw_errors_file).strip()
        if raw_errors_file is not None and str(raw_errors_file).strip()
        else "logs/errors_summary.txt"
    )
    file_label = Path(errors_summary_file.replace("\\", "/")).name or "errors_summary.txt"
    errors_link = _format_md_link(file_label, errors_summary_file)

    error_count = _as_int(log_summary.get("error_count"), 0)
    warning_count = _as_int(log_summary.get("warning_count"), 0)
    traceback_count = _as_int(log_summary.get("traceback_count"), 0)

    lines.append("| ログ種別 | 件数 | 詳細ファイル |")
    lines.append("| :--- | :---: | :--- |")
    lines.append(f"| `ERROR` / `CRITICAL` / `FATAL` | `{error_count}` | {errors_link} |")
    lines.append(f"| `WARNING` | `{warning_count}` | {errors_link} |")
    lines.append(f"| `Traceback` | `{traceback_count}` | {errors_link} |")

    cleanup_summary = data.get("cleanup_summary")
    if not isinstance(cleanup_summary, dict):
        cleanup_summary = {}
    orphan_count = _as_int(cleanup_summary.get("orphan_count"), 0)
    restored_label = _as_bool_label(cleanup_summary.get("restored_verified"))
    lock_released_label = _as_bool_label(cleanup_summary.get("lock_released"))
    remaining_pids = cleanup_summary.get("remaining_process_pids")
    remaining_text = (
        ", ".join(str(p) for p in remaining_pids)
        if isinstance(remaining_pids, list) and remaining_pids
        else "なし"
    )

    lines.append("")
    lines.append("### 終了時クリーンアップ・孤立プロセス確認")
    lines.append("")
    lines.append("| 項目 | 結果 |")
    lines.append("| :--- | :--- |")
    remaining_cell = _escape_md_cell(remaining_text)
    lines.append(f"| **孤立プロセス件数** | `{orphan_count}`（残存 PID: {remaining_cell}） |")
    lines.append(f"| **退避データ復元（SHA-256 検証）** | {restored_label} |")
    lines.append(f"| **排他ロック解放** | {lock_released_label} |")

    excerpt, omitted = _read_errors_summary_excerpt(
        base_dir=base_dir,
        errors_summary_file=errors_summary_file,
        max_lines=max_log_excerpt_lines,
    )
    if excerpt is not None:
        max_bt_run = max((len(m.group(0)) for m in re.finditer(r"`+", excerpt)), default=0)
        fence = "`" * max(3, max_bt_run + 1)
        lines.append("")
        lines.append(f"### `{file_label}` 抜粋")
        lines.append("")
        lines.append(f"{fence}text")
        lines.append(excerpt)
        lines.append(fence)
        if omitted > 0:
            lines.append("")
            lines.append(f"*(以降 {omitted} 行省略 — 全文は {errors_link} を参照)*")

    lines.append("")
    lines.append("---")
    lines.append("")

    # 6. 手動／CI 切り出し残項目
    _render_manual_items_section(lines, data.get("manual_items"))

    return "\n".join(lines)


def generate_report_file(
    input_path: Path,
    output_path: Path | None = None,
    max_log_excerpt_lines: int = DEFAULT_MAX_LOG_EXCERPT_LINES,
) -> tuple[str, Path | None]:
    """results.json ファイルを読み込み Markdown レポートを生成し、必要に応じ書き出す."""
    if not input_path.is_file():
        raise FileNotFoundError(f"入力ファイルが見つかりません: {input_path}")

    raw_text = input_path.read_text(encoding="utf-8-sig")
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON の解析に失敗しました ({input_path}): {exc}") from exc

    markdown = render_report(
        data=data,
        base_dir=input_path.parent,
        max_log_excerpt_lines=max_log_excerpt_lines,
    )

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(markdown, encoding="utf-8", newline="\n")

    return markdown, output_path


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="システムテスト実行結果 (results.json) から report.md を自動生成します。"
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=None,
        help="テスト実行ディレクトリ (.agent_logs/system_tests/<RunId>)。",
    )
    parser.add_argument(
        "-i",
        "--input",
        type=Path,
        default=None,
        help="入力 results.json パス（--run-dir 指定時は <run-dir>/results.json が既定）。",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="出力 report.md パス（省略時は入力と同ディレクトリの report.md）。",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="生成した Markdown を標準出力へ出力する（--output 未指定時は書き出しスキップ）。",
    )
    parser.add_argument(
        "--max-log-excerpt-lines",
        type=int,
        default=DEFAULT_MAX_LOG_EXCERPT_LINES,
        help=(
            f"errors_summary.txt 抜粋の最大行数"
            f"（既定: {DEFAULT_MAX_LOG_EXCERPT_LINES}、0 で抜粋抑止）。"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    input_path: Path | None = args.input
    if input_path is None and args.run_dir is not None:
        input_path = args.run_dir / "results.json"

    if input_path is None:
        parser.error("--run-dir または --input のいずれかを指定してください。")

    output_path: Path | None = args.output
    if output_path is None and not args.stdout:
        output_path = (
            args.run_dir / "report.md"
            if args.run_dir is not None
            else input_path.parent / "report.md"
        )

    try:
        markdown, written_path = generate_report_file(
            input_path=input_path,
            output_path=output_path,
            max_log_excerpt_lines=args.max_log_excerpt_lines,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if args.stdout:
        sys.stdout.write(markdown)
    elif written_path is not None:
        print(f"[OK] レポートを生成しました: {written_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
