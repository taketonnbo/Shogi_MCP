#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Commit Message Convention Checker (core/tools/check_commit_messages.py).

Validates Semantic Commit messages (`<type>[(<scope>)]: [<emoji>] [#<issue>] <subject>`)
against settings loaded dynamically from `cldd.yml`:
  - `git.commit_types`
  - `git.require_issue_number`
  - `git.max_subject_length`
  - `project.default_branch`

Supports both Japanese and English subjects by default (`--subject-lang any`),
with optional language enforcement (`--subject-lang ja|en`).
Merge and Revert commits are automatically exempted.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from cldd_config import (  # noqa: E402
    ClddConfigError,
    DEFAULT_COMMIT_TYPES,
    load_cldd_config,
)

DEFAULT_MAX_SUBJECT_LENGTH = 100

EXEMPT_PREFIX_RE = re.compile(r"^(?:Merge\b|Revert\b)")
HEADER_PREFIX_RE = re.compile(
    r"^(?P<type>[A-Za-z]+)(?:\((?P<scope>[^()\r\n]+)\))?:(?P<sep>\s*)(?P<rest>.*)$"
)
ISSUE_NUMBER_RE = re.compile(r"#\d+")
LEADING_ISSUE_RE = re.compile(r"^(?:#\d+(?:\s*,\s*#\d+)*)\s*")
JAPANESE_CHAR_RE = re.compile(
    r"[\u3040-\u309F\u30A0-\u30FF\uFF66-\uFF9F\u4E00-\u9FFF\u3400-\u4DBF]"
)
ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
MEANINGFUL_CHAR_RE = re.compile(
    r"[A-Za-z0-9\u3040-\u309F\u30A0-\u30FF\uFF66-\uFF9F\u4E00-\u9FFF\u3400-\u4DBF]"
)


def resolve_repo_root(explicit_root: Optional[str] = None) -> Path:
    """Resolve repository root from explicit argument, git toplevel, cldd.yml, or cwd."""
    if explicit_root:
        return Path(explicit_root).resolve()

    cwd = Path.cwd().resolve()
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip().splitlines()[0].strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        pass

    for candidate in (cwd, *cwd.parents):
        if (candidate / "cldd.yml").is_file() or (candidate / ".git").exists():
            return candidate
    return cwd


def _is_emoji_or_symbol_token(token: str) -> bool:
    """Return True if token looks like a leading emoji or decorative symbol."""
    if not token:
        return False
    if ASCII_LETTER_RE.search(token) or JAPANESE_CHAR_RE.search(token):
        return False
    if token.startswith("#"):
        return False
    if any(ch.isdigit() for ch in token):
        if "\u20e3" not in token:
            return False
    return any(ord(ch) > 0x7F for ch in token)


def extract_first_message_line(text: str, strip_git_comments: bool = False) -> str:
    """Extract the first non-empty header line from a commit message."""
    cleaned = text.lstrip("\ufeff")
    for raw_line in cleaned.splitlines():
        line = raw_line.rstrip("\r\n").lstrip("\ufeff")
        if strip_git_comments and line.lstrip().startswith("#"):
            continue
        if line.strip():
            return line.strip()
    return ""


def validate_commit_message(
    message: str,
    *,
    commit_sha: str = "",
    allowed_types: Sequence[str] = DEFAULT_COMMIT_TYPES,
    require_issue: bool = True,
    strict: bool = False,
    max_subject_length: int = DEFAULT_MAX_SUBJECT_LENGTH,
    subject_lang: str = "any",
    strip_git_comments: bool = False,
) -> Dict[str, Any]:
    """Validate a single commit message and return a structured result dict."""
    allowed_tuple = tuple(t.strip() for t in allowed_types if t.strip())
    allowed_set = frozenset(allowed_tuple)
    allowed_lower = frozenset(t.lower() for t in allowed_tuple)

    header = extract_first_message_line(message, strip_git_comments=strip_git_comments)
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    result: Dict[str, Any] = {
        "sha": commit_sha,
        "header": header,
        "status": "PASS",
        "exempt": False,
        "type": "",
        "scope": "",
        "emoji": "",
        "issues": [],
        "subject": "",
        "subject_length": 0,
        "errors": errors,
        "warnings": warnings,
    }

    if not header:
        errors.append({
            "code": "EMPTY_MESSAGE",
            "message": "コミットメッセージが空です。",
        })
        result["status"] = "FAIL"
        return result

    if EXEMPT_PREFIX_RE.match(header):
        result["exempt"] = True
        result["status"] = "EXEMPT"
        return result

    match = HEADER_PREFIX_RE.match(header)
    if not match:
        errors.append({
            "code": "INVALID_FORMAT",
            "message": (
                "コミットメッセージは '<type>: [<emoji>] [#<issue>] <subject>' 形式で記述してください"
                f"（許可 Type: {', '.join(allowed_tuple)}）。"
            ),
        })
        result["status"] = "FAIL"
        return result

    raw_type = match.group("type")
    scope = (match.group("scope") or "").strip()
    sep = match.group("sep")
    rest = match.group("rest").strip()
    result["type"] = raw_type
    result["scope"] = scope

    # 1. Type check
    if raw_type not in allowed_set:
        if raw_type.lower() in allowed_lower:
            errors.append({
                "code": "UPPERCASE_TYPE",
                "message": f"Type '{raw_type}:' は小文字で '{raw_type.lower()}:' と記述してください。",
            })
        else:
            errors.append({
                "code": "INVALID_TYPE",
                "message": (
                    f"未許可の Type '{raw_type}:' です。"
                    f"許可 Type ({', '.join(allowed_tuple)}) を指定してください。"
                ),
            })

    # 2. Space after colon
    if not sep:
        errors.append({
            "code": "MISSING_SPACE_AFTER_COLON",
            "message": "Type のコロン ':' の直後に半角スペースを入れてください。",
        })

    # 3. Optional emoji, issue numbers, and subject
    remaining = rest
    if remaining:
        parts = remaining.split(None, 1)
        if _is_emoji_or_symbol_token(parts[0]):
            result["emoji"] = parts[0]
            remaining = parts[1].strip() if len(parts) > 1 else ""

    issues = ISSUE_NUMBER_RE.findall(rest)
    result["issues"] = issues

    subject = LEADING_ISSUE_RE.sub("", remaining).strip()
    result["subject"] = subject
    result["subject_length"] = len(subject)

    # 4. Subject validation (Japanese & English aware)
    if not subject:
        errors.append({
            "code": "EMPTY_SUBJECT",
            "message": "Subject（変更内容の説明）が空です。具体的に記述してください。",
        })
    elif not MEANINGFUL_CHAR_RE.search(subject):
        errors.append({
            "code": "INVALID_SUBJECT",
            "message": f"Subject '{subject}' に有効な説明テキストが含まれていません。",
        })
    else:
        has_japanese = bool(JAPANESE_CHAR_RE.search(subject))
        has_ascii_alpha = bool(ASCII_LETTER_RE.search(subject))
        if subject_lang == "ja" and not has_japanese and has_ascii_alpha:
            errors.append({
                "code": "NON_JAPANESE_SUBJECT",
                "message": f"Subject '{subject}' が英語のみで記述されています。日本語で記述してください。",
            })
        elif subject_lang == "en" and not has_ascii_alpha:
            errors.append({
                "code": "NON_ENGLISH_SUBJECT",
                "message": f"Subject '{subject}' に英語記述が含まれていません。英語で記述してください。",
            })

        if max_subject_length > 0 and len(subject) > max_subject_length:
            warnings.append({
                "code": "SUBJECT_TOO_LONG",
                "message": (
                    f"Subject が {len(subject)} 文字あり、上限 ({max_subject_length} 文字) を超過しています。"
                ),
            })

    # 5. Issue number check
    if not issues:
        issue_entry = {
            "code": "MISSING_ISSUE_NUMBER",
            "message": "Issue 番号 (#<番号>) が記載されていません。",
        }
        if require_issue:
            errors.append(issue_entry)
        else:
            warnings.append(issue_entry)

    if strict and warnings:
        errors.extend(warnings)
        result["warnings"] = []

    result["status"] = "FAIL" if errors else ("WARN" if result["warnings"] else "PASS")
    return result


def run_git(args: Sequence[str], repo_root: Path) -> Tuple[int, str, str]:
    """Run git command safely with UTF-8 output."""
    cmd = ["git", "-c", "core.quotepath=false", *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def resolve_base_ref(
    base_ref: str,
    repo_root: Path,
    *,
    prefer_origin_base: bool = False,
) -> Optional[str]:
    """Resolve local or origin/<base> commit reference."""
    trimmed = base_ref.strip()
    if not trimmed:
        return None
    if trimmed.startswith("refs/remotes/origin/"):
        normalized = "origin/" + trimmed[len("refs/remotes/origin/"):]
    elif trimmed.startswith("refs/heads/"):
        normalized = trimmed[len("refs/heads/"):]
    else:
        normalized = trimmed

    candidates: List[str] = []
    if prefer_origin_base and not normalized.startswith("origin/"):
        candidates.append(f"origin/{normalized}")
        candidates.append(normalized)
    else:
        candidates.append(normalized)
        if not normalized.startswith("origin/"):
            candidates.append(f"origin/{normalized}")

    for cand in candidates:
        rc, out, _ = run_git(["rev-parse", "--verify", "--quiet", f"{cand}^{{commit}}"], repo_root)
        if rc == 0 and out.strip():
            return cand
    return None


def get_commits_in_range(
    base_ref: str, repo_root: Path
) -> Tuple[bool, List[Tuple[str, str]], str]:
    """Return (ok, [(sha, subject), ...], err) for `base_ref..HEAD`."""
    rc, out, err = run_git(
        ["log", "--format=%H%x1f%s%x1e", f"{base_ref}..HEAD"],
        repo_root,
    )
    if rc != 0:
        return False, [], err.strip() or f"git log {base_ref}..HEAD に失敗しました (exit={rc})"

    commits: List[Tuple[str, str]] = []
    for record in out.split("\x1e"):
        rec = record.strip("\r\n")
        if not rec or "\x1f" not in rec:
            continue
        sha, subject = rec.split("\x1f", 1)
        commits.append((sha.strip(), subject.strip()))
    return True, commits, ""


def build_report(
    mode: str,
    results: List[Dict[str, Any]],
    *,
    base_ref: str = "",
    resolved_base_ref: str = "",
    strict: bool = False,
    require_issue: bool = True,
    max_subject_length: int = DEFAULT_MAX_SUBJECT_LENGTH,
    allowed_types: Sequence[str] = DEFAULT_COMMIT_TYPES,
    error_message: str = "",
) -> Dict[str, Any]:
    """Build structured summary report."""
    error_count = sum(len(r["errors"]) for r in results)
    warning_count = sum(len(r["warnings"]) for r in results)
    failed_commits = sum(1 for r in results if r["status"] == "FAIL")
    exempt_count = sum(1 for r in results if r["exempt"])
    passed = (not error_message) and (failed_commits == 0)

    return {
        "mode": mode,
        "base_ref": base_ref,
        "resolved_base_ref": resolved_base_ref,
        "strict": strict,
        "require_issue": require_issue,
        "max_subject_length": max_subject_length,
        "allowed_types": list(allowed_types),
        "passed": passed,
        "checked_count": len(results),
        "exempt_count": exempt_count,
        "failed_count": failed_commits,
        "error_count": error_count,
        "warning_count": warning_count,
        "error_message": error_message,
        "results": results,
    }


def format_text_report(report: Dict[str, Any]) -> str:
    """Format human-readable report."""
    lines: List[str] = []
    if report["error_message"]:
        lines.append(f"[FAIL] {report['error_message']}")
        return "\n".join(lines)

    if report["mode"] == "base":
        lines.append(
            f"コミットメッセージ規約チェック (範囲: {report['resolved_base_ref']}..HEAD, "
            f"対象: {report['checked_count']}件, 免除: {report['exempt_count']}件)"
        )
    else:
        lines.append(f"コミットメッセージ規約チェック (モード: {report['mode']})")

    if report["checked_count"] == 0:
        lines.append("  [PASS] 検証対象コミットは 0 件です。")
        return "\n".join(lines)

    for item in report["results"]:
        sha_prefix = f"{item['sha'][:7]} " if item["sha"] else ""
        status = item["status"]
        lines.append(f"  [{status}] {sha_prefix}{item['header']}")
        for err in item["errors"]:
            lines.append(f"    - [ERROR:{err['code']}] {err['message']}")
        for warn in item["warnings"]:
            lines.append(f"    - [WARN:{warn['code']}] {warn['message']}")

    summary_tag = "PASS" if report["passed"] else "FAIL"
    lines.append(
        f"最終判定: {summary_tag} (エラー: {report['error_count']}件, 警告: {report['warning_count']}件)"
    )
    return "\n".join(lines)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="cldd.yml の規約に準拠したコミットメッセージ自動チェッカー"
    )
    mode_group = parser.add_mutually_exclusive_group(required=False)
    mode_group.add_argument(
        "--base",
        default=None,
        help="比較ベースブランチまたはコミット SHA (base..HEAD の全コミットを検証。省略時は cldd.yml の project.default_branch)",
    )
    mode_group.add_argument(
        "--message",
        default=None,
        help="単体コミットメッセージ文字列を検証する",
    )
    mode_group.add_argument(
        "--file",
        default=None,
        help="コミットメッセージファイルを読み込んで検証する (commit-msg フック相当)",
    )
    parser.add_argument(
        "--prefer-origin-base",
        action="store_true",
        help="--base 解決時にローカルブランチより origin/<base> を優先する",
    )
    issue_group = parser.add_mutually_exclusive_group()
    issue_group.add_argument(
        "--require-issue",
        dest="require_issue",
        action="store_true",
        default=None,
        help="Issue 番号 (#<番号>) 欠落をエラー扱いにする (cldd.yml を上書き)",
    )
    issue_group.add_argument(
        "--no-require-issue",
        dest="require_issue",
        action="store_false",
        default=None,
        help="Issue 番号 (#<番号>) 欠落を警告扱いに緩和する (cldd.yml を上書き)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="警告もエラー扱いに昇格する厳格モード",
    )
    parser.add_argument(
        "--max-subject-length",
        type=int,
        default=None,
        help="Subject 最大文字数の警告しきい値 (既定: cldd.yml の git.max_subject_length)",
    )
    parser.add_argument(
        "--commit-types",
        nargs="+",
        default=None,
        help="許可するコミット Type 一覧を上書き指定する (既定: cldd.yml の git.commit_types)",
    )
    parser.add_argument(
        "--subject-lang",
        choices=("any", "ja", "en"),
        default="any",
        help="Subject の言語制約 (any: 日英双方許可 [既定], ja: 日本語必須, en: 英語必須)",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="対象 Git リポジトリルートパス (省略時は自動解決)",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="cldd.yml のパスを明示指定する",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="検証結果を JSON 形式で出力する",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    repo_root = resolve_repo_root(args.repo_root)

    try:
        cfg = load_cldd_config(repo_root, config_path=args.config)
    except ClddConfigError as exc:
        report = build_report("config", [], error_message=str(exc))
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_text_report(report))
        return 1

    git_cfg = cfg["git"]
    allowed_types = (
        list(args.commit_types)
        if args.commit_types is not None
        else list(git_cfg["commit_types"])
    )
    require_issue = (
        bool(args.require_issue)
        if args.require_issue is not None
        else bool(git_cfg["require_issue_number"])
    )
    max_subject_length = (
        int(args.max_subject_length)
        if args.max_subject_length is not None
        else int(git_cfg["max_subject_length"])
    )
    default_branch = cfg["project"]["default_branch"]

    if args.message is not None:
        res = validate_commit_message(
            args.message,
            allowed_types=allowed_types,
            require_issue=require_issue,
            strict=args.strict,
            max_subject_length=max_subject_length,
            subject_lang=args.subject_lang,
        )
        report = build_report(
            "message",
            [res],
            strict=args.strict,
            require_issue=require_issue,
            max_subject_length=max_subject_length,
            allowed_types=allowed_types,
        )
    elif args.file is not None:
        msg_path = Path(args.file)
        if not msg_path.is_file():
            report = build_report(
                "file",
                [],
                strict=args.strict,
                require_issue=require_issue,
                max_subject_length=max_subject_length,
                allowed_types=allowed_types,
                error_message=f"指定されたメッセージファイルが見つかりません: {args.file}",
            )
        else:
            content = msg_path.read_text(encoding="utf-8-sig", errors="replace")
            res = validate_commit_message(
                content,
                allowed_types=allowed_types,
                require_issue=require_issue,
                strict=args.strict,
                max_subject_length=max_subject_length,
                subject_lang=args.subject_lang,
                strip_git_comments=True,
            )
            report = build_report(
                "file",
                [res],
                strict=args.strict,
                require_issue=require_issue,
                max_subject_length=max_subject_length,
                allowed_types=allowed_types,
            )
    else:
        effective_base = args.base if args.base is not None else default_branch
        resolved = resolve_base_ref(
            effective_base,
            repo_root,
            prefer_origin_base=args.prefer_origin_base,
        )
        if not resolved:
            report = build_report(
                "base",
                [],
                base_ref=effective_base,
                strict=args.strict,
                require_issue=require_issue,
                max_subject_length=max_subject_length,
                allowed_types=allowed_types,
                error_message=f"比較ベース参照 '{effective_base}' を解決できませんでした。",
            )
        else:
            ok, commits, err = get_commits_in_range(resolved, repo_root)
            if not ok:
                report = build_report(
                    "base",
                    [],
                    base_ref=effective_base,
                    resolved_base_ref=resolved,
                    strict=args.strict,
                    require_issue=require_issue,
                    max_subject_length=max_subject_length,
                    allowed_types=allowed_types,
                    error_message=err,
                )
            else:
                results = [
                    validate_commit_message(
                        subject,
                        commit_sha=sha,
                        allowed_types=allowed_types,
                        require_issue=require_issue,
                        strict=args.strict,
                        max_subject_length=max_subject_length,
                        subject_lang=args.subject_lang,
                    )
                    for sha, subject in commits
                ]
                report = build_report(
                    "base",
                    results,
                    base_ref=effective_base,
                    resolved_base_ref=resolved,
                    strict=args.strict,
                    require_issue=require_issue,
                    max_subject_length=max_subject_length,
                    allowed_types=allowed_types,
                )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text_report(report))

    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
