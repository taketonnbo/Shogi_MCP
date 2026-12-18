#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Canon Requirement Traceability & Project Loop Tracker (core/tools/project_tracker.py).

Scans finalized Canon specifications under `spec.canon_dir` (configured in `cldd.yml`)
for all 3-digit requirement IDs (`CN-<AREA>-NNN` / `CN-<AREA>-INV-NNN`), correlates them
with live GitHub Issue / Epic / PR states (via `gh`, skipped in `--offline` mode) and
collation verdicts (`Matched` / `Missing` / `Diverged` / `Extra`), persists progress to
`<git.log_dir>/project_loop_state.json`, and recommends prioritized next actions for the
top-level `run-project-loop` skill.

Requires only the Python 3.9+ standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from check_canon_guard import (  # noqa: E402
    extract_requirement_id_candidates,
    iter_non_code_lines,
    normalize_path,
    resolve_repo_root,
)
from cldd_config import (  # noqa: E402
    ClddConfigError,
    DEFAULT_REQUIREMENT_ID_PATTERN,
    load_cldd_config,
)

SCHEMA_VERSION = 1

VALID_REQUIREMENT_STATUSES: Tuple[str, ...] = (
    "unplanned",
    "planned",
    "in_progress",
    "implemented",
    "verified",
    "blocked",
)

VALID_COLLATION_VERDICTS: Tuple[str, ...] = (
    "Matched",
    "Missing",
    "Diverged",
    "Extra",
)

_VERDICT_ALIASES: Dict[str, str] = {
    "matched": "Matched",
    "match": "Matched",
    "一致": "Matched",
    "一致 (match)": "Matched",
    "一致(match)": "Matched",
    "missing": "Missing",
    "未実装": "Missing",
    "未実装 (missing)": "Missing",
    "未実装(missing)": "Missing",
    "diverged": "Diverged",
    "divergence": "Diverged",
    "乖離": "Diverged",
    "乖離 (divergence)": "Diverged",
    "乖離(divergence)": "Diverged",
    "extra": "Extra",
    "undocumented": "Extra",
    "undocumented in canon": "Extra",
    "未定義挙動": "Extra",
    "未定義挙動 (undocumented in canon)": "Extra",
    "未定義挙動(undocumented in canon)": "Extra",
}

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_PR_CLOSES_ISSUE_RE = re.compile(
    r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s*#(\d+)",
    re.IGNORECASE,
)
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")
_OPTIONAL_ISSUE_LABELS: Set[str] = {"needs-triage", "wontfix", "要確認"}
_GH_LIST_LIMIT = 500


class ProjectTrackerError(ValueError):
    """Raised on invalid state files, collation payloads, paths, or arguments."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp string and normalize it to UTC (Python 3.9+ compatible)."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _tool_rel_prefix(repo_root: Path) -> str:
    """Compute POSIX relative path from repo_root to tools directory for command hints."""
    try:
        return _TOOLS_DIR.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return ".cldd/tools"


def _extract_area_from_id(req_id: str) -> str:
    """Extract area code from a requirement ID (e.g. CN-AUTH-001 -> AUTH)."""
    parts = req_id.split("-")
    if len(parts) >= 3 and parts[1]:
        return parts[1].upper()
    return "GENERAL"


def _infer_requirement_kind(req_id: str) -> str:
    """Return 'invariant' if ID contains '-INV-', else 'requirement'."""
    return "invariant" if "-INV-" in req_id.upper() else "requirement"


def _strip_fenced_code_blocks(text: str) -> str:
    """Remove fenced code blocks while preserving inline code spans."""
    lines: List[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines():
        m_fence = _FENCE_RE.match(line)
        if m_fence:
            seq = m_fence.group(1)
            rest = m_fence.group(2)
            if not in_fence:
                if seq[0] == "`" and "`" in rest:
                    pass
                else:
                    in_fence = True
                    fence_char = seq[0]
                    fence_len = len(seq)
                    continue
            elif seq[0] == fence_char and len(seq) >= fence_len and rest.strip() == "":
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
        if not in_fence:
            lines.append(line)
    return "\n".join(lines)


def _extract_title_from_line(raw_line: str, req_id: str) -> str:
    """Extract a clean human-readable title/summary from the Canon line containing `req_id`."""
    stripped = raw_line.strip()
    if not stripped:
        return ""

    # Markdown table row: | CN-AUTH-001 | Title | ... |
    if stripped.startswith("|") and stripped.count("|") >= 2:
        inner = stripped.strip("|")
        cells = [c.strip() for c in inner.split("|")]
        id_idx = -1
        for idx, cell in enumerate(cells):
            if req_id in cell:
                id_idx = idx
                break
        if id_idx >= 0:
            # Prefer text remaining in the same cell after removing ID, else next non-empty cell
            same_cell = re.sub(
                rf"\[?{re.escape(req_id)}\]?", "", cells[id_idx], count=1
            ).strip(" *_`-:：")
            if same_cell:
                return _clean_markdown_title(same_cell)
            for candidate in cells[id_idx + 1 :]:
                cleaned = _clean_markdown_title(candidate)
                if cleaned and cleaned != "-":
                    return cleaned
        return ""

    # Remove leading heading / list / checkbox markers
    text = re.sub(r"^\s*(?:#{1,6}\s+|[-*+]\s+(?:\[[ xX]\]\s+)?|\d+\.\s+)", "", stripped)
    # Remove the requirement ID token (with optional surrounding emphasis/brackets)
    text = re.sub(
        rf"(?:\*\*|__)?\s*\[?{re.escape(req_id)}\]?\s*(?:\*\*|__)?",
        "",
        text,
        count=1,
    )
    return _clean_markdown_title(text)


def _clean_markdown_title(text: str) -> str:
    cleaned = text.strip()
    # Unwrap inline code ticks while retaining code identifier text
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    # Remove paired emphasis markers
    cleaned = cleaned.replace("**", "").replace("__", "")
    # Trim leading separators left after stripping ID
    cleaned = cleaned.lstrip(" \t:：-—–|・")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def resolve_safe_state_path(
    repo_root: Path,
    log_dir: str,
    explicit_state_file: Optional[str] = None,
) -> Path:
    """Resolve state file path and verify it stays strictly within `repo_root`."""
    root_resolved = repo_root.resolve()
    if explicit_state_file is not None:
        raw = explicit_state_file.strip()
        if not raw:
            raise ProjectTrackerError("--state-file に空のパスは指定できません。")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = root_resolved / candidate
        resolved = candidate.resolve()
        label = f"--state-file ({explicit_state_file})"
    else:
        norm_log_dir = normalize_path(log_dir)
        if not norm_log_dir:
            raise ProjectTrackerError("cldd.yml の git.log_dir が空です。")
        raw_log_path = Path(norm_log_dir)
        if raw_log_path.is_absolute():
            raise ProjectTrackerError(
                f"git.log_dir に絶対パスは使用できません: {log_dir}"
            )
        resolved = (root_resolved / raw_log_path / "project_loop_state.json").resolve()
        label = f"git.log_dir ({log_dir})"

    try:
        rel = resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ProjectTrackerError(
            f"パストラバーサルを検知しました: {label} はリポジトリルート配下である必要があります。"
        ) from exc

    if str(rel) in ("", "."):
        raise ProjectTrackerError(
            f"状態ファイルパスにリポジトリルート自体は指定できません: {label}"
        )
    if resolved.exists() and resolved.is_dir():
        raise ProjectTrackerError(
            f"状態ファイルパスがディレクトリを指しています: {resolved}"
        )
    return resolved


def scan_canon_requirements(
    repo_root: Path,
    *,
    canon_dir: str,
    canon_subdirs: Sequence[str],
    requirement_id_pattern: str = DEFAULT_REQUIREMENT_ID_PATTERN,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Scan finalized Canon Markdown files and extract all unique requirement definitions."""
    root = repo_root.resolve()
    canon_norm = normalize_path(canon_dir)
    canon_root = (root / canon_norm).resolve()
    try:
        canon_root.relative_to(root)
    except ValueError as exc:
        raise ProjectTrackerError(
            f"パストラバーサルを検知しました: spec.canon_dir ({canon_dir}) はリポジトリルート配下である必要があります。"
        ) from exc
    allowed_subdirs = tuple(normalize_path(s) for s in canon_subdirs if normalize_path(s))
    warnings: List[str] = []

    try:
        strict_id_re = re.compile(requirement_id_pattern)
    except re.error as exc:
        raise ProjectTrackerError(
            f"不正な spec.requirement_id_pattern です: {exc}"
        ) from exc

    if not canon_root.is_dir():
        warnings.append(f"原典ディレクトリ '{canon_norm}' が存在しません。")
        return [], warnings

    md_files_unsorted: List[Path] = []
    for candidate_path in canon_root.rglob("*"):
        if candidate_path.suffix.lower() != ".md":
            continue
        if not candidate_path.is_file():
            if candidate_path.is_symlink():
                warnings.append(
                    f"リンク切れシンボリックリンクをスキップしました: {candidate_path}"
                )
            continue
        resolved_path = candidate_path.resolve()
        try:
            resolved_path.relative_to(canon_root)
            resolved_path.relative_to(root)
        except ValueError:
            try:
                rel_link = candidate_path.relative_to(root).as_posix()
            except ValueError:
                rel_link = str(candidate_path)
            warnings.append(
                f"原典ディレクトリ外を指すシンボリックリンクをスキップしました: {rel_link}"
            )
            continue
        md_files_unsorted.append(resolved_path)

    md_files = sorted(
        md_files_unsorted,
        key=lambda p: p.relative_to(root).as_posix(),
    )

    seen: Dict[str, Dict[str, Any]] = {}
    ordered_ids: List[str] = []

    for md_path in md_files:
        rel_file = md_path.relative_to(root).as_posix()
        rel_under_canon = md_path.relative_to(canon_root).as_posix()
        parts = rel_under_canon.split("/")

        # Skip index.md at canon root (navigation table, not requirement definitions)
        if len(parts) == 1 and parts[0].lower() == "index.md":
            continue

        subdir = parts[0] if len(parts) > 1 else ""
        if len(parts) == 1:
            warnings.append(
                f"原典ルート直下に index.md 以外のファイルがあります: {rel_file}"
            )
        elif allowed_subdirs and subdir not in allowed_subdirs:
            warnings.append(
                f"spec.canon_subdirs 外のファイルが原典配下に存在します: {rel_file}"
            )

        text = md_path.read_text(encoding="utf-8-sig", errors="replace")
        raw_lines = text.splitlines()
        for lineno, cleaned_line in iter_non_code_lines(text):
            candidates = extract_requirement_id_candidates(
                cleaned_line, requirement_id_pattern
            )
            if not candidates:
                continue
            raw_line = raw_lines[lineno - 1] if 1 <= lineno <= len(raw_lines) else cleaned_line
            for candidate_id in candidates:
                if not strict_id_re.match(candidate_id):
                    continue
                if candidate_id in seen:
                    first = seen[candidate_id]
                    warnings.append(
                        f"原典内で要件 ID '{candidate_id}' が重複しています "
                        f"({rel_file}:{lineno} / 初出: {first['file']}:{first['line']})。"
                    )
                    continue
                title = _extract_title_from_line(raw_line, candidate_id)
                if not title and lineno < len(raw_lines):
                    # Fallback: use the immediate indented detail bullet if title was omitted
                    next_raw = raw_lines[lineno].strip()
                    if next_raw.startswith(("-", "*")) and not extract_requirement_id_candidates(
                        next_raw, requirement_id_pattern
                    ):
                        title = _clean_markdown_title(
                            re.sub(r"^[-*+]\s+", "", next_raw)
                        )
                entry = {
                    "id": candidate_id,
                    "area": _extract_area_from_id(candidate_id),
                    "kind": _infer_requirement_kind(candidate_id),
                    "title": title,
                    "file": rel_file,
                    "line": lineno,
                    "subdir": subdir,
                }
                seen[candidate_id] = entry
                ordered_ids.append(candidate_id)

    return [seen[rid] for rid in ordered_ids], warnings


def extract_ids_from_github_text(
    text: str,
    requirement_id_pattern: str = DEFAULT_REQUIREMENT_ID_PATTERN,
) -> List[str]:
    """Extract valid requirement IDs from GitHub Issue/PR text (ignoring fenced code blocks)."""
    if not text:
        return []
    strict_id_re = re.compile(requirement_id_pattern)
    stripped = _strip_fenced_code_blocks(text)
    found: List[str] = []
    seen: Set[str] = set()
    for line in stripped.splitlines():
        # Strip inline backticks so `CN-AUTH-001` references in Issue/PR bodies are captured
        unquoted = line.replace("`", " ")
        for candidate in extract_requirement_id_candidates(
            unquoted, requirement_id_pattern
        ):
            if strict_id_re.match(candidate) and candidate not in seen:
                seen.add(candidate)
                found.append(candidate)
    return found


def run_command(
    cmd: Sequence[str],
    timeout: int = 30,
    cwd: Optional[Path] = None,
) -> Tuple[int, str, str]:
    """Run external command safely with UTF-8 output."""
    run_cwd = str((cwd or Path.cwd()).resolve())
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=run_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"コマンドがタイムアウトしました ({timeout}s): {' '.join(cmd)}"
    except FileNotFoundError:
        return 127, "", f"コマンドが見つかりません: {cmd[0]}"
    except OSError as exc:
        return 1, "", f"コマンド起動に失敗しました: {exc}"


def _extract_label_names(raw_labels: Any) -> List[str]:
    names: List[str] = []
    if not isinstance(raw_labels, list):
        return names
    for item in raw_labels:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            names.append(item["name"])
        elif isinstance(item, str):
            names.append(item)
    return names


def _is_epic_issue(issue: Dict[str, Any], epic_label: str) -> bool:
    labels = _extract_label_names(issue.get("labels"))
    if any(lbl.lower() == epic_label.lower() for lbl in labels):
        return True
    title = str(issue.get("title") or "").strip()
    return title.lower().startswith("[epic]")


def _is_optional_issue(issue: Dict[str, Any]) -> bool:
    labels = {lbl.lower() for lbl in _extract_label_names(issue.get("labels"))}
    return bool(labels & _OPTIONAL_ISSUE_LABELS)


def sync_github_live(
    *,
    repo: Optional[str],
    timeout: int,
    cwd: Path,
    requirement_id_pattern: str,
    epic_label: str = "epic",
) -> Tuple[Dict[str, Any], List[str]]:
    """Fetch GitHub Issues and PRs via `gh` and map requirement IDs safely."""
    warnings: List[str] = []
    if repo is not None:
        cleaned_repo = repo.strip()
        if not _REPO_SLUG_RE.fullmatch(cleaned_repo):
            raise ProjectTrackerError(
                f"不正な --repo 形式です (owner/name 形式で指定してください): {repo}"
            )
        repo = cleaned_repo

    issue_cmd = [
        "gh",
        "issue",
        "list",
        "--state",
        "all",
        "--limit",
        str(_GH_LIST_LIMIT),
        "--json",
        "number,title,body,state,url,labels",
    ]
    pr_cmd = [
        "gh",
        "pr",
        "list",
        "--state",
        "all",
        "--limit",
        str(_GH_LIST_LIMIT),
        "--json",
        "number,title,body,state,isDraft,headRefName,baseRefName,url,mergedAt",
    ]
    if repo:
        issue_cmd.extend(["--repo", repo])
        pr_cmd.extend(["--repo", repo])

    rc_i, out_i, err_i = run_command(issue_cmd, timeout=timeout, cwd=cwd)
    if rc_i != 0:
        msg = err_i.strip() or out_i.strip() or f"exit={rc_i}"
        warnings.append(f"GitHub Issue 一覧の取得に失敗しました（ローカル状態で継続）: {msg}")
        return (
            {
                "synced": False,
                "synced_at": None,
                "offline": False,
                "error": msg,
                "issues": {},
                "prs": {},
                "open_required_issues": [],
            },
            warnings,
        )

    rc_p, out_p, err_p = run_command(pr_cmd, timeout=timeout, cwd=cwd)
    if rc_p != 0:
        msg = err_p.strip() or out_p.strip() or f"exit={rc_p}"
        warnings.append(f"GitHub PR 一覧の取得に失敗しました（ローカル状態で継続）: {msg}")
        return (
            {
                "synced": False,
                "synced_at": None,
                "offline": False,
                "error": msg,
                "issues": {},
                "prs": {},
                "open_required_issues": [],
            },
            warnings,
        )

    try:
        raw_issues = json.loads(out_i) if out_i.strip() else []
        raw_prs = json.loads(out_p) if out_p.strip() else []
    except json.JSONDecodeError as exc:
        msg = f"gh 出力の JSON 解析に失敗しました: {exc}"
        warnings.append(msg)
        return (
            {
                "synced": False,
                "synced_at": None,
                "offline": False,
                "error": msg,
                "issues": {},
                "prs": {},
                "open_required_issues": [],
            },
            warnings,
        )

    if not isinstance(raw_issues, list) or not isinstance(raw_prs, list):
        msg = "gh 出力が配列形式ではありません。"
        warnings.append(msg)
        return (
            {
                "synced": False,
                "synced_at": None,
                "offline": False,
                "error": msg,
                "issues": {},
                "prs": {},
                "open_required_issues": [],
            },
            warnings,
        )

    if len(raw_issues) >= _GH_LIST_LIMIT:
        warnings.append(
            f"GitHub Issue 一覧が取得上限 ({_GH_LIST_LIMIT} 件) に達しました。一部 Issue が切り詰められている可能性があります。"
        )
    if len(raw_prs) >= _GH_LIST_LIMIT:
        warnings.append(
            f"GitHub PR 一覧が取得上限 ({_GH_LIST_LIMIT} 件) に達しました。一部 PR が切り詰められている可能性があります。"
        )

    issues_map: Dict[str, Dict[str, Any]] = {}
    issue_req_ids: Dict[int, List[str]] = {}
    open_required_issues: List[int] = []

    for item in raw_issues:
        if not isinstance(item, dict) or not isinstance(item.get("number"), int):
            continue
        num = item["number"]
        title = str(item.get("title") or "")
        body = str(item.get("body") or "")
        state = str(item.get("state") or "OPEN").upper()
        labels = _extract_label_names(item.get("labels"))
        is_epic = _is_epic_issue(item, epic_label)
        req_ids = extract_ids_from_github_text(
            f"{title}\n{body}", requirement_id_pattern
        )
        issue_req_ids[num] = req_ids
        issues_map[str(num)] = {
            "number": num,
            "title": title,
            "state": state,
            "url": str(item.get("url") or ""),
            "labels": labels,
            "is_epic": is_epic,
            "requirement_ids": req_ids,
        }
        if state == "OPEN" and not _is_optional_issue(item):
            open_required_issues.append(num)

    open_required_issues.sort()

    prs_map: Dict[str, Dict[str, Any]] = {}
    for item in raw_prs:
        if not isinstance(item, dict) or not isinstance(item.get("number"), int):
            continue
        num = item["number"]
        title = str(item.get("title") or "")
        body = str(item.get("body") or "")
        raw_state = str(item.get("state") or "OPEN").upper()
        merged_at = item.get("mergedAt")
        state = "MERGED" if (raw_state == "MERGED" or bool(merged_at)) else raw_state
        linked_issues: List[int] = []
        body_without_fences = _strip_fenced_code_blocks(body)
        for m in _PR_CLOSES_ISSUE_RE.finditer(body_without_fences):
            inum = int(m.group(1))
            if inum not in linked_issues:
                linked_issues.append(inum)

        req_ids = extract_ids_from_github_text(
            f"{title}\n{body}", requirement_id_pattern
        )
        for inum in linked_issues:
            for rid in issue_req_ids.get(inum, []):
                if rid not in req_ids:
                    req_ids.append(rid)

        prs_map[str(num)] = {
            "number": num,
            "title": title,
            "state": state,
            "is_draft": bool(item.get("isDraft", False)),
            "head_branch": str(item.get("headRefName") or ""),
            "base_branch": str(item.get("baseRefName") or ""),
            "url": str(item.get("url") or ""),
            "merged_at": merged_at,
            "linked_issues": linked_issues,
            "requirement_ids": req_ids,
        }

    return (
        {
            "synced": True,
            "synced_at": _now_iso(),
            "offline": False,
            "error": "",
            "issues": issues_map,
            "prs": prs_map,
            "open_required_issues": open_required_issues,
        },
        warnings,
    )


def normalize_collation_verdict(raw_verdict: Any) -> str:
    """Normalize a collation verdict string to Matched/Missing/Diverged/Extra."""
    if not isinstance(raw_verdict, str) or not raw_verdict.strip():
        raise ProjectTrackerError(
            f"校合 verdict は空でない文字列である必要があります: {raw_verdict!r}"
        )
    key = raw_verdict.strip().lower()
    if key in _VERDICT_ALIASES:
        return _VERDICT_ALIASES[key]
    raise ProjectTrackerError(
        f"未対応の校合 verdict です: {raw_verdict!r} "
        f"(許可値: {', '.join(VALID_COLLATION_VERDICTS)})"
    )


def load_collation_payload(json_path: Path) -> Dict[str, Any]:
    """Load and validate a collation result JSON file."""
    if not json_path.is_file():
        raise ProjectTrackerError(f"校合結果ファイルが見つかりません: {json_path}")
    try:
        raw_text = json_path.read_text(encoding="utf-8-sig")
        raw_data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectTrackerError(
            f"校合結果 JSON の読み込みに失敗しました ({json_path}): {exc}"
        ) from exc

    if not isinstance(raw_data, dict):
        raise ProjectTrackerError(
            f"校合結果 JSON のルートはオブジェクトである必要があります (got {type(raw_data).__name__})。"
        )

    source = str(raw_data.get("source") or json_path.name)
    recorded_at = str(raw_data.get("recorded_at") or _now_iso())

    records: Dict[str, Dict[str, Any]] = {}
    extras: List[Dict[str, Any]] = []
    resolved_extra_ids: List[str] = []

    if "resolved_extra_ids" in raw_data:
        raw_resolved = raw_data["resolved_extra_ids"]
        if not isinstance(raw_resolved, list) or not all(
            isinstance(x, str) and x.strip() for x in raw_resolved
        ):
            raise ProjectTrackerError(
                "'resolved_extra_ids' は非空文字列の配列である必要があります。"
            )
        resolved_extra_ids = [x.strip() for x in raw_resolved]

    has_structured_keys = any(
        k in raw_data for k in ("results", "extra", "extra_findings")
    )

    if has_structured_keys:
        raw_results = raw_data.get("results", [])
        if not isinstance(raw_results, list):
            raise ProjectTrackerError("'results' は配列である必要があります。")
        for idx, item in enumerate(raw_results):
            if not isinstance(item, dict):
                raise ProjectTrackerError(
                    f"'results[{idx}]' はオブジェクトである必要があります。"
                )
            req_id = item.get("id")
            if not isinstance(req_id, str) or not req_id.strip():
                raise ProjectTrackerError(
                    f"'results[{idx}].id' は非空文字列である必要があります。"
                )
            req_id = req_id.strip()
            verdict = normalize_collation_verdict(item.get("verdict"))
            detail = str(item.get("detail") or "")
            entry_source = str(item.get("source") or source)
            entry_time = str(item.get("recorded_at") or recorded_at)
            if verdict == "Extra":
                extras.append(
                    {
                        "id": req_id,
                        "area": str(item.get("area") or "GENERAL").upper(),
                        "title": str(item.get("title") or ""),
                        "verdict": "Extra",
                        "detail": detail,
                        "source": entry_source,
                        "recorded_at": entry_time,
                    }
                )
            else:
                records[req_id] = {
                    "verdict": verdict,
                    "detail": detail,
                    "source": entry_source,
                    "recorded_at": entry_time,
                }

        for extra_key in ("extra", "extra_findings"):
            if extra_key not in raw_data:
                continue
            raw_extra = raw_data[extra_key]
            if not isinstance(raw_extra, list):
                raise ProjectTrackerError(f"'{extra_key}' は配列である必要があります。")
            for idx, item in enumerate(raw_extra):
                if not isinstance(item, dict):
                    raise ProjectTrackerError(
                        f"'{extra_key}[{idx}]' はオブジェクトである必要があります。"
                    )
                eid = item.get("id")
                if not isinstance(eid, str) or not eid.strip():
                    raise ProjectTrackerError(
                        f"'{extra_key}[{idx}].id' は非空文字列である必要があります。"
                    )
                extras.append(
                    {
                        "id": eid.strip(),
                        "area": str(item.get("area") or "GENERAL").upper(),
                        "title": str(item.get("title") or ""),
                        "verdict": "Extra",
                        "detail": str(item.get("detail") or ""),
                        "source": str(item.get("source") or source),
                        "recorded_at": str(item.get("recorded_at") or recorded_at),
                    }
                )
    else:
        # Shorthand map form: {"CN-AUTH-001": "Matched", "CN-AUTH-002": {"verdict": "Missing", ...}}
        meta_keys = {"source", "recorded_at", "resolved_extra_ids"}
        entries = [(k, v) for k, v in raw_data.items() if k not in meta_keys]
        if not entries and not resolved_extra_ids:
            raise ProjectTrackerError("校合結果が空です。'results' または要件 ID マップを指定してください。")
        for req_id, val in entries:
            if not isinstance(req_id, str) or not req_id.strip():
                raise ProjectTrackerError("要件 ID キーは非空文字列である必要があります。")
            rid = req_id.strip()
            if isinstance(val, str):
                verdict = normalize_collation_verdict(val)
                detail = ""
                area = "GENERAL"
                title = ""
            elif isinstance(val, dict):
                verdict = normalize_collation_verdict(val.get("verdict"))
                detail = str(val.get("detail") or "")
                area = str(val.get("area") or "GENERAL").upper()
                title = str(val.get("title") or "")
            else:
                raise ProjectTrackerError(
                    f"要件 '{rid}' の校合値は文字列またはオブジェクトである必要があります。"
                )
            if verdict == "Extra":
                extras.append(
                    {
                        "id": rid,
                        "area": area,
                        "title": title,
                        "verdict": "Extra",
                        "detail": detail,
                        "source": source,
                        "recorded_at": recorded_at,
                    }
                )
            else:
                records[rid] = {
                    "verdict": verdict,
                    "detail": detail,
                    "source": source,
                    "recorded_at": recorded_at,
                }

    return {
        "records": records,
        "extras": extras,
        "resolved_extra_ids": resolved_extra_ids,
    }


def load_state_file(state_path: Path) -> Optional[Dict[str, Any]]:
    """Load and validate an existing project_loop_state.json file.

    Returns None if the file does not exist. Raises ProjectTrackerError if the
    file exists but is corrupted or has an invalid JSON structure.
    """
    if not state_path.exists():
        return None
    try:
        raw_text = state_path.read_text(encoding="utf-8-sig")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectTrackerError(
            f"既存の状態ファイルが破損しているため読み込めません ({state_path}): {exc}"
        ) from exc

    if not isinstance(data, dict):
        raise ProjectTrackerError(
            f"既存の状態ファイルは JSON オブジェクトである必要があります ({state_path}): "
            f"got {type(data).__name__}"
        )

    for dict_key in ("blocked_overrides", "collation_records", "github"):
        if dict_key in data and data[dict_key] is not None and not isinstance(data[dict_key], dict):
            raise ProjectTrackerError(
                f"状態ファイルの '{dict_key}' が不正な型です ({type(data[dict_key]).__name__})。"
            )
    if (
        "extra_findings" in data
        and data["extra_findings"] is not None
        and not isinstance(data["extra_findings"], list)
    ):
        raise ProjectTrackerError(
            f"状態ファイルの 'extra_findings' が不正な型です ({type(data['extra_findings']).__name__})。"
        )

    raw_github = data.get("github")
    if isinstance(raw_github, dict):
        for nested_dict_key in ("issues", "prs"):
            if (
                nested_dict_key in raw_github
                and raw_github[nested_dict_key] is not None
                and not isinstance(raw_github[nested_dict_key], dict)
            ):
                raise ProjectTrackerError(
                    f"状態ファイルの 'github.{nested_dict_key}' が不正な型です "
                    f"({type(raw_github[nested_dict_key]).__name__})。"
                )
        raw_open_req = raw_github.get("open_required_issues")
        if raw_open_req is not None:
            if not isinstance(raw_open_req, list) or not all(
                isinstance(x, int) and not isinstance(x, bool) for x in raw_open_req
            ):
                raise ProjectTrackerError(
                    "状態ファイルの 'github.open_required_issues' は整数配列である必要があります。"
                )
        raw_err = raw_github.get("error")
        if raw_err is not None and not isinstance(raw_err, str):
            raise ProjectTrackerError(
                f"状態ファイルの 'github.error' が不正な型です ({type(raw_err).__name__})。"
            )
    return data


def save_state_atomic(state_path: Path, state: Dict[str, Any]) -> None:
    """Atomically write state JSON via temporary file in the same directory + os.replace."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(state_path.parent),
            prefix=".project_state_",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            json.dump(state, tmp_file, ensure_ascii=False, indent=2)
            tmp_file.write("\n")
            tmp_file.flush()
            try:
                os.fsync(tmp_file.fileno())
            except OSError:
                pass
        os.replace(str(tmp_path), str(state_path))
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _find_post_collation_merged_prs(
    rel_prs: Sequence[Dict[str, Any]],
    collation: Optional[Dict[str, Any]],
) -> List[int]:
    """Return merged PR numbers whose `merged_at` timestamp is strictly newer than `collation.recorded_at`."""
    if not isinstance(collation, dict):
        return []
    recorded_dt = _parse_iso_utc(collation.get("recorded_at"))
    if recorded_dt is None:
        return []
    newer: List[int] = []
    for pr in rel_prs:
        if str(pr.get("state", "")).upper() != "MERGED":
            continue
        merged_dt = _parse_iso_utc(pr.get("merged_at"))
        if merged_dt is not None and merged_dt > recorded_dt:
            newer.append(int(pr["number"]))
    return newer


def classify_requirement_status(
    req_id: str,
    *,
    open_issues: Sequence[int],
    closed_issues: Sequence[int],
    open_prs: Sequence[int],
    merged_prs: Sequence[int],
    collation: Optional[Dict[str, Any]],
    blocked: Optional[Dict[str, Any]],
    post_collation_merged_prs: Sequence[int] = (),
) -> Tuple[str, str]:
    """Determine requirement status and human-readable reason."""
    if blocked is not None:
        reason = str(blocked.get("reason") or "人間判断・エスカレーション待ち")
        return "blocked", f"ブロック中: {reason}"

    verdict = str(collation.get("verdict") or "") if isinstance(collation, dict) else ""

    if verdict == "Matched":
        if open_prs:
            prs_str = ", ".join(f"PR #{p}" for p in open_prs)
            return "in_progress", f"校合一致済みだが進行中 PR ({prs_str}) が存在"
        if post_collation_merged_prs:
            prs_str = ", ".join(f"PR #{p}" for p in post_collation_merged_prs)
            return "implemented", f"校合一致後に新規マージされた PR ({prs_str}) あり・再校合待ち"
        return "verified", "校合一致 (Matched) 確認済み"

    if verdict in ("Diverged", "Missing"):
        label = "校合乖離 (Diverged)" if verdict == "Diverged" else "校合未実装 (Missing)"
        if open_prs:
            prs_str = ", ".join(f"PR #{p}" for p in open_prs)
            return "in_progress", f"{label} の修復 PR ({prs_str}) 進行中"
        if post_collation_merged_prs:
            prs_str = ", ".join(f"PR #{p}" for p in post_collation_merged_prs)
            return "implemented", f"{label} の修復 PR ({prs_str}) マージ済み・再校合待ち"
        if open_issues:
            iss_str = ", ".join(f"#{i}" for i in open_issues)
            return "planned", f"{label} の修復 Issue ({iss_str}) 起票済み"
        return "unplanned", f"{label} 検出・修復 Issue 未起票"

    # No collation verdict yet: derive from GitHub Issue / PR state
    if open_prs:
        prs_str = ", ".join(f"PR #{p}" for p in open_prs)
        return "in_progress", f"オープン PR ({prs_str}) 進行中"
    if merged_prs:
        prs_str = ", ".join(f"PR #{p}" for p in merged_prs)
        return "implemented", f"マージ済み PR ({prs_str}) あり・校合待ち"
    if closed_issues and not open_issues:
        iss_str = ", ".join(f"#{i}" for i in closed_issues)
        return "implemented", f"関連 Issue ({iss_str}) クローズ済み・校合待ち"
    if open_issues:
        iss_str = ", ".join(f"#{i}" for i in open_issues)
        return "planned", f"関連 Issue ({iss_str}) 起票済み・着手待ち"
    return "unplanned", "未計画・未カバー"


def compute_next_actions(
    *,
    requirements: Sequence[Dict[str, Any]],
    extra_findings: Sequence[Dict[str, Any]],
    github_state: Dict[str, Any],
    summary: Dict[str, Any],
    tools_prefix: str,
    default_branch: str,
) -> Dict[str, Any]:
    """Compute prioritized next actions and safety-halt recommendation."""
    actions: List[Dict[str, Any]] = []
    halt_recommended = False
    halt_reason = ""

    blocked_reqs = [r for r in requirements if r["status"] == "blocked"]
    if len(requirements) == 0:
        halt_recommended = True
        halt_reason = "確定済み原典から要件 ID が 1 件も検出されませんでした。原典の作成・確認を行ってください。"
        actions.append(
            {
                "priority": 0,
                "action": "halt_and_escalate",
                "requirement_ids": [],
                "areas": [],
                "command_hint": f"python {tools_prefix}/check_canon_guard.py --validate",
                "summary": halt_reason,
            }
        )
    elif len(blocked_reqs) >= 2:
        halt_recommended = True
        blocked_ids = [r["id"] for r in blocked_reqs]
        halt_reason = (
            f"回復不能な blocked 要件が {len(blocked_reqs)} 件蓄積しています "
            f"({', '.join(blocked_ids)})。安全停止しユーザー判断を仰いでください。"
        )
        actions.append(
            {
                "priority": 0,
                "action": "halt_and_escalate",
                "requirement_ids": blocked_ids,
                "areas": sorted({r["area"] for r in blocked_reqs}),
                "command_hint": f"python {tools_prefix}/project_tracker.py --status",
                "summary": halt_reason,
            }
        )

    # 1. Extra (undocumented) findings require deviation fix or distill-canon RFC
    if extra_findings:
        extra_ids = [str(e.get("id") or "") for e in extra_findings]
        extra_areas = sorted({str(e.get("area") or "GENERAL") for e in extra_findings})
        actions.append(
            {
                "priority": 1,
                "action": "resolve_extra_findings",
                "requirement_ids": extra_ids,
                "areas": extra_areas,
                "command_hint": "",
                "summary": (
                    f"未定義挙動 (Extra) が {len(extra_findings)} 件あります ({', '.join(extra_ids)})。"
                    "仕様逸脱の是正 Issue 起票または distill-canon による原典改定 RFC 提案を行ってください。"
                ),
            }
        )

    # 2. Collation Missing / Diverged without an open fix Issue/PR
    collation_unplanned = [
        r
        for r in requirements
        if r["status"] == "unplanned"
        and isinstance(r.get("collation"), dict)
        and r["collation"].get("verdict") in ("Diverged", "Missing")
    ]
    if collation_unplanned:
        ids = [r["id"] for r in collation_unplanned]
        areas = sorted({r["area"] for r in collation_unplanned})
        actions.append(
            {
                "priority": 2,
                "action": "create_fix_issues",
                "requirement_ids": ids,
                "areas": areas,
                "command_hint": "",
                "summary": (
                    f"校合で Missing/Diverged となった未起票要件が {len(ids)} 件あります "
                    f"(領域: {', '.join(areas)} / ID: {', '.join(ids)})。修復 Issue を起票してください。"
                ),
            }
        )

    # 3. Implemented requirements awaiting independent collation
    implemented_reqs = [r for r in requirements if r["status"] == "implemented"]
    if implemented_reqs:
        ids = [r["id"] for r in implemented_reqs]
        areas = sorted({r["area"] for r in implemented_reqs})
        actions.append(
            {
                "priority": 3,
                "action": "run_collation",
                "requirement_ids": ids,
                "areas": areas,
                "command_hint": (
                    f"python {tools_prefix}/project_tracker.py --record-collation <collation.json>"
                ),
                "summary": (
                    f"実装済み・未校合の要件が {len(ids)} 件あります (領域: {', '.join(areas)})。"
                    "独立コンテキストで collate-specs を実行し、結果を --record-collation で反映してください。"
                ),
            }
        )

    # 4. In-progress or planned requirements (active Epic/Dev loop)
    active_reqs = [r for r in requirements if r["status"] in ("in_progress", "planned")]
    if active_reqs:
        ids = [r["id"] for r in active_reqs]
        areas = sorted({r["area"] for r in active_reqs})
        open_issue_nums = sorted(
            {n for r in active_reqs for n in r.get("open_issues", [])}
        )
        issue_hint = (
            f" (オープン Issue: {', '.join(f'#{n}' for n in open_issue_nums[:10])})"
            if open_issue_nums
            else ""
        )
        actions.append(
            {
                "priority": 4,
                "action": "continue_epic_loop",
                "requirement_ids": ids,
                "areas": areas,
                "command_hint": f"python {tools_prefix}/epic_tracker.py --epic <Epic番号> --next",
                "summary": (
                    f"計画済み／進行中の要件が {len(ids)} 件あります{issue_hint}。"
                    "run-epic-loop / run-dev-loop を継続して実装・独立レビュー・マージを完了してください。"
                ),
            }
        )

    # 5. Unplanned requirements (fresh canon coverage)
    fresh_unplanned = [
        r
        for r in requirements
        if r["status"] == "unplanned" and r not in collation_unplanned
    ]
    if fresh_unplanned:
        ids = [r["id"] for r in fresh_unplanned]
        areas = sorted({r["area"] for r in fresh_unplanned})
        actions.append(
            {
                "priority": 5,
                "action": "plan_next_epic",
                "requirement_ids": ids,
                "areas": areas,
                "command_hint": "",
                "summary": (
                    f"未カバー要件が {len(ids)} 件残っています (領域: {', '.join(areas)})。"
                    "次のマイルストーン／Epic と配下サブ Issue を generate-detailed-issue で起票してください。"
                ),
            }
        )

    # 6. Single blocked requirement (non-halting, needs attention)
    if len(blocked_reqs) == 1:
        b = blocked_reqs[0]
        actions.append(
            {
                "priority": 6,
                "action": "resolve_single_blocked",
                "requirement_ids": [b["id"]],
                "areas": [b["area"]],
                "command_hint": (
                    f"python {tools_prefix}/project_tracker.py --clear-blocked {b['id']}"
                ),
                "summary": (
                    f"ブロック中要件 {b['id']} ({b['status_reason']}) の解消またはユーザー判断が必要です。"
                ),
            }
        )

    # 7. GitHub sync required (failed or not yet synced in online mode)
    github_sync_verified = bool(summary.get("github_sync_verified", True))
    if (
        len(requirements) > 0
        and summary["verified"] == summary["total"]
        and not extra_findings
        and not github_sync_verified
    ):
        err_detail = str(github_state.get("error") or "").strip()
        reason_part = f"（エラー: {err_detail}）" if err_detail else "（未同期）"
        actions.append(
            {
                "priority": 7,
                "action": "sync_github",
                "requirement_ids": [],
                "areas": [],
                "command_hint": f"python {tools_prefix}/project_tracker.py --sync-github --status",
                "summary": (
                    f"全原典要件は verified ですが、GitHub 同期が確認できていません{reason_part}。"
                    "--sync-github で再同期し、オープンな必須 Issue が 0 件であることを確認してください。"
                ),
            }
        )

    # 8. Open required GitHub issues remaining even if requirements are verified
    open_required = github_state.get("open_required_issues") or []
    if (
        len(requirements) > 0
        and summary["verified"] == summary["total"]
        and not extra_findings
        and github_sync_verified
        and open_required
    ):
        iss_str = ", ".join(f"#{n}" for n in open_required[:10])
        actions.append(
            {
                "priority": 7,
                "action": "close_open_issues",
                "requirement_ids": [],
                "areas": [],
                "command_hint": "",
                "summary": (
                    f"全原典要件は verified ですが、オープンな必須 Issue ({iss_str}) が残っています。"
                    "close-completed-issues で監査・整理してください。"
                ),
            }
        )

    # 9. Project completed
    if summary["project_completed"]:
        actions.append(
            {
                "priority": 1,
                "action": "project_complete",
                "requirement_ids": [],
                "areas": [],
                "command_hint": (
                    f'python {tools_prefix}/verify_loop.py --full --base "{default_branch}" --prefer-origin-base'
                ),
                "summary": (
                    f"全原典要件 ({summary['verified']}/{summary['total']} 件) が verified、"
                    "未解決 Extra 0 件、オープン必須 Issue 0 件です。最終全量検証と最終レポート出力を実施してください。"
                ),
            }
        )

    actions.sort(key=lambda item: item["priority"])
    return {
        "project_completed": bool(summary["project_completed"]),
        "halt_recommended": halt_recommended,
        "halt_reason": halt_reason,
        "recommended_actions": actions,
        "primary_action": actions[0] if actions else None,
    }


def build_project_state(
    *,
    repo_root: Path,
    cfg: Dict[str, Any],
    state_path: Path,
    existing_state: Optional[Dict[str, Any]],
    do_sync_github: bool = False,
    offline: bool = False,
    collation_payload: Optional[Dict[str, Any]] = None,
    mark_blocked: Optional[str] = None,
    clear_blocked: Optional[str] = None,
    reason: str = "",
    repo: Optional[str] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Build updated project loop state from Canon, GitHub, collation, and block overrides."""
    spec_cfg = cfg["spec"]
    git_cfg = cfg["git"]
    loop_cfg = cfg["loop"]
    proj_cfg = cfg["project"]
    gh_cfg = cfg["github"]

    canon_dir = spec_cfg["canon_dir"]
    canon_subdirs = spec_cfg["canon_subdirs"]
    req_id_pattern = spec_cfg["requirement_id_pattern"]
    default_branch = proj_cfg["default_branch"]
    autonomous_mode = loop_cfg["autonomous_mode"]
    epic_label = gh_cfg["labels"]["epic"]
    tools_prefix = _tool_rel_prefix(repo_root)

    canon_reqs, warnings = scan_canon_requirements(
        repo_root,
        canon_dir=canon_dir,
        canon_subdirs=canon_subdirs,
        requirement_id_pattern=req_id_pattern,
    )
    canon_id_set = {r["id"] for r in canon_reqs}
    strict_id_re = re.compile(req_id_pattern)

    # Restore persisted maps from existing state
    blocked_overrides: Dict[str, Dict[str, Any]] = {}
    if existing_state and isinstance(existing_state.get("blocked_overrides"), dict):
        for k, v in existing_state["blocked_overrides"].items():
            if isinstance(k, str) and isinstance(v, dict):
                blocked_overrides[k] = dict(v)

    collation_records: Dict[str, Dict[str, Any]] = {}
    if existing_state and isinstance(existing_state.get("collation_records"), dict):
        for k, v in existing_state["collation_records"].items():
            if isinstance(k, str) and isinstance(v, dict):
                collation_records[k] = dict(v)

    extra_by_id: Dict[str, Dict[str, Any]] = {}
    if existing_state and isinstance(existing_state.get("extra_findings"), list):
        for item in existing_state["extra_findings"]:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
                extra_by_id[item["id"].strip()] = dict(item)

    now_iso = _now_iso()

    # Validate & apply blocked updates
    if mark_blocked is not None:
        mb = mark_blocked.strip()
        if not strict_id_re.match(mb):
            raise ProjectTrackerError(
                f"--mark-blocked の要件 ID '{mb}' が規約書式 ({req_id_pattern}) に一致しません。"
            )
        if mb not in canon_id_set:
            raise ProjectTrackerError(
                f"--mark-blocked の要件 ID '{mb}' は確定済み原典に存在しません。"
            )
        blocked_overrides[mb] = {
            "reason": reason.strip() or "停止条件到達・ユーザー判断待ち",
            "marked_at": now_iso,
        }

    if clear_blocked is not None:
        cb = clear_blocked.strip()
        if not strict_id_re.match(cb):
            raise ProjectTrackerError(
                f"--clear-blocked の要件 ID '{cb}' が規約書式 ({req_id_pattern}) に一致しません。"
            )
        if cb in blocked_overrides:
            del blocked_overrides[cb]
        else:
            warnings.append(f"--clear-blocked 対象 '{cb}' は blocked 状態ではありませんでした。")

    # Merge collation updates
    if collation_payload is not None:
        for rid, rec in collation_payload["records"].items():
            if rid not in canon_id_set:
                warnings.append(
                    f"校合結果の要件 ID '{rid}' は現在の確定済み原典に見つかりませんでした（記録は保持）。"
                )
            collation_records[rid] = dict(rec)
        for extra_item in collation_payload["extras"]:
            extra_by_id[extra_item["id"]] = dict(extra_item)
        for resolved_id in collation_payload.get("resolved_extra_ids", []):
            extra_by_id.pop(resolved_id, None)

    # GitHub live sync or preserve existing
    prev_github = (
        dict(existing_state["github"])
        if existing_state and isinstance(existing_state.get("github"), dict)
        else None
    )
    if do_sync_github and not offline:
        live_github, gh_warnings = sync_github_live(
            repo=repo,
            timeout=timeout,
            cwd=repo_root,
            requirement_id_pattern=req_id_pattern,
            epic_label=epic_label,
        )
        warnings.extend(gh_warnings)
        if not live_github.get("synced") and prev_github is not None:
            # Preserve previously cached GitHub data while surfacing the sync error
            github_state = dict(prev_github)
            github_state["synced"] = False
            github_state["offline"] = False
            github_state["error"] = live_github.get("error", "")
        else:
            github_state = live_github
    elif prev_github is not None:
        github_state = prev_github
        if offline:
            github_state["offline"] = True
            if do_sync_github:
                warnings.append("--offline 指定のため GitHub ライブ同期をスキップしました。")
    else:
        github_state = {
            "synced": False,
            "synced_at": None,
            "offline": offline,
            "error": "",
            "issues": {},
            "prs": {},
            "open_required_issues": [],
        }
        if do_sync_github and offline:
            warnings.append("--offline 指定のため GitHub ライブ同期をスキップしました。")

    # Index issues and PRs by requirement ID
    issues_by_req: Dict[str, List[Dict[str, Any]]] = {r["id"]: [] for r in canon_reqs}
    prs_by_req: Dict[str, List[Dict[str, Any]]] = {r["id"]: [] for r in canon_reqs}

    raw_issues_map = github_state.get("issues") if isinstance(github_state.get("issues"), dict) else {}
    for issue_obj in raw_issues_map.values():
        if not isinstance(issue_obj, dict):
            continue
        for rid in issue_obj.get("requirement_ids") or []:
            if rid in issues_by_req:
                issues_by_req[rid].append(issue_obj)

    raw_prs_map = github_state.get("prs") if isinstance(github_state.get("prs"), dict) else {}
    for pr_obj in raw_prs_map.values():
        if not isinstance(pr_obj, dict):
            continue
        for rid in pr_obj.get("requirement_ids") or []:
            if rid in prs_by_req:
                prs_by_req[rid].append(pr_obj)

    requirements_out: List[Dict[str, Any]] = []
    for req in canon_reqs:
        rid = req["id"]
        rel_issues = sorted(issues_by_req.get(rid, []), key=lambda x: int(x.get("number", 0)))
        rel_prs = sorted(prs_by_req.get(rid, []), key=lambda x: int(x.get("number", 0)))

        # Separate non-epic issues for status calculation (fallback to all if only epic linked)
        non_epic_issues = [i for i in rel_issues if not i.get("is_epic")]
        status_issues = non_epic_issues if non_epic_issues else rel_issues

        all_issue_nums = [int(i["number"]) for i in rel_issues]
        epic_nums = [int(i["number"]) for i in rel_issues if i.get("is_epic")]
        open_issue_nums = [int(i["number"]) for i in status_issues if str(i.get("state", "")).upper() == "OPEN"]
        closed_issue_nums = [int(i["number"]) for i in status_issues if str(i.get("state", "")).upper() == "CLOSED"]

        all_pr_nums = [int(p["number"]) for p in rel_prs]
        open_pr_nums = [int(p["number"]) for p in rel_prs if str(p.get("state", "")).upper() == "OPEN"]
        merged_pr_nums = [int(p["number"]) for p in rel_prs if str(p.get("state", "")).upper() == "MERGED"]

        collation = collation_records.get(rid)
        blocked = blocked_overrides.get(rid)
        post_collation_merged = _find_post_collation_merged_prs(rel_prs, collation)

        status, status_reason = classify_requirement_status(
            rid,
            open_issues=open_issue_nums,
            closed_issues=closed_issue_nums,
            open_prs=open_pr_nums,
            merged_prs=merged_pr_nums,
            collation=collation,
            blocked=blocked,
            post_collation_merged_prs=post_collation_merged,
        )

        requirements_out.append(
            {
                **req,
                "status": status,
                "status_reason": status_reason,
                "issues": all_issue_nums,
                "open_issues": open_issue_nums,
                "closed_issues": closed_issue_nums,
                "epics": epic_nums,
                "prs": all_pr_nums,
                "open_prs": open_pr_nums,
                "merged_prs": merged_pr_nums,
                "collation": collation,
                "blocked": blocked,
            }
        )

    extra_findings_list = [extra_by_id[k] for k in sorted(extra_by_id.keys())]

    # Summary & per-area breakdown
    total = len(requirements_out)
    status_counts = {
        st: sum(1 for r in requirements_out if r["status"] == st)
        for st in VALID_REQUIREMENT_STATUSES
    }
    collation_missing = sum(
        1
        for r in requirements_out
        if isinstance(r.get("collation"), dict) and r["collation"].get("verdict") == "Missing"
    )
    collation_diverged = sum(
        1
        for r in requirements_out
        if isinstance(r.get("collation"), dict) and r["collation"].get("verdict") == "Diverged"
    )
    open_required = github_state.get("open_required_issues") or []
    has_gh_error = bool(str(github_state.get("error") or "").strip())
    has_synced_at = bool(github_state.get("synced_at"))
    github_sync_verified = (not has_gh_error) and (has_synced_at or offline)

    completion_pct = round((status_counts["verified"] / total) * 100.0, 1) if total > 0 else 0.0
    impl_or_ver_pct = (
        round(((status_counts["verified"] + status_counts["implemented"]) / total) * 100.0, 1)
        if total > 0
        else 0.0
    )

    project_completed = (
        total > 0
        and status_counts["verified"] == total
        and collation_missing == 0
        and collation_diverged == 0
        and len(extra_findings_list) == 0
        and len(open_required) == 0
        and github_sync_verified
    )

    by_area: Dict[str, Dict[str, int]] = {}
    for req in requirements_out:
        area = req["area"]
        bucket = by_area.setdefault(
            area,
            {"total": 0, **{st: 0 for st in VALID_REQUIREMENT_STATUSES}},
        )
        bucket["total"] += 1
        bucket[req["status"]] += 1

    summary: Dict[str, Any] = {
        "total": total,
        **status_counts,
        "extra_findings_count": len(extra_findings_list),
        "collation_missing": collation_missing,
        "collation_diverged": collation_diverged,
        "open_required_issues_count": len(open_required),
        "github_sync_verified": github_sync_verified,
        "completion_percent": completion_pct,
        "implemented_or_verified_percent": impl_or_ver_pct,
        "project_completed": project_completed,
        "by_area": dict(sorted(by_area.items())),
    }

    next_info = compute_next_actions(
        requirements=requirements_out,
        extra_findings=extra_findings_list,
        github_state=github_state,
        summary=summary,
        tools_prefix=tools_prefix,
        default_branch=default_branch,
    )

    try:
        rel_state_file = state_path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        rel_state_file = str(state_path)

    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": now_iso,
        "state_file": rel_state_file,
        "config": {
            "canon_dir": normalize_path(canon_dir),
            "canon_subdirs": list(canon_subdirs),
            "default_branch": default_branch,
            "autonomous_mode": autonomous_mode,
            "log_dir": normalize_path(git_cfg["log_dir"]),
            "requirement_id_pattern": req_id_pattern,
        },
        "requirements": requirements_out,
        "extra_findings": extra_findings_list,
        "github": github_state,
        "blocked_overrides": blocked_overrides,
        "collation_records": collation_records,
        "summary": summary,
        "next": next_info,
        "warnings": warnings,
    }


def format_human_report(
    state: Dict[str, Any],
    *,
    next_only: bool = False,
    scan_only: bool = False,
) -> str:
    """Format a readable CLI report for human/agent inspection."""
    lines: List[str] = []
    summary = state["summary"]
    cfg = state["config"]
    next_info = state["next"]
    gh = state.get("github") or {}

    lines.append("=" * 76)
    lines.append(f"CLDD Project Loop Tracker | 原典: {cfg['canon_dir']} | モード: {cfg['autonomous_mode']}")
    lines.append(
        f"進捗: verified {summary['verified']}/{summary['total']} ({summary['completion_percent']}%) | "
        f"完了判定: {'COMPLETED' if summary['project_completed'] else 'IN_PROGRESS'}"
    )
    lines.append(
        f"内訳: unplanned={summary['unplanned']}, planned={summary['planned']}, "
        f"in_progress={summary['in_progress']}, implemented={summary['implemented']}, "
        f"verified={summary['verified']}, blocked={summary['blocked']}, "
        f"extra={summary['extra_findings_count']}"
    )
    gh_status = (
        f"同期済み ({gh.get('synced_at')})"
        if gh.get("synced")
        else ("オフライン" if gh.get("offline") else "未同期")
    )
    if gh.get("error"):
        gh_status += f" [エラー: {gh['error']}]"
    lines.append(
        f"GitHub: {gh_status} | オープン必須 Issue: {summary['open_required_issues_count']} 件"
    )
    lines.append("=" * 76)

    if not next_only:
        by_area = summary.get("by_area") or {}
        if by_area and not scan_only:
            lines.append("")
            lines.append("【領域別サマリー】")
            for area, counts in by_area.items():
                lines.append(
                    f"  {area:<8} | total={counts['total']:<3} | verified={counts['verified']:<3} | "
                    f"implemented={counts['implemented']:<3} | in_progress={counts['in_progress']:<3} | "
                    f"planned={counts['planned']:<3} | unplanned={counts['unplanned']:<3} | "
                    f"blocked={counts['blocked']}"
                )

        lines.append("")
        lines.append("【原典要件一覧】")
        if not state["requirements"]:
            lines.append("  (要件 ID なし)")
        for r in state["requirements"]:
            verdict = r["collation"]["verdict"] if isinstance(r.get("collation"), dict) else "-"
            title_txt = r["title"] or "(タイトルなし)"
            lines.append(
                f"  {r['id']:<18} | {r['status']:<11} | 校合:{verdict:<8} | "
                f"{r['file']}:{r['line']} | {title_txt}"
            )
            if not scan_only and r.get("status_reason"):
                lines.append(f"    └─ {r['status_reason']}")

        if state.get("extra_findings"):
            lines.append("")
            lines.append("【未定義挙動 (Extra)】")
            for ex in state["extra_findings"]:
                lines.append(
                    f"  {ex.get('id', ''):<12} | 領域:{ex.get('area', 'GENERAL'):<8} | "
                    f"{ex.get('title', '')} {ex.get('detail', '')}".rstrip()
                )

    if state.get("warnings"):
        lines.append("")
        lines.append("【警告】")
        for w in state["warnings"]:
            lines.append(f"  - {w}")

    if not scan_only:
        lines.append("")
        lines.append("【次に実行すべきアクション】")
        if next_info.get("halt_recommended"):
            lines.append(f"  [HALT] {next_info['halt_reason']}")
        for idx, act in enumerate(next_info.get("recommended_actions") or [], start=1):
            lines.append(f"  {idx}. [{act['action']}] {act['summary']}")
            if act.get("command_hint"):
                lines.append(f"     ヒント: {act['command_hint']}")

    lines.append("")
    lines.append(f"状態保存先: {state['state_file']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="確定済み原典の全 3 桁要件 ID を抽出し、GitHub・校合結果と突合してプロジェクト進捗を追跡します。"
    )
    parser.add_argument(
        "--scan-canon",
        action="store_true",
        help="確定済み原典をスキャンして全要件 ID インベントリを更新・表示する",
    )
    parser.add_argument(
        "--sync-github",
        action="store_true",
        help="gh CLI 経由で GitHub Issue / Epic / PR のライブ状態を同期する（--offline 時はスキップ）",
    )
    parser.add_argument(
        "--record-collation",
        type=str,
        default=None,
        metavar="JSON",
        help="校合結果 JSON ファイルを取り込んで要件ステータスへ反映する",
    )
    parser.add_argument(
        "--next",
        action="store_true",
        dest="next_only",
        help="次の最優先アクション・未カバー要件群を中心に表示する",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="全体進捗率・領域別サマリ・完了判定を表示する",
    )
    parser.add_argument(
        "--mark-blocked",
        type=str,
        default=None,
        metavar="REQ_ID",
        help="指定した要件 ID を blocked 状態にマークする",
    )
    parser.add_argument(
        "--reason",
        type=str,
        default="",
        help="--mark-blocked 時の停止理由",
    )
    parser.add_argument(
        "--clear-blocked",
        type=str,
        default=None,
        metavar="REQ_ID",
        help="指定した要件 ID の blocked 状態を解除する",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="結果を JSON 形式で出力する",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="GitHub (gh) への問い合わせを行わずローカル情報のみで処理する",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="状態ファイルへの永続化を行わない",
    )
    parser.add_argument(
        "--repo",
        type=str,
        default=None,
        help="gh 実行時の対象リポジトリ (owner/name)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="外部コマンドのタイムアウト秒数 (既定: 30)",
    )
    parser.add_argument(
        "--repo-root",
        type=str,
        default=None,
        help="対象リポジトリルート (省略時は自動解決)",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="cldd.yml のパスを明示指定する",
    )
    parser.add_argument(
        "--state-file",
        type=str,
        default=None,
        help="状態ファイル JSON のパス (リポジトリルート配下限定)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.timeout < 1:
        print("[ERROR] --timeout には 1 以上の整数を指定してください。", file=sys.stderr)
        return 1

    if (
        args.mark_blocked is not None
        and args.clear_blocked is not None
        and args.mark_blocked.strip() == args.clear_blocked.strip()
    ):
        print(
            f"[ERROR] --mark-blocked と --clear-blocked に同一要件 ID ({args.mark_blocked.strip()}) は同時指定できません。",
            file=sys.stderr,
        )
        return 1

    repo_root = resolve_repo_root(args.repo_root)

    try:
        cfg = load_cldd_config(repo_root, config_path=args.config)
        state_path = resolve_safe_state_path(
            repo_root,
            cfg["git"]["log_dir"],
            args.state_file,
        )
        existing_state = load_state_file(state_path)

        collation_payload: Optional[Dict[str, Any]] = None
        if args.record_collation is not None:
            col_path = Path(args.record_collation)
            if not col_path.is_absolute():
                col_path = (repo_root / col_path).resolve()
            collation_payload = load_collation_payload(col_path)

        state = build_project_state(
            repo_root=repo_root,
            cfg=cfg,
            state_path=state_path,
            existing_state=existing_state,
            do_sync_github=args.sync_github,
            offline=args.offline,
            collation_payload=collation_payload,
            mark_blocked=args.mark_blocked,
            clear_blocked=args.clear_blocked,
            reason=args.reason,
            repo=args.repo,
            timeout=args.timeout,
        )

        if not args.no_save:
            save_state_atomic(state_path, state)
    except (ClddConfigError, ProjectTrackerError, OSError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        if args.next_only and not args.status and not args.scan_canon:
            output_obj: Any = state["next"]
        else:
            output_obj = state
        print(json.dumps(output_obj, ensure_ascii=False, indent=2))
    else:
        scan_only = args.scan_canon and not args.status and not args.next_only
        print(format_human_report(state, next_only=args.next_only, scan_only=scan_only))

    return 0


if __name__ == "__main__":
    sys.exit(main())
