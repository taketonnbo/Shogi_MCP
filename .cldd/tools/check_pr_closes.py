#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PR body checker for `Closes #<Issue>` / `No-Issue: <reason>` conventions.

Validates the Pull Request Issue-linking convention defined in
`.agents/rules/cldd_issue_pr_rules.md` Section 2.2 using Python stdlib only.

Usage:
  python .cldd/tools/check_pr_closes.py --env PR_BODY
  python .cldd/tools/check_pr_closes.py --file pr_body.md
  python .cldd/tools/check_pr_closes.py --body "Closes #123"
  type pr_body.md | python .cldd/tools/check_pr_closes.py

Options:
  --file PATH     Read PR body from UTF-8 file (`-` reads stdin)
  --env VAR       Read PR body from an environment variable (recommended in CI)
  --body TEXT     Pass PR body text directly
  --json          Output structured JSON report
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

if sys.platform == "win32":
    try:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


# Leading `Closes #<positive-int>` (CommonMark allows 0-3 leading spaces; exclude #0 and #123abc)
CLOSES_LINE_RE = re.compile(r"^ {0,3}Closes[ \t]+#([1-9]\d*)\b(.*)$", re.IGNORECASE)
# Additional issue references on the same line (e.g. `Closes #123, #456`) trigger a warning
EXTRA_ISSUE_REF_RE = re.compile(r"#([1-9]\d*)\b")
# Alternative closing keywords (`Resolves` / `Fixes`) for unification warnings/hints
ALT_KEYWORD_LINE_RE = re.compile(r"^ {0,3}(Resolves|Fixes)[ \t]+#([1-9]\d*)\b", re.IGNORECASE)
# Explicit exemption line (`No-Issue: <non-empty reason>`)
NO_ISSUE_LINE_RE = re.compile(r"^ {0,3}No-Issue[ \t]*:[ \t]*(.*?)[ \t]*$", re.IGNORECASE)
# Placeholder-only text (e.g. `<reason>`, `<理由>`, `＜理由＞`)
PLACEHOLDER_ONLY_RE = re.compile(r"^(?:<[^>]*>|＜[^＞]*＞)$")
# Meaningful character (ASCII alphanumeric or Japanese characters including half-width katakana)
MEANINGFUL_CHAR_RE = re.compile(
    r"[0-9A-Za-z\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF\u3400-\u4DBF\uFF66-\uFF9F]"
)
# CommonMark fenced code block open (0-3 leading spaces)
FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
# CommonMark indented code block (4+ leading spaces or leading tab)
INDENTED_CODE_RE = re.compile(r"^(?: {4}|\t)")


def strip_markdown_non_prose(text: str) -> str:
    """Strip HTML comments and fenced code blocks while preserving line numbers."""
    cleaned = text.lstrip("\ufeff")
    output_lines: List[str] = []

    in_fence = False
    fence_char = ""
    fence_len = 0
    in_comment = False

    for line in cleaned.splitlines():
        if in_fence:
            close_pattern = rf"^ {{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$"
            if re.match(close_pattern, line):
                in_fence = False
                fence_char = ""
                fence_len = 0
            output_lines.append("")
            continue

        if not in_comment:
            open_match = FENCE_OPEN_RE.match(line)
            if open_match:
                marker = open_match.group(1)
                info = open_match.group(2)
                # Backtick fence info strings cannot contain backticks in CommonMark
                if not (marker[0] == "`" and "`" in info):
                    in_fence = True
                    fence_char = marker[0]
                    fence_len = len(marker)
                    output_lines.append("")
                    continue

        if not in_comment and INDENTED_CODE_RE.match(line):
            output_lines.append("")
            continue

        result_parts: List[str] = []
        pos = 0
        line_len = len(line)
        while pos < line_len:
            if in_comment:
                end_idx = line.find("-->", pos)
                if end_idx == -1:
                    break
                in_comment = False
                pos = end_idx + 3
            else:
                if line[pos] == "`":
                    tick_end = pos
                    while tick_end < line_len and line[tick_end] == "`":
                        tick_end += 1
                    tick_len = tick_end - pos
                    close_match = re.search(
                        rf"(?<!`)`{{{tick_len}}}(?!`)", line[tick_end:]
                    )
                    if close_match:
                        span_end = tick_end + close_match.end()
                        result_parts.append(line[pos:span_end])
                        pos = span_end
                        continue
                    result_parts.append(line[pos:tick_end])
                    pos = tick_end
                    continue
                start_idx = line.find("<!--", pos)
                next_tick = line.find("`", pos)
                if next_tick != -1 and (start_idx == -1 or next_tick < start_idx):
                    result_parts.append(line[pos:next_tick])
                    pos = next_tick
                    continue
                if start_idx == -1:
                    result_parts.append(line[pos:])
                    break
                result_parts.append(line[pos:start_idx])
                in_comment = True
                pos = start_idx + 4

        output_lines.append("".join(result_parts))

    return "\n".join(output_lines)


def _is_valid_exempt_reason(reason: str) -> bool:
    """Return True if the `No-Issue:` reason is a meaningful non-placeholder string."""
    stripped = reason.strip()
    if not stripped:
        return False
    if PLACEHOLDER_ONLY_RE.match(stripped):
        return False
    return bool(MEANINGFUL_CHAR_RE.search(stripped))


def validate_pr_body(body: Optional[str]) -> Dict[str, Any]:
    """Validate a PR body string and return a structured result dictionary."""
    text = "" if body is None else body
    prose = strip_markdown_non_prose(text)

    issues: List[int] = []
    seen_issues: set[int] = set()
    warnings: List[str] = []
    errors: List[str] = []
    alt_keyword_hits: List[str] = []
    exempt_reasons: List[str] = []
    invalid_exempt_lines: List[int] = []

    for line_no, line in enumerate(prose.splitlines(), start=1):
        closes_match = CLOSES_LINE_RE.match(line)
        if closes_match:
            issue_num = int(closes_match.group(1))
            if issue_num not in seen_issues:
                seen_issues.add(issue_num)
                issues.append(issue_num)

            trailing = closes_match.group(2)
            extra_refs = EXTRA_ISSUE_REF_RE.findall(trailing)
            if extra_refs:
                if re.search(r"\bCloses\s+#[1-9]\d*\b", trailing, re.IGNORECASE):
                    warnings.append(
                        f"L{line_no}: 1 行に複数の `Closes #N` が記載されています。"
                        "可読性・自動検証精度のため 1 行 1 件での記載を推奨します。"
                    )
                else:
                    warnings.append(
                        f"L{line_no}: `Closes #{issue_num}` と同一行に別の Issue 参照 "
                        f"({', '.join('#' + n for n in extra_refs)}) があります。"
                        "GitHub はキーワード省略分を自動クローズしないため、1 行 1 件で `Closes #N` を列挙してください。"
                    )
            continue

        alt_match = ALT_KEYWORD_LINE_RE.match(line)
        if alt_match:
            alt_keyword_hits.append(f"L{line_no}: {alt_match.group(1)} #{alt_match.group(2)}")
            continue

        no_issue_match = NO_ISSUE_LINE_RE.match(line)
        if no_issue_match:
            reason = no_issue_match.group(1).strip()
            if _is_valid_exempt_reason(reason):
                exempt_reasons.append(reason)
            else:
                invalid_exempt_lines.append(line_no)

    if issues:
        if alt_keyword_hits:
            warnings.append(
                "代替キーワードが混在しています ("
                + ", ".join(alt_keyword_hits)
                + ")。本リポジトリでは `Closes #<Issue番号>` に統一してください。"
            )
        return {
            "status": "PASS",
            "exempt": False,
            "issues": issues,
            "exempt_reason": "",
            "warnings": warnings,
            "errors": errors,
        }

    if exempt_reasons:
        if alt_keyword_hits:
            warnings.append(
                "`No-Issue:` 免除と代替キーワードが混在しています ("
                + ", ".join(alt_keyword_hits)
                + ")。Issue をクローズする場合は `Closes #<Issue番号>` へ統一してください。"
            )
        return {
            "status": "PASS",
            "exempt": True,
            "issues": [],
            "exempt_reason": exempt_reasons[0],
            "warnings": warnings,
            "errors": errors,
        }

    if not text.lstrip("\ufeff").strip():
        errors.append(
            "PR 本文が空です。`Closes #<Issue番号>`（1 行 1 件）または "
            "免除理由 `No-Issue: <理由>` を記載してください。"
        )
    else:
        errors.append(
            "有効な `Closes #<Issue番号>` 行（コードブロック・HTML コメント外）が見つかりません。"
            "解決対象 Issue を 1 行 1 件で `Closes #<Issue番号>` と記載するか、"
            "Issue をクローズしない特別な PR の場合は `No-Issue: <理由>` を明記してください。"
        )
        if invalid_exempt_lines:
            line_list = ", ".join(f"L{n}" for n in invalid_exempt_lines)
            errors.append(
                f"`No-Issue:` の免除理由が空またはプレースホルダーのままです ({line_list})。"
                "具体的な理由を記載してください。"
            )
        if alt_keyword_hits:
            errors.append(
                "代替キーワードが検出されました ("
                + ", ".join(alt_keyword_hits)
                + ")。本リポジトリでは `Closes #<Issue番号>` に統一してください。"
            )

    return {
        "status": "FAIL",
        "exempt": False,
        "issues": [],
        "exempt_reason": "",
        "warnings": warnings,
        "errors": errors,
    }


def _read_body_from_args(args: argparse.Namespace) -> str:
    """Read PR body text according to parsed CLI options."""
    if args.body is not None:
        return args.body
    if args.env is not None:
        return os.environ.get(args.env, "")
    if args.file is not None:
        if args.file == "-":
            return sys.stdin.read()
        return Path(args.file).read_text(encoding="utf-8")
    return sys.stdin.read()


def _format_text_result(result: Dict[str, Any]) -> str:
    """Format validation result dictionary as human-readable text."""
    lines: List[str] = []
    if result["status"] == "PASS":
        if result["exempt"]:
            lines.append(f"[PASS] No-Issue 免除が有効です: {result['exempt_reason']}")
        else:
            issue_list = ", ".join(f"#{n}" for n in result["issues"])
            lines.append(f"[PASS] 有効な Closes 指定を確認しました: {issue_list}")
    else:
        lines.append("[FAIL] PR 本文の Closes #<Issue番号> チェックに失敗しました。")
        for err in result["errors"]:
            lines.append(f"  - ERROR: {err}")

    for warn in result["warnings"]:
        lines.append(f"  - WARN: {warn}")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="PR 本文に有効な `Closes #<Issue番号>` または `No-Issue: <理由>` が含まれるか検証します。"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--file", help="PR 本文ファイルパス（`-` は標準入力）")
    source.add_argument("--env", help="PR 本文を格納した環境変数名（CI 連携推奨）")
    source.add_argument("--body", help="PR 本文文字列を直接指定")
    parser.add_argument("--json", action="store_true", help="構造化 JSON 形式で出力する")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        body = _read_body_from_args(args)
    except (OSError, UnicodeDecodeError) as exc:
        err_result: Dict[str, Any] = {
            "status": "FAIL",
            "exempt": False,
            "issues": [],
            "exempt_reason": "",
            "warnings": [],
            "errors": [f"PR 本文の読み込みに失敗しました: {exc}"],
        }
        if args.json:
            print(json.dumps(err_result, ensure_ascii=False, indent=2))
        else:
            print(_format_text_result(err_result), file=sys.stderr)
        return 1

    result = validate_pr_body(body)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        stream = sys.stdout if result["status"] == "PASS" else sys.stderr
        print(_format_text_result(result), file=stream)

    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
