#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Canon Guard Checker (core/tools/check_canon_guard.py).

Enforces Canon (To-Be / Read-Only) immutability and structural integrity in CLDD:
  1. Unauthorized edit detection (default):
     - Checks committed (base..HEAD) and working-tree changes for edits under
       `spec.canon_dir` (from cldd.yml), exiting 1 unless `--allow-canon-edit`
       is explicitly paired with human-only confirmation (`CLDD_HUMAN_CANON_APPROVAL=1`
       and non-empty `--approval-reason`).
     - Edits under `spec.canon_draft_dir` or variant directories are not blocked.
  2. Structural & requirement ID integrity validation (`--validate`):
     - Requirement ID format (`spec.requirement_id_pattern`) and cross-file uniqueness
     - Dependency direction (forbids reverse links from Canon to variant directories)
     - Directory hierarchy (only `index.md` directly under `spec.canon_dir`;
       specification files must reside under `spec.canon_subdirs`)

Configuration is dynamically loaded from `cldd.yml` via `cldd_config.load_cldd_config()`
and can be explicitly overridden via CLI options.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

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
    DEFAULT_REQUIREMENT_ID_PATTERN,
    load_cldd_config,
)

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_INLINE_CODE_RE = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(([^()\n]*(?:\([^()\n]*\)[^()\n]*)*)\)")
_REF_LINK_DEF_RE = re.compile(r"^ {0,3}\[([^\]]+)\]:\s*(<[^>\r\n]+>|\S+)")
_LINK_TITLE_RE = re.compile(r'\s+(?:"[^"]*"|\'[^\']*\'|\([^)]*\))\s*$')
_PLACEHOLDER_RE = re.compile(r"<[^<>]+>")
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]+:")
_ID_PREFIX_EXTRACT_RE = re.compile(r"^\^?([A-Za-z][A-Za-z0-9]*)-")

HUMAN_CANON_APPROVAL_ENV = "CLDD_HUMAN_CANON_APPROVAL"
_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes"})


def is_human_approval_env_set(env: Optional[Mapping[str, str]] = None) -> bool:
    """Return True iff the human-only Canon approval environment variable is explicitly set."""
    source = os.environ if env is None else env
    raw = source.get(HUMAN_CANON_APPROVAL_ENV, "")
    return raw.strip().lower() in _TRUTHY_ENV_VALUES


def normalize_path(path_str: str) -> str:
    """Normalize separators to POSIX '/' and strip leading './' and trailing '/'."""
    normalized = path_str.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.rstrip("/")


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


def is_canon_path(rel_path: str, canon_dir: str) -> bool:
    """Return True iff `rel_path` is under `canon_dir` (excluding sibling dirs like canon_draft)."""
    norm = normalize_path(rel_path)
    canon_norm = normalize_path(canon_dir)
    if not canon_norm:
        return False
    return norm == canon_norm or norm.startswith(f"{canon_norm}/")


def is_forbidden_variant_path(rel_path: str, variant_dirs: Sequence[str]) -> bool:
    """Return True iff `rel_path` falls inside any forbidden variant directory."""
    norm = normalize_path(rel_path)
    for raw_dir in variant_dirs:
        v_norm = normalize_path(raw_dir)
        if not v_norm:
            continue
        if norm == v_norm or norm.startswith(f"{v_norm}/"):
            return True
    return False


def _run_git(args: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Run git command with UTF-8 output and core.quotepath=false."""
    return subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def resolve_base_commit(
    repo_root: Path,
    base_ref: str,
    prefer_origin_base: bool = False,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Resolve base ref to merge-base commit. Returns (merge_base, resolved_ref, error)."""
    trimmed = base_ref.strip()
    if not trimmed:
        return None, None, "--base には空でないブランチ名またはコミットを指定してください。"

    if trimmed.startswith("refs/remotes/origin/"):
        normalized = "origin/" + trimmed[len("refs/remotes/origin/"):]
    elif trimmed.startswith("refs/heads/"):
        normalized = trimmed[len("refs/heads/"):]
    else:
        normalized = trimmed

    candidates: List[Tuple[str, str]] = []
    if not normalized.startswith("origin/"):
        if prefer_origin_base:
            candidates.append((f"origin/{normalized}", f"origin/{normalized}^{{commit}}"))
            candidates.append((normalized, f"{normalized}^{{commit}}"))
        else:
            candidates.append((normalized, f"{normalized}^{{commit}}"))
            candidates.append((f"origin/{normalized}", f"origin/{normalized}^{{commit}}"))
    else:
        candidates.append((normalized, f"{normalized}^{{commit}}"))

    resolved_commit: Optional[str] = None
    resolved_ref: Optional[str] = None
    last_err = ""
    for name, spec in candidates:
        res = _run_git(["rev-parse", "--verify", "--quiet", spec], cwd=repo_root)
        if res.returncode == 0 and res.stdout.strip():
            resolved_commit = res.stdout.strip().splitlines()[0].strip()
            resolved_ref = name
            break
        err_text = (res.stderr + " " + res.stdout).strip()
        if err_text:
            last_err = err_text

    if not resolved_commit or not resolved_ref:
        detail = f" ({last_err})" if last_err else ""
        return None, None, f"比較元 '{base_ref}' を解決できませんでした。{detail}"

    mb_res = _run_git(["merge-base", resolved_commit, "HEAD"], cwd=repo_root)
    if mb_res.returncode == 0 and mb_res.stdout.strip():
        merge_base = mb_res.stdout.strip().splitlines()[0].strip()
        return merge_base, resolved_ref, None

    return resolved_commit, resolved_ref, None


def _parse_name_status_lines(stdout: str) -> List[Tuple[str, str]]:
    """Parse `git diff --name-status --no-renames` output into (status, path) tuples."""
    entries: List[Tuple[str, str]] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        status = parts[0].strip()[:1] or "M"
        path = normalize_path(parts[1])
        if path:
            entries.append((status, path))
    return entries


def collect_changed_entries(
    repo_root: Path,
    base_commit: str,
    include_working: bool = True,
) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    """Collect committed (base_commit..HEAD) and optionally working-tree changed entries."""
    by_path: Dict[str, Dict[str, Any]] = {}

    def _record(path: str, status: str, source: str) -> None:
        existing = by_path.get(path)
        if existing is None:
            by_path[path] = {
                "path": path,
                "status": status,
                "sources": [source],
            }
        else:
            if source not in existing["sources"]:
                existing["sources"].append(source)
            if source in ("unstaged", "staged", "untracked"):
                existing["status"] = status

    diff_res = _run_git(
        ["diff", "--name-status", "--no-renames", f"{base_commit}..HEAD"], cwd=repo_root
    )
    if diff_res.returncode != 0:
        err_text = (diff_res.stderr + " " + diff_res.stdout).strip()
        return None, f"ベースコミット '{base_commit}' からの差分取得に失敗しました: {err_text}"
    for status, path in _parse_name_status_lines(diff_res.stdout):
        _record(path, status, "committed")

    if include_working:
        staged_res = _run_git(
            ["diff", "--name-status", "--no-renames", "--cached"], cwd=repo_root
        )
        if staged_res.returncode != 0:
            err_text = (staged_res.stderr + " " + staged_res.stdout).strip()
            return None, f"ステージ済み差分の取得に失敗しました: {err_text}"
        for status, path in _parse_name_status_lines(staged_res.stdout):
            _record(path, status, "staged")

        unstaged_res = _run_git(
            ["diff", "--name-status", "--no-renames"], cwd=repo_root
        )
        if unstaged_res.returncode != 0:
            err_text = (unstaged_res.stderr + " " + unstaged_res.stdout).strip()
            return None, f"未ステージ差分の取得に失敗しました: {err_text}"
        for status, path in _parse_name_status_lines(unstaged_res.stdout):
            _record(path, status, "unstaged")

        untracked_res = _run_git(
            ["ls-files", "--others", "--exclude-standard"], cwd=repo_root
        )
        if untracked_res.returncode != 0:
            err_text = (untracked_res.stderr + " " + untracked_res.stdout).strip()
            return None, f"未追跡ファイルの取得に失敗しました: {err_text}"
        for raw_line in untracked_res.stdout.splitlines():
            path = normalize_path(raw_line)
            if path:
                _record(path, "A", "untracked")

    result = [by_path[k] for k in sorted(by_path.keys())]
    return result, None


def extract_local_link_target(raw_target: str) -> Optional[str]:
    """Extract local relative path from a Markdown link target; None for URLs/anchors/placeholders."""
    target = raw_target.strip()
    if not target:
        return None

    target = _LINK_TITLE_RE.sub("", target).strip()
    if not target:
        return None

    if (
        target.startswith("<")
        and target.endswith(">")
        and "<" not in target[1:-1]
        and ">" not in target[1:-1]
    ):
        inner = target[1:-1].strip()
        if any(ch in inner for ch in ("/", "\\", ".")):
            target = inner

    if _PLACEHOLDER_RE.search(target):
        return None

    if target.startswith("#") or target.startswith("//"):
        return None
    if _SCHEME_RE.match(target):
        return None

    path_part = target.split("#", 1)[0].split("?", 1)[0].strip()
    if not path_part:
        return None

    decoded = urllib.parse.unquote(path_part).strip().replace("\\", "/")
    if not decoded:
        return None

    return decoded


def _build_candidate_regexes(id_pattern: str) -> Tuple[re.Pattern[str], re.Pattern[str]]:
    """Build bracketed and bare candidate regexes based on configured requirement ID prefix."""
    m = _ID_PREFIX_EXTRACT_RE.match(id_pattern.strip())
    prefix = m.group(1) if m else "CN"
    prefix_esc = re.escape(prefix)
    bracket_re = re.compile(rf"\[({prefix_esc}-[^\[\]\r\n]*)\]", re.IGNORECASE)
    bare_re = re.compile(
        rf"(?<![A-Za-z0-9_\[\-/])({prefix_esc}-[A-Za-z0-9_-]+)", re.IGNORECASE
    )
    return bracket_re, bare_re


def extract_requirement_id_candidates(
    cleaned_line: str,
    id_pattern: str = DEFAULT_REQUIREMENT_ID_PATTERN,
) -> List[str]:
    """Extract bracketed and bare requirement ID candidates in order of appearance."""
    bracket_re, bare_re = _build_candidate_regexes(id_pattern)
    found: List[Tuple[int, str]] = []
    masked_chars = list(cleaned_line)

    for m_bracket in bracket_re.finditer(cleaned_line):
        found.append((m_bracket.start(), m_bracket.group(1)))
        for idx in range(m_bracket.start(), m_bracket.end()):
            masked_chars[idx] = " "

    masked_line = "".join(masked_chars)
    for m_bare in bare_re.finditer(masked_line):
        found.append((m_bare.start(), m_bare.group(1)))

    found.sort(key=lambda item: item[0])
    return [candidate for _, candidate in found]


def extract_markdown_link_targets(cleaned_line: str) -> List[str]:
    """Extract inline Markdown link targets and reference link definition targets."""
    targets: List[str] = [m.group(1) for m in _MARKDOWN_LINK_RE.finditer(cleaned_line)]
    m_ref = _REF_LINK_DEF_RE.match(cleaned_line)
    if m_ref:
        targets.append(m_ref.group(2))
    return targets


def iter_non_code_lines(text: str) -> List[Tuple[int, str]]:
    """Return (lineno, cleaned_line) excluding fenced code blocks and inline code spans."""
    result: List[Tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for lineno, line in enumerate(text.splitlines(), start=1):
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

        if in_fence:
            continue

        cleaned_line = _INLINE_CODE_RE.sub("", line)
        result.append((lineno, cleaned_line))

    return result


def validate_canon_directory(
    repo_root: Path,
    *,
    canon_dir: str = "設計/原典",
    canon_subdirs: Sequence[str] = ("共通", "機能要件"),
    forbidden_variant_dirs: Sequence[str] = ("設計/基本設計", "設計/詳細設計"),
    requirement_id_pattern: str = DEFAULT_REQUIREMENT_ID_PATTERN,
) -> Dict[str, Any]:
    """Validate hierarchy, requirement ID format/uniqueness, and reverse-link prohibition."""
    root = repo_root.resolve()
    canon_norm = normalize_path(canon_dir)
    canon_prefix = f"{canon_norm}/"
    canon_root = (root / canon_norm).resolve()
    allowed_subdirs = tuple(normalize_path(s) for s in canon_subdirs if normalize_path(s))
    allowed_desc = " / ".join(f"'{canon_prefix}{s}/'" for s in allowed_subdirs)

    try:
        strict_id_re = re.compile(requirement_id_pattern)
    except re.error as exc:
        return {
            "scanned_file_count": 0,
            "total_requirement_ids": 0,
            "unique_requirement_ids": 0,
            "errors": [
                {
                    "rule_id": "CANON_CONFIG_ERROR",
                    "file": canon_norm,
                    "line": 0,
                    "message": f"不正な requirement_id_pattern です: {exc}",
                }
            ],
        }

    errors: List[Dict[str, Any]] = []
    if not canon_root.is_dir():
        errors.append({
            "rule_id": "CANON_DIR_MISSING",
            "file": canon_norm,
            "line": 0,
            "message": f"原典ディレクトリ '{canon_norm}' が存在しません。",
        })
        return {
            "scanned_file_count": 0,
            "total_requirement_ids": 0,
            "unique_requirement_ids": 0,
            "errors": errors,
        }

    md_files = sorted(
        (
            p.resolve()
            for p in canon_root.rglob("*")
            if p.is_file() and p.suffix.lower() == ".md"
        ),
        key=lambda p: p.relative_to(root).as_posix(),
    )

    id_occurrences: Dict[str, List[Tuple[str, int]]] = {}
    total_valid_id_occurrences = 0

    for md_path in md_files:
        rel_file = md_path.relative_to(root).as_posix()
        rel_under_canon = md_path.relative_to(canon_root).as_posix()
        parts = rel_under_canon.split("/")

        # 1. Directory hierarchy check
        if len(parts) == 1:
            if parts[0].lower() != "index.md":
                errors.append({
                    "rule_id": "CANON_HIERARCHY_VIOLATION",
                    "file": rel_file,
                    "line": 0,
                    "message": (
                        f"'{canon_prefix}' 直下には index.md 以外の Markdown を配置できません。"
                        f"本体は {allowed_desc} 配下へ配置してください。"
                    ),
                })
        elif allowed_subdirs and parts[0] not in allowed_subdirs:
            errors.append({
                "rule_id": "CANON_HIERARCHY_VIOLATION",
                "file": rel_file,
                "line": 0,
                "message": (
                    f"未許可のサブディレクトリ '{parts[0]}/' 配下に原典ファイルが配置されています。"
                    f"本体は {allowed_desc} 配下へ配置してください。"
                ),
            })

        text = md_path.read_text(encoding="utf-8-sig", errors="replace")
        for lineno, cleaned_line in iter_non_code_lines(text):
            # 2. Requirement ID format check & collection
            for candidate_id in extract_requirement_id_candidates(
                cleaned_line, requirement_id_pattern
            ):
                if not strict_id_re.match(candidate_id):
                    errors.append({
                        "rule_id": "CANON_ID_FORMAT_VIOLATION",
                        "file": rel_file,
                        "line": lineno,
                        "requirement_id": candidate_id,
                        "message": (
                            f"要件 ID '[{candidate_id}]' が規約書式 "
                            f"({requirement_id_pattern}) に違反しています。"
                        ),
                    })
                else:
                    total_valid_id_occurrences += 1
                    id_occurrences.setdefault(candidate_id, []).append((rel_file, lineno))

            # 3. Reverse link check (Canon -> Variant forbidden)
            for raw_target in extract_markdown_link_targets(cleaned_line):
                local_path = extract_local_link_target(raw_target)
                if local_path is None:
                    continue

                if local_path.startswith("/"):
                    resolved_target = (root / local_path.lstrip("/")).resolve()
                else:
                    resolved_target = (md_path.parent / local_path).resolve()

                try:
                    resolved_rel = resolved_target.relative_to(root).as_posix()
                except ValueError:
                    continue

                if is_forbidden_variant_path(resolved_rel, forbidden_variant_dirs):
                    errors.append({
                        "rule_id": "CANON_REVERSE_LINK_VIOLATION",
                        "file": rel_file,
                        "line": lineno,
                        "target": raw_target.strip(),
                        "resolved_path": resolved_rel,
                        "message": (
                            f"原典から異本への逆向きリンクは禁止されています: "
                            f"'{raw_target.strip()}' -> '{resolved_rel}'"
                        ),
                    })

    # 4. Cross-file requirement ID uniqueness check
    for req_id in sorted(id_occurrences.keys()):
        locs = id_occurrences[req_id]
        if len(locs) > 1:
            first_file, first_line = locs[0]
            for dup_file, dup_line in locs[1:]:
                errors.append({
                    "rule_id": "CANON_ID_DUPLICATE",
                    "file": dup_file,
                    "line": dup_line,
                    "requirement_id": req_id,
                    "first_occurrence": f"{first_file}:{first_line}",
                    "message": (
                        f"要件 ID '[{req_id}]' が重複しています "
                        f"(初回出現: {first_file}:{first_line})。"
                    ),
                })

    errors.sort(
        key=lambda item: (item["file"], int(item["line"]), item["rule_id"], item["message"])
    )
    return {
        "scanned_file_count": len(md_files),
        "total_requirement_ids": total_valid_id_occurrences,
        "unique_requirement_ids": len(id_occurrences),
        "errors": errors,
    }


def _build_report(
    *,
    passed: bool,
    mode: str,
    summary: str,
    canon_dir: str = "",
    error_message: str = "",
    resolved_base_ref: str = "",
    resolved_base_commit: str = "",
    allow_canon_edit: bool = False,
    canon_edit_approved: bool = False,
    approval_reason: str = "",
    strict_guard_enforced: bool = False,
    committed_only: bool = False,
    diff_executed: bool = False,
    validate_executed: bool = False,
    changed_file_count: int = 0,
    changed_canon_files: Optional[List[Dict[str, Any]]] = None,
    unauthorized_canon_edit: bool = False,
    scanned_file_count: int = 0,
    total_requirement_ids: int = 0,
    unique_requirement_ids: int = 0,
    validation_errors: Optional[List[Dict[str, Any]]] = None,
    warnings: Optional[List[str]] = None,
    guidance: str = "",
) -> Dict[str, Any]:
    """Build structured report dictionary shared by normal and error paths."""
    c_files = changed_canon_files if changed_canon_files is not None else []
    v_errors = validation_errors if validation_errors is not None else []
    warns = warnings if warnings is not None else []
    blocking_count = (len(c_files) if unauthorized_canon_edit else 0) + len(v_errors)
    if not passed and blocking_count == 0:
        blocking_count = 1
    return {
        "passed": passed,
        "mode": mode,
        "canon_dir": canon_dir,
        "error_message": error_message,
        "resolved_base_ref": resolved_base_ref,
        "resolved_base_commit": resolved_base_commit,
        "allow_canon_edit": allow_canon_edit,
        "canon_edit_approved": canon_edit_approved,
        "approval_reason": approval_reason,
        "strict_guard_enforced": strict_guard_enforced,
        "committed_only": committed_only,
        "diff_executed": diff_executed,
        "validate_executed": validate_executed,
        "changed_file_count": changed_file_count,
        "changed_canon_count": len(c_files),
        "changed_canon_files": c_files,
        "unauthorized_canon_edit": unauthorized_canon_edit,
        "scanned_file_count": scanned_file_count,
        "total_requirement_ids": total_requirement_ids,
        "unique_requirement_ids": unique_requirement_ids,
        "validation_error_count": len(v_errors),
        "validation_errors": v_errors,
        "blocking_count": blocking_count,
        "warnings": warns,
        "guidance": guidance,
        "summary": summary,
    }


def run_check(
    *,
    repo_root: Path,
    base_ref: Optional[str] = None,
    prefer_origin_base: bool = False,
    committed_only: bool = False,
    allow_canon_edit: bool = False,
    approval_reason: Optional[str] = None,
    human_approval_confirmed: Optional[bool] = None,
    run_diff_check: bool = True,
    run_validate: bool = False,
    explicit_files: Optional[Sequence[str]] = None,
    config_path: Optional[str | Path] = None,
    canon_dir_override: Optional[str] = None,
    canon_subdirs_override: Optional[Sequence[str]] = None,
    id_pattern_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute Canon protection and/or structural integrity checks and return structured report."""
    if run_diff_check and run_validate:
        mode = "diff+validate"
    elif run_validate:
        mode = "validate"
    else:
        mode = "diff"

    normalized_reason = (approval_reason or "").strip()

    try:
        cfg = load_cldd_config(repo_root, config_path=config_path)
    except ClddConfigError as exc:
        return _build_report(
            passed=False,
            mode=mode,
            error_message=str(exc),
            allow_canon_edit=allow_canon_edit,
            approval_reason="",
            committed_only=committed_only,
            diff_executed=False,
            validate_executed=False,
            summary=f"cldd.yml の読み込みに失敗しました: {exc}",
        )

    spec_cfg = cfg["spec"]
    canon_dir = normalize_path(canon_dir_override or spec_cfg["canon_dir"])
    canon_prefix = f"{canon_dir}/"
    canon_draft_dir = normalize_path(spec_cfg["canon_draft_dir"])
    canon_subdirs = (
        list(canon_subdirs_override)
        if canon_subdirs_override is not None
        else list(spec_cfg["canon_subdirs"])
    )
    forbidden_variant_dirs = [
        normalize_path(spec_cfg["basic_design_dir"]),
        normalize_path(spec_cfg["detailed_design_dir"]),
    ]
    req_id_pattern = id_pattern_override or spec_cfg["requirement_id_pattern"]
    default_branch = cfg["project"]["default_branch"]

    canon_edit_guidance = (
        f"原典（{canon_prefix}）は人間のみ編集可（AI エージェントによる直接編集および "
        "--allow-canon-edit の自己判断使用は禁止）。"
        f"改定提案は {canon_draft_dir}/ へ差分 RFC として出力し、人間の査読・承認を得ること。"
    )

    canon_edit_approved = False
    if allow_canon_edit:
        env_confirmed = (
            is_human_approval_env_set()
            if human_approval_confirmed is None
            else bool(human_approval_confirmed)
        )
        missing_reqs: List[str] = []
        if not env_confirmed:
            missing_reqs.append(f"環境変数 {HUMAN_CANON_APPROVAL_ENV}=1")
        if not normalized_reason:
            missing_reqs.append('--approval-reason "<人間承認証跡>"')
        if missing_reqs:
            err_msg = (
                "[人間専用オプション / AI エージェント使用禁止] "
                "--allow-canon-edit の単独使用はブロックされました。"
                f"不足要件: {', '.join(missing_reqs)}。"
                "AI エージェントが自己判断で --allow-canon-edit を使用して "
                "verify_loop.py --full を代替・回避することは禁止されています。"
                f"未承認の原典改定は '{canon_draft_dir}/' へ差分 RFC として出力してください。"
            )
            return _build_report(
                passed=False,
                mode=mode,
                canon_dir=canon_dir,
                error_message=err_msg,
                allow_canon_edit=True,
                canon_edit_approved=False,
                approval_reason=normalized_reason,
                strict_guard_enforced=False,
                committed_only=committed_only,
                diff_executed=False,
                validate_executed=False,
                guidance=canon_edit_guidance,
                summary="--allow-canon-edit の人間承認要件を満たしていないため、原典保護検証に失敗しました。",
            )
        canon_edit_approved = True

    resolved_base_ref = ""
    resolved_base_commit = ""
    changed_entries: List[Dict[str, Any]] = []
    changed_canon_files: List[Dict[str, Any]] = []
    unauthorized_canon_edit = False
    warnings: List[str] = []
    guidance = ""

    if run_diff_check:
        if explicit_files is not None:
            unique_paths = sorted(
                {normalize_path(f) for f in explicit_files if normalize_path(f)}
            )
            changed_entries = [
                {"path": p, "status": "M", "sources": ["explicit"]}
                for p in unique_paths
            ]
        else:
            effective_base = base_ref if base_ref is not None else default_branch
            merge_base, res_ref, resolve_err = resolve_base_commit(
                repo_root=repo_root,
                base_ref=effective_base,
                prefer_origin_base=prefer_origin_base,
            )
            if resolve_err or not merge_base or not res_ref:
                err_msg = resolve_err or f"比較元 '{effective_base}' を解決できませんでした。"
                return _build_report(
                    passed=False,
                    mode=mode,
                    canon_dir=canon_dir,
                    error_message=err_msg,
                    allow_canon_edit=allow_canon_edit,
                    canon_edit_approved=canon_edit_approved,
                    approval_reason=normalized_reason if canon_edit_approved else "",
                    committed_only=committed_only,
                    diff_executed=False,
                    validate_executed=False,
                    summary=f"原典保護検証の前提解決に失敗しました: {err_msg}",
                )
            resolved_base_ref = res_ref
            resolved_base_commit = merge_base

            entries, diff_err = collect_changed_entries(
                repo_root=repo_root,
                base_commit=merge_base,
                include_working=not committed_only,
            )
            if diff_err or entries is None:
                err_msg = diff_err or "差分ファイル一覧の取得に失敗しました。"
                return _build_report(
                    passed=False,
                    mode=mode,
                    canon_dir=canon_dir,
                    error_message=err_msg,
                    resolved_base_ref=resolved_base_ref,
                    resolved_base_commit=resolved_base_commit,
                    allow_canon_edit=allow_canon_edit,
                    canon_edit_approved=canon_edit_approved,
                    approval_reason=normalized_reason if canon_edit_approved else "",
                    committed_only=committed_only,
                    diff_executed=False,
                    validate_executed=False,
                    summary=f"原典保護検証の差分取得に失敗しました: {err_msg}",
                )
            changed_entries = entries

        changed_canon_files = [
            e for e in changed_entries if is_canon_path(e["path"], canon_dir)
        ]
        if changed_canon_files:
            if allow_canon_edit and canon_edit_approved:
                warnings.append(
                    f"[HUMAN-ONLY] --allow-canon-edit により {canon_prefix} 配下の変更 "
                    f"{len(changed_canon_files)} 件を明示許可しました "
                    f"(承認証跡: {normalized_reason})。"
                )
            else:
                unauthorized_canon_edit = True
                guidance = canon_edit_guidance

    scanned_file_count = 0
    total_requirement_ids = 0
    unique_requirement_ids = 0
    validation_errors: List[Dict[str, Any]] = []

    if run_validate:
        val_result = validate_canon_directory(
            repo_root,
            canon_dir=canon_dir,
            canon_subdirs=canon_subdirs,
            forbidden_variant_dirs=forbidden_variant_dirs,
            requirement_id_pattern=req_id_pattern,
        )
        scanned_file_count = val_result["scanned_file_count"]
        total_requirement_ids = val_result["total_requirement_ids"]
        unique_requirement_ids = val_result["unique_requirement_ids"]
        validation_errors = val_result["errors"]

    passed = (not unauthorized_canon_edit) and (len(validation_errors) == 0)

    summary_parts: List[str] = []
    if run_diff_check:
        if unauthorized_canon_edit:
            summary_parts.append(f"原典無断改変検出: {len(changed_canon_files)}件")
        elif changed_canon_files and allow_canon_edit:
            summary_parts.append(f"原典変更明示許可: {len(changed_canon_files)}件")
        else:
            summary_parts.append("原典無断改変: 0件")
    if run_validate:
        summary_parts.append(
            f"原典整合検証(ファイル: {scanned_file_count}件, "
            f"要件ID: {unique_requirement_ids}件, 違反: {len(validation_errors)}件)"
        )

    prefix = "原典保護・整合検証合格" if passed else "原典保護・整合検証に失敗しました"
    summary = f"{prefix} ({' / '.join(summary_parts)})。"

    strict_guard_enforced = bool(
        run_diff_check
        and not allow_canon_edit
        and not committed_only
        and explicit_files is None
        and canon_dir_override is None
        and canon_subdirs_override is None
        and id_pattern_override is None
    )

    return _build_report(
        passed=passed,
        mode=mode,
        canon_dir=canon_dir,
        resolved_base_ref=resolved_base_ref,
        resolved_base_commit=resolved_base_commit,
        allow_canon_edit=allow_canon_edit,
        canon_edit_approved=canon_edit_approved,
        approval_reason=normalized_reason if canon_edit_approved else "",
        strict_guard_enforced=strict_guard_enforced,
        committed_only=committed_only,
        diff_executed=run_diff_check,
        validate_executed=run_validate,
        changed_file_count=len(changed_entries),
        changed_canon_files=changed_canon_files,
        unauthorized_canon_edit=unauthorized_canon_edit,
        scanned_file_count=scanned_file_count,
        total_requirement_ids=total_requirement_ids,
        unique_requirement_ids=unique_requirement_ids,
        validation_errors=validation_errors,
        warnings=warnings,
        guidance=guidance,
        summary=summary,
    )


def print_text_report(report: Dict[str, Any]) -> None:
    """Print human-readable report."""
    canon_prefix = f"{report['canon_dir']}/" if report.get("canon_dir") else "canon/"
    print("=" * 72)
    print(f"原典（Canon）保護・整合検証結果 (モード: {report['mode']})")
    print("=" * 72)

    if report["error_message"]:
        print(f"[ERROR] {report['error_message']}")
        if report.get("guidance"):
            print(f"[GUIDE] {report['guidance']}")
        return

    if report["diff_executed"]:
        if report["resolved_base_ref"]:
            scope = "base...HEAD のみ" if report["committed_only"] else "base...HEAD + 作業ツリー"
            print(
                f"比較ベース         : {report['resolved_base_ref']} "
                f"({report['resolved_base_commit'][:12]}) [{scope}]"
            )
        print(f"原典変更ファイル数 : {report['changed_canon_count']}件")

        if report["unauthorized_canon_edit"]:
            print()
            print(f"[FAIL] 確定済み原典（{canon_prefix}）への無断改変を検出しました:")
            for item in report["changed_canon_files"]:
                sources = ",".join(item.get("sources", []))
                print(f"  - [{item['status']}] {item['path']} ({sources})")
            print()
            print(f"[GUIDE] {report['guidance']}")
        elif report["changed_canon_files"] and report["allow_canon_edit"]:
            print()
            reason_suffix = (
                f" (承認証跡: {report['approval_reason']})"
                if report.get("approval_reason")
                else ""
            )
            print(
                "[WARN] [HUMAN-ONLY] --allow-canon-edit 指定により以下の原典変更を明示許可しました"
                f"{reason_suffix}:"
            )
            for item in report["changed_canon_files"]:
                print(f"  - [{item['status']}] {item['path']}")
        else:
            print(f"[OK] 確定済み原典（{canon_prefix}）への変更はありません。")

    if report["validate_executed"]:
        if report["diff_executed"]:
            print()
        print(f"検証対象原典ファイル数 : {report['scanned_file_count']}件")
        print(
            f"検出要件 ID 数         : {report['total_requirement_ids']}件 "
            f"(一意: {report['unique_requirement_ids']}件)"
        )
        print(f"整合検証エラー数       : {report['validation_error_count']}件")

        if report["validation_errors"]:
            print()
            print("[FAIL] 原典整合検証で以下の違反を検出しました:")
            for err in report["validation_errors"]:
                loc = f"{err['file']}:{err['line']}" if err.get("line", 0) > 0 else err["file"]
                print(f"  - [{err['rule_id']}] {loc} -> {err['message']}")
        else:
            print("[OK] 要件 ID 書式・重複・逆向きリンク禁止・階層規約のすべてに適合しています。")

    print()
    status_label = "PASS" if report["passed"] else "FAIL"
    print(f"[{status_label}] {report['summary']}")


def build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser."""
    parser = argparse.ArgumentParser(
        description=(
            "確定済み原典（Canon）の無断改変検知およびフォーマット・ID・構造整合検証を行います。"
            "（--allow-canon-edit は人間専用であり AI エージェントの自己判断使用は禁止）"
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "--base",
        default=None,
        help="git diff の比較ベースブランチ/コミット (既定: cldd.yml の project.default_branch。--validate 単独時は省略)",
    )
    parser.add_argument(
        "--prefer-origin-base",
        action="store_true",
        help="--base 解決時にローカルブランチより origin/<base> を優先する",
    )
    parser.add_argument(
        "--committed-only",
        action="store_true",
        help="作業ツリーの未コミット差分を含めず base...HEAD のみ検査する",
    )
    parser.add_argument(
        "--allow-canon-edit",
        action="store_true",
        help=(
            "[人間専用 / AI エージェント使用禁止] 人間の開発オーナーが確定済み原典を意図的に編集・確定する作業専用。"
            f"単独指定は無効であり、環境変数 {HUMAN_CANON_APPROVAL_ENV}=1 および --approval-reason の両方が必要。"
            "AI エージェントが自己判断で使用して verify_loop.py --full を代替・回避することは禁止"
        ),
    )
    parser.add_argument(
        "--approval-reason",
        default=None,
        help="[人間専用] --allow-canon-edit 指定時に必須となる人間承認の証跡（承認者・対象 RFC/Issue・承認根拠等）",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="原典配下の要件 ID 書式・重複・逆向きリンク禁止・ディレクトリ階層規約を検証する",
    )
    parser.add_argument(
        "--files",
        nargs="+",
        default=None,
        help="git diff の代わりに差分検査対象の相対ファイルパスを直接指定する",
    )
    parser.add_argument(
        "--canon-dir",
        default=None,
        help="原典ディレクトリパスを上書き指定する (既定: cldd.yml の spec.canon_dir)",
    )
    parser.add_argument(
        "--canon-subdirs",
        nargs="+",
        default=None,
        help="許可される原典サブディレクトリ一覧を上書き指定する (既定: cldd.yml の spec.canon_subdirs)",
    )
    parser.add_argument(
        "--id-pattern",
        default=None,
        help="要件 ID の正規表現を上書き指定する (既定: cldd.yml の spec.requirement_id_pattern)",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="検証対象のリポジトリルートを指定する (省略時は自動解決)",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="cldd.yml のパスを明示指定する",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="構造化 JSON 形式で結果を出力する",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    repo_root = resolve_repo_root(args.repo_root)

    run_validate = bool(args.validate)
    run_diff_check = (
        (not run_validate)
        or (args.base is not None)
        or (args.files is not None)
        or bool(args.allow_canon_edit)
        or bool(args.committed_only)
        or bool(args.prefer_origin_base)
    )

    report = run_check(
        repo_root=repo_root,
        base_ref=args.base,
        prefer_origin_base=args.prefer_origin_base,
        committed_only=args.committed_only,
        allow_canon_edit=args.allow_canon_edit,
        approval_reason=args.approval_reason,
        run_diff_check=run_diff_check,
        run_validate=run_validate,
        explicit_files=args.files,
        config_path=args.config,
        canon_dir_override=args.canon_dir,
        canon_subdirs_override=args.canon_subdirs,
        id_pattern_override=args.id_pattern,
    )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_text_report(report)

    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
