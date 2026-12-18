#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Specification Sync & Integrity Checker (core/tools/check_spec_sync.py).

Detects missing specification updates corresponding to changed source code files
based on `spec_map.json`, and validates `spec_map.json`, optional `toc.yml`
(only when present under `spec.root`), and Markdown relative links.

All paths and defaults (`spec.root`, `spec.canon_dir`, `spec.canon_draft_dir`,
`spec.spec_map`, `spec.link_check_targets`, `project.default_branch`) are
dynamically loaded from `cldd.yml` via `cldd_config.load_cldd_config()`.
"""

from __future__ import annotations

import argparse
from functools import lru_cache
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from cldd_config import ClddConfigError, load_cldd_config  # noqa: E402

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_INLINE_CODE_RE = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_MARKDOWN_LINK_RE = re.compile(r"\[[^\]]*\]\(([^()\n]*(?:\([^()\n]*\)[^()\n]*)*)\)")
_LINK_TITLE_RE = re.compile(r'\s+(?:"[^"]*"|\'[^\']*\'|\([^)]*\))\s*$')
_PLACEHOLDER_RE = re.compile(r"<[^<>]+>")
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]+:")
_YAML_BLOCK_SCALAR_RE = re.compile(
    r"^(\s*(?:-\s+)?)[^:#\s][^:]*:\s*[|>][+-]?\d*(?:\s+#.*)?$"
)
_YAML_BLOCK_SCALAR_VALUE_RE = re.compile(r"^[|>][+-]?\d*(?:\s+#.*)?$")
_YAML_HREF_RE = re.compile(r"^(\s*(?:-\s+)?)href\s*:\s*(.*)$")
_YAML_INLINE_COMMENT_RE = re.compile(r"\s+#.*$")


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


def is_under_dir(path_str: str, dir_str: str) -> bool:
    """Return True if `path_str` equals `dir_str` or is nested under `dir_str/`."""
    norm = normalize_path(path_str)
    d_norm = normalize_path(dir_str)
    if not d_norm:
        return False
    return norm == d_norm or norm.startswith(f"{d_norm}/")


def is_canon_sync_excluded(
    path_str: str,
    excluded_dirs: Sequence[str],
) -> bool:
    """Return True if path is under Canon or Canon-draft directories excluded from auto-sync."""
    return any(is_under_dir(path_str, d) for d in excluded_dirs if normalize_path(d))


@lru_cache(maxsize=512)
def _compile_glob_pattern(norm_pattern: str) -> re.Pattern[str]:
    """Compile a normalized POSIX glob pattern into a strict path-aware regex."""
    out: List[str] = [r"\A"]
    i = 0
    n = len(norm_pattern)
    while i < n:
        if norm_pattern.startswith("**/", i):
            out.append("(?:.+/)?")
            i += 3
        elif norm_pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif norm_pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif norm_pattern[i] == "?":
            out.append("[^/]")
            i += 1
        elif norm_pattern[i] == "[":
            j = i + 1
            if j < n and norm_pattern[j] in ("!", "^"):
                j += 1
            if j < n and norm_pattern[j] == "]":
                j += 1
            while j < n and norm_pattern[j] != "]":
                j += 1
            if j >= n:
                out.append(re.escape("["))
                i += 1
            else:
                body = norm_pattern[i + 1 : j]
                if body.startswith("!"):
                    body = "^" + body[1:]
                if body.startswith("^"):
                    if "/" not in body[1:]:
                        body = "^/" + body[1:]
                else:
                    body = body.replace("/", "")
                out.append(f"[{body}]" if body else "(?!)")
                i = j + 1
        else:
            out.append(re.escape(norm_pattern[i]))
            i += 1
    out.append(r"\Z")
    return re.compile("".join(out))


def match_pattern(file_path: str, pattern: str) -> bool:
    """Match a POSIX path against a glob pattern (`*` does not cross `/`, multiple `**` supported)."""
    norm_path = normalize_path(file_path)
    norm_pattern = normalize_path(pattern)
    if not norm_pattern:
        return False
    return _compile_glob_pattern(norm_pattern).match(norm_path) is not None


def matches_entry(file_path: str, entry: Dict[str, Any]) -> bool:
    """Return True if `file_path` matches `code_patterns` and none of `exclude_patterns`."""
    patterns = entry.get("code_patterns") or []
    excludes = entry.get("exclude_patterns") or []
    return any(match_pattern(file_path, pat) for pat in patterns) and not any(
        match_pattern(file_path, pat) for pat in excludes
    )


def load_spec_map(path: Path) -> Dict[str, Any]:
    """Load spec_map.json; raises FileNotFoundError or ValueError on error."""
    if not path.is_file():
        raise FileNotFoundError(f"spec_map.json が見つかりません: {path}")
    with path.open("r", encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"spec_map.json のルートは JSON オブジェクトである必要があります: {path}")
    return data


def run_git(args: Sequence[str], repo_root: Path) -> Tuple[int, List[str], str]:
    """Run git command with UTF-8 output and core.quotepath=false."""
    cmd = ["git", "-c", "core.quotepath=false", *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(repo_root.resolve()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, [], str(exc)
    lines = [normalize_path(line) for line in proc.stdout.splitlines() if line.strip()]
    return proc.returncode, lines, proc.stderr.strip()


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
        rc, lines, err = run_git(["rev-parse", "--verify", "--quiet", spec], repo_root)
        if rc == 0 and lines:
            resolved_commit = lines[0]
            resolved_ref = name
            break
        if err:
            last_err = err

    if not resolved_commit or not resolved_ref:
        detail = f" ({last_err})" if last_err else ""
        return None, None, f"比較元 '{base_ref}' を解決できませんでした。{detail}"

    mb_rc, mb_lines, _ = run_git(["merge-base", resolved_commit, "HEAD"], repo_root)
    if mb_rc == 0 and mb_lines:
        return mb_lines[0], resolved_ref, None
    return resolved_commit, resolved_ref, None


def collect_changed_files(
    base_ref: str,
    include_working: bool,
    repo_root: Path,
    *,
    prefer_origin_base: bool = False,
) -> Tuple[Optional[List[str]], str, Optional[str]]:
    """Collect changed files from merge-base..HEAD and optionally working tree.

    Returns (changed_files, resolved_base_ref, error_message).
    """
    merge_base, resolved_ref, resolve_err = resolve_base_commit(
        repo_root=repo_root,
        base_ref=base_ref,
        prefer_origin_base=prefer_origin_base,
    )
    if resolve_err or not merge_base or not resolved_ref:
        return None, "", resolve_err or f"比較元 '{base_ref}' を解決できませんでした。"

    changed: Set[str] = set()
    rc, diff_lines, err = run_git(
        ["diff", "--name-only", "--no-renames", f"{merge_base}..HEAD"], repo_root
    )
    if rc != 0:
        return None, resolved_ref, f"差分取得に失敗しました: {err}"
    changed.update(diff_lines)

    if include_working:
        for git_args in (
            ["diff", "--name-only", "--no-renames", "--cached"],
            ["diff", "--name-only", "--no-renames"],
            ["ls-files", "--others", "--exclude-standard"],
        ):
            rc_w, lines_w, _ = run_git(git_args, repo_root)
            if rc_w == 0:
                changed.update(lines_w)

    return sorted(changed), resolved_ref, None


def validate_spec_map(
    spec_map: Dict[str, Any],
    repo_root: Path,
) -> List[str]:
    """Verify that all specification files referenced in spec_map.json exist."""
    root = repo_root.resolve()
    missing: List[str] = []
    seen: Set[str] = set()

    for entry in spec_map.get("mappings", []):
        for key in ("primary_specs", "related_specs"):
            for spec_path in entry.get(key, []):
                norm = normalize_path(spec_path)
                if not norm or norm in seen:
                    continue
                seen.add(norm)
                if not (root / norm).exists():
                    missing.append(norm)

    return sorted(missing)


def extract_local_link_target(raw_target: str) -> Optional[str]:
    """Extract local relative path from Markdown link target; None for URLs/anchors/placeholders."""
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


def _is_path_within(path: Path, base_dir: Path) -> bool:
    try:
        path.resolve().relative_to(base_dir.resolve())
        return True
    except ValueError:
        return False


def _relative_posix(path: Path, base_dir: Path) -> str:
    try:
        return path.relative_to(base_dir).as_posix()
    except ValueError:
        return path.as_posix()


def _parse_yaml_scalar(raw_value: str) -> str:
    val = raw_value.strip()
    if not val:
        return ""

    if val[0] == '"':
        chars: List[str] = []
        escaped = False
        for ch in val[1:]:
            if escaped:
                chars.append(ch)
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                return "".join(chars).strip()
            else:
                chars.append(ch)
        return "".join(chars).strip()

    if val[0] == "'":
        chars = []
        i = 1
        while i < len(val):
            ch = val[i]
            if ch == "'":
                if i + 1 < len(val) and val[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                return "".join(chars).strip()
            chars.append(ch)
            i += 1
        return "".join(chars).strip()

    if val.startswith("#"):
        return ""
    return _YAML_INLINE_COMMENT_RE.sub("", val).strip()


def _iter_toc_hrefs(toc_path: Path) -> Iterator[Tuple[int, str]]:
    """Extract (lineno, href) entries from an optional toc.yml using stdlib only."""
    text = toc_path.read_text(encoding="utf-8-sig", errors="replace")
    block_indent: Optional[int] = None

    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue

        indent = len(line) - len(line.lstrip(" "))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None

        if stripped.startswith("#"):
            continue

        m_href = _YAML_HREF_RE.match(line)
        if m_href:
            raw_val = m_href.group(2).strip()
            if _YAML_BLOCK_SCALAR_VALUE_RE.match(raw_val):
                block_indent = len(m_href.group(1))
                yield lineno, ""
                continue
            yield lineno, _parse_yaml_scalar(raw_val)
            continue

        m_block = _YAML_BLOCK_SCALAR_RE.match(line)
        if m_block:
            block_indent = len(m_block.group(1))


def validate_toc_yml(
    repo_root: Path,
    *,
    spec_root_rel: str = "設計",
    toc_rel_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate optional `<spec.root>/toc.yml` hrefs ONLY when the file exists."""
    root = repo_root.resolve()
    spec_root_norm = normalize_path(spec_root_rel)
    spec_root = (root / spec_root_norm).resolve()
    norm_toc_rel = normalize_path(toc_rel_path or f"{spec_root_norm}/toc.yml")
    toc_path = (root / norm_toc_rel).resolve()

    if not toc_path.is_file():
        return {
            "toc_path": norm_toc_rel,
            "exists": False,
            "checked_count": 0,
            "missing_hrefs": [],
            "duplicate_hrefs": [],
        }

    missing_hrefs: List[Dict[str, Any]] = []
    duplicate_hrefs: List[Dict[str, Any]] = []
    seen_hrefs: Dict[str, int] = {}
    checked_count = 0

    for lineno, raw_href in _iter_toc_hrefs(toc_path):
        if raw_href.startswith("//") or _SCHEME_RE.match(raw_href):
            continue

        checked_count += 1
        if not raw_href:
            missing_hrefs.append({
                "line": lineno,
                "href": "",
                "normalized_href": "",
                "resolved_path": "",
                "reason": "empty",
            })
            continue

        path_part = raw_href.split("#", 1)[0].split("?", 1)[0].strip()
        decoded = urllib.parse.unquote(path_part).strip().replace("\\", "/")
        if not decoded:
            missing_hrefs.append({
                "line": lineno,
                "href": raw_href,
                "normalized_href": "",
                "resolved_path": "",
                "reason": "empty",
            })
            continue

        if decoded.startswith("/"):
            resolved_target = (root / decoded.lstrip("/")).resolve()
        else:
            resolved_target = (toc_path.parent / decoded).resolve()

        in_spec_dir = _is_path_within(resolved_target, spec_root)
        resolved_rel = _relative_posix(resolved_target, root)
        if in_spec_dir:
            normalized_href = resolved_target.relative_to(spec_root).as_posix()
        else:
            normalized_href = resolved_rel

        if not in_spec_dir:
            missing_hrefs.append({
                "line": lineno,
                "href": raw_href,
                "normalized_href": normalized_href,
                "resolved_path": resolved_rel,
                "reason": "outside_spec_dir",
            })
        else:
            try:
                exists = resolved_target.exists()
            except OSError:
                exists = False
            if not exists:
                missing_hrefs.append({
                    "line": lineno,
                    "href": raw_href,
                    "normalized_href": normalized_href,
                    "resolved_path": resolved_rel,
                    "reason": "missing",
                })

        if normalized_href in seen_hrefs:
            duplicate_hrefs.append({
                "line": lineno,
                "first_line": seen_hrefs[normalized_href],
                "href": raw_href,
                "normalized_href": normalized_href,
            })
        else:
            seen_hrefs[normalized_href] = lineno

    missing_hrefs.sort(key=lambda item: (item["line"], item["href"]))
    duplicate_hrefs.sort(key=lambda item: (item["line"], item["href"]))

    return {
        "toc_path": norm_toc_rel,
        "exists": True,
        "checked_count": checked_count,
        "missing_hrefs": missing_hrefs,
        "duplicate_hrefs": duplicate_hrefs,
    }


def _collect_markdown_files(root: Path, target_dirs: Sequence[str]) -> List[Path]:
    md_files: List[Path] = []
    seen_files: Set[Path] = set()
    for dir_entry in target_dirs:
        norm_dir = normalize_path(dir_entry)
        if not norm_dir:
            continue
        candidate = (root / norm_dir).resolve()
        if not candidate.exists():
            continue
        if candidate.is_file():
            if candidate.suffix.lower() == ".md" and candidate not in seen_files:
                seen_files.add(candidate)
                md_files.append(candidate)
        else:
            for md_path in sorted(candidate.rglob("*.md")):
                resolved_md = md_path.resolve()
                if resolved_md not in seen_files:
                    seen_files.add(resolved_md)
                    md_files.append(resolved_md)
    return sorted(md_files)


def _iter_markdown_local_links(
    md_path: Path,
    root: Path,
) -> Iterator[Tuple[int, str, Path]]:
    text = md_path.read_text(encoding="utf-8-sig", errors="replace")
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

        for match in _MARKDOWN_LINK_RE.finditer(cleaned_line):
            raw_target = match.group(1)
            local_path = extract_local_link_target(raw_target)
            if local_path is None:
                continue

            if local_path.startswith("/"):
                resolved_target = (root / local_path.lstrip("/")).resolve()
            else:
                resolved_target = (md_path.parent / local_path).resolve()

            yield lineno, raw_target.strip(), resolved_target


def validate_markdown_links(
    repo_root: Path,
    target_dirs: Sequence[str],
) -> List[Dict[str, Any]]:
    """Validate local relative Markdown links across `target_dirs`."""
    root = repo_root.resolve()
    md_files = _collect_markdown_files(root, target_dirs)

    broken_links: List[Dict[str, Any]] = []
    for md_path in md_files:
        for lineno, raw_target, resolved_target in _iter_markdown_local_links(md_path, root):
            try:
                exists = resolved_target.exists()
            except OSError:
                exists = False

            if not exists:
                broken_links.append({
                    "source_file": _relative_posix(md_path, root),
                    "line": lineno,
                    "target": raw_target,
                    "resolved_path": _relative_posix(resolved_target, root),
                })

    broken_links.sort(key=lambda item: (item["source_file"], item["line"], item["target"]))
    return broken_links


def validate_outside_spec_links(
    repo_root: Path,
    *,
    spec_root_rel: str = "設計",
    target_dirs: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Detect relative links inside `spec.root` that point outside `spec.root`."""
    root = repo_root.resolve()
    spec_root_norm = normalize_path(spec_root_rel)
    spec_root = (root / spec_root_norm).resolve()
    if not spec_root.exists():
        return []

    dirs = list(target_dirs) if target_dirs is not None else [spec_root_norm]
    md_files = [
        md_path
        for md_path in _collect_markdown_files(root, dirs)
        if _is_path_within(md_path, spec_root)
    ]

    outside_links: List[Dict[str, Any]] = []
    for md_path in md_files:
        for lineno, raw_target, resolved_target in _iter_markdown_local_links(md_path, root):
            if not _is_path_within(resolved_target, spec_root):
                outside_links.append({
                    "source_file": _relative_posix(md_path, root),
                    "line": lineno,
                    "target": raw_target,
                    "resolved_path": _relative_posix(resolved_target, root),
                })

    outside_links.sort(key=lambda item: (item["source_file"], item["line"], item["target"]))
    return outside_links


def analyze_changes(
    changed_files: Sequence[str],
    spec_map: Dict[str, Any],
    *,
    spec_root_rel: str = "設計",
    canon_excluded_dirs: Sequence[str] = ("設計/原典", "設計/原典_draft"),
) -> Dict[str, Any]:
    """Compare changed files against spec_map.json and classify updated/missing specs."""
    ignore_patterns = spec_map.get("ignore_patterns", [])
    mappings = spec_map.get("mappings", [])
    normalized_changed = [normalize_path(f) for f in changed_files if normalize_path(f)]

    updated_specs = {
        f
        for f in normalized_changed
        if is_under_dir(f, spec_root_rel) and not is_canon_sync_excluded(f, canon_excluded_dirs)
    }
    code_files = [
        f
        for f in normalized_changed
        if not any(match_pattern(f, pat) for pat in ignore_patterns)
    ]

    matched_entries: List[Dict[str, Any]] = []
    unmapped_code_files: List[str] = []

    primary_to_triggers: Dict[str, Set[str]] = {}
    related_to_triggers: Dict[str, Set[str]] = {}

    for code_file in code_files:
        file_matched = False
        for entry in mappings:
            if matches_entry(code_file, entry):
                file_matched = True
                for spec in entry.get("primary_specs", []):
                    norm_spec = normalize_path(spec)
                    if norm_spec and not is_canon_sync_excluded(norm_spec, canon_excluded_dirs):
                        primary_to_triggers.setdefault(norm_spec, set()).add(code_file)
                for spec in entry.get("related_specs", []):
                    norm_spec = normalize_path(spec)
                    if norm_spec and not is_canon_sync_excluded(norm_spec, canon_excluded_dirs):
                        related_to_triggers.setdefault(norm_spec, set()).add(code_file)
        if not file_matched:
            unmapped_code_files.append(code_file)

    for entry in mappings:
        triggers = [f for f in code_files if matches_entry(f, entry)]
        if triggers:
            matched_entries.append({
                "id": entry.get("id", ""),
                "name": entry.get("name", ""),
                "triggered_by": sorted(triggers),
                "primary_specs": [
                    normalize_path(s)
                    for s in entry.get("primary_specs", [])
                    if normalize_path(s) and not is_canon_sync_excluded(s, canon_excluded_dirs)
                ],
                "related_specs": [
                    normalize_path(s)
                    for s in entry.get("related_specs", [])
                    if normalize_path(s) and not is_canon_sync_excluded(s, canon_excluded_dirs)
                ],
            })

    for spec in list(related_to_triggers.keys()):
        if spec in primary_to_triggers:
            del related_to_triggers[spec]

    primary_updated = sorted(s for s in primary_to_triggers if s in updated_specs)
    primary_missing = sorted(s for s in primary_to_triggers if s not in updated_specs)
    related_updated = sorted(s for s in related_to_triggers if s in updated_specs)
    related_missing = sorted(s for s in related_to_triggers if s not in updated_specs)

    return {
        "changed_files": normalized_changed,
        "code_files": code_files,
        "updated_specs": sorted(updated_specs),
        "matched_entries": matched_entries,
        "unmapped_code_files": sorted(unmapped_code_files),
        "primary_updated": [
            {"spec": s, "triggered_by": sorted(primary_to_triggers[s])}
            for s in primary_updated
        ],
        "primary_missing": [
            {"spec": s, "triggered_by": sorted(primary_to_triggers[s])}
            for s in primary_missing
        ],
        "related_updated": [
            {"spec": s, "triggered_by": sorted(related_to_triggers[s])}
            for s in related_updated
        ],
        "related_missing": [
            {"spec": s, "triggered_by": sorted(related_to_triggers[s])}
            for s in related_missing
        ],
    }


def _print_validation_text(
    val_report: Dict[str, Any],
    spec_root_rel: str,
    mapping_count: Optional[int] = None,
) -> None:
    if "missing_specs" in val_report:
        missing = val_report["missing_specs"]
        if missing:
            print("[ERROR] spec_map.json に存在しない仕様書パスが含まれています:")
            for m in missing:
                print(f"  - {m}")
        else:
            count_note = f" ({mapping_count} 件)" if mapping_count is not None else ""
            print(f"[OK] spec_map.json の全マッピング{count_note}の仕様書パスが実在します。")

    if val_report.get("toc_exists"):
        toc_path = val_report.get("toc_path", f"{spec_root_rel}/toc.yml")
        toc_missing = val_report.get("toc_missing_hrefs", [])
        toc_duplicates = val_report.get("toc_duplicate_hrefs", [])
        if toc_missing:
            print(f"[ERROR] {toc_path} に不正または存在しない href が {len(toc_missing)} 件含まれています:")
            reason_labels = {
                "missing": "存在しないパス",
                "outside_spec_dir": f"{spec_root_rel}/ 外のパス",
                "empty": "空の href",
            }
            for item in toc_missing:
                reason_label = reason_labels.get(item["reason"], item["reason"])
                print(
                    f"  - {toc_path}:{item['line']} -> {item['href']} "
                    f"(理由: {reason_label}, 解決先: {item['resolved_path']})"
                )
        if toc_duplicates:
            print(f"[ERROR] {toc_path} に重複した href が {len(toc_duplicates)} 件含まれています:")
            for item in toc_duplicates:
                print(
                    f"  - {toc_path}:{item['line']} -> {item['href']} "
                    f"(正規化パス: {item['normalized_href']}, 初出: {item['first_line']}行目)"
                )
        if not toc_missing and not toc_duplicates:
            print(
                f"[OK] {toc_path} の全 href ({val_report.get('toc_checked_count', 0)} 件) が実在し重複はありません。"
            )

    broken_links = val_report.get("broken_links", [])
    target_dirs = val_report.get("target_dirs", [])
    if broken_links:
        print(f"[ERROR] Markdown 相対リンク切れが {len(broken_links)} 件検出されました:")
        for item in broken_links:
            print(
                f"  - {item['source_file']}:{item['line']} -> {item['target']} "
                f"(解決先: {item['resolved_path']})"
            )
    else:
        print(f"[OK] Markdown 相対リンク切れは検出されませんでした (対象: {', '.join(target_dirs)})。")

    if val_report.get("outside_spec_links_checked"):
        outside_links = val_report.get("outside_spec_links", [])
        if outside_links:
            print(
                f"[ERROR] {spec_root_rel}/ 配下から {spec_root_rel}/ 外への相対リンクが "
                f"{len(outside_links)} 件検出されました:"
            )
            for item in outside_links:
                print(
                    f"  - {item['source_file']}:{item['line']} -> {item['target']} "
                    f"(解決先: {item['resolved_path']})"
                )
        else:
            print(f"[OK] {spec_root_rel}/ 配下から {spec_root_rel}/ 外への相対リンクは検出されませんでした。")


def print_text_report(
    result: Dict[str, Any],
    base_label: str,
    spec_map_rel: str,
) -> None:
    """Print human-readable sync report."""
    print("=" * 72)
    print(f"仕様書同期チェック結果 (対象: {base_label})")
    print("=" * 72)
    print(f"変更コードファイル数 : {len(result['code_files'])}")
    print(f"更新済み仕様書数     : {len(result['updated_specs'])}")
    print()

    if not result["code_files"]:
        print("[OK] 仕様書同期の対象となるコード変更はありません。")
        return

    if result["primary_updated"]:
        print("[OK] 更新済みの主要仕様書 (Primary):")
        for item in result["primary_updated"]:
            print(f"  - {item['spec']}")
        print()

    if result["primary_missing"]:
        print("[WARN] 未更新の主要仕様書 (Primary - 必ず影響有無を確認してください):")
        for item in result["primary_missing"]:
            triggers = ", ".join(item["triggered_by"])
            print(f"  - {item['spec']}")
            print(f"      トリガー: {triggers}")
        print()

    if result["related_updated"]:
        print("[OK] 更新済みの関連仕様書 (Related):")
        for item in result["related_updated"]:
            print(f"  - {item['spec']}")
        print()

    if result["related_missing"]:
        print("[INFO] 未更新の関連仕様書 (Related - 仕様・境界変更時のみ確認):")
        for item in result["related_missing"]:
            triggers = ", ".join(item["triggered_by"])
            print(f"  - {item['spec']}")
            print(f"      トリガー: {triggers}")
        print()

    if result["unmapped_code_files"]:
        print(f"[INFO] {spec_map_rel} 未登録の変更コードファイル:")
        for f in result["unmapped_code_files"]:
            print(f"  - {f}")
        print(f"  ※ 新規機能の場合は {spec_map_rel} への登録を検討してください。")
        print()

    if not result["primary_missing"]:
        print("[OK] 主要仕様書 (Primary) の更新漏れは検出されませんでした。")


def print_markdown_report(result: Dict[str, Any]) -> None:
    """Print Markdown checklist suitable for PR / Issue bodies."""
    print("### 更新対象の仕様書 / 仕様書同期結果")
    if (
        not result["primary_updated"]
        and not result["primary_missing"]
        and not result["related_updated"]
    ):
        print("- なし（仕様変更を伴わない内部変更のため）")
        return

    for item in result["primary_updated"]:
        print(f"- [x] `{item['spec']}`（更新済み）")
    for item in result["primary_missing"]:
        print(f"- [ ] `{item['spec']}`（要確認・更新または不要理由を記載）")
    for item in result["related_updated"]:
        print(f"- [x] `{item['spec']}`（関連・更新済み）")
    if result["related_missing"]:
        print("- 関連仕様書（影響時のみ確認）:")
        for item in result["related_missing"]:
            print(f"  - `{item['spec']}`")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="ソースコード変更に対応する設計仕様書の更新漏れおよびリンク整合性をチェックします。"
    )
    parser.add_argument(
        "--base",
        default=None,
        help="git diff の比較ベースブランチ/コミット (既定: cldd.yml の project.default_branch)",
    )
    parser.add_argument(
        "--prefer-origin-base",
        action="store_true",
        help="--base 解決時にローカルブランチより origin/<base> を優先する",
    )
    parser.add_argument(
        "--files",
        nargs="+",
        default=None,
        help="git diff の代わりに検査対象のファイルパスを直接指定する",
    )
    parser.add_argument(
        "--committed-only",
        action="store_true",
        help="作業ツリーの未コミット差分を含めず base...HEAD のみ検査する",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="spec_map.json 検証・任意 toc.yml 検証（存在時のみ）・Markdown 相対リンク切れ検証を実行する",
    )
    parser.add_argument(
        "--check-links",
        action="store_true",
        help="Markdown 相対リンク切れ検証のみ実行する",
    )
    parser.add_argument(
        "--check-outside-spec-links",
        action="store_true",
        help="spec.root 配下から spec.root 外への相対リンクも検証対象に含める（toc.yml 存在時は自動有効）",
    )
    parser.add_argument(
        "--link-dirs",
        nargs="+",
        default=None,
        help="Markdown リンク切れ検証の対象ディレクトリ/ファイルを上書き指定する (既定: cldd.yml の spec.link_check_targets)",
    )
    parser.add_argument(
        "--spec-map",
        default=None,
        help="spec_map.json のパスを上書き指定する (既定: cldd.yml の spec.spec_map)",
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
        "--strict",
        action="store_true",
        help="未更新の主要仕様書 (Primary) がある場合に終了コード 1 を返す",
    )
    parser.add_argument(
        "--markdown",
        action="store_true",
        help="Issue / PR 本文用の Markdown チェックリスト形式で出力する",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="結果を JSON 形式で出力する",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    repo_root = resolve_repo_root(args.repo_root)

    try:
        cfg = load_cldd_config(repo_root, config_path=args.config)
    except ClddConfigError as exc:
        if args.json:
            print(json.dumps({"passed": False, "valid": False, "error_message": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    spec_cfg = cfg["spec"]
    spec_root_rel = normalize_path(spec_cfg["root"])
    spec_map_rel = normalize_path(args.spec_map or spec_cfg["spec_map"])
    spec_map_path = (
        Path(args.spec_map).resolve()
        if args.spec_map and Path(args.spec_map).is_absolute()
        else (repo_root / spec_map_rel).resolve()
    )
    canon_excluded_dirs = (
        normalize_path(spec_cfg["canon_dir"]),
        normalize_path(spec_cfg["canon_draft_dir"]),
    )
    target_dirs = (
        list(args.link_dirs)
        if args.link_dirs is not None
        else list(spec_cfg["link_check_targets"])
    )
    default_branch = cfg["project"]["default_branch"]

    # Links-only mode
    if args.check_links and not args.validate:
        toc_exists = (repo_root / spec_root_rel / "toc.yml").is_file()
        check_outside = bool(args.check_outside_spec_links) or toc_exists
        broken_links = validate_markdown_links(repo_root=repo_root, target_dirs=target_dirs)
        outside_spec_links = (
            validate_outside_spec_links(
                repo_root=repo_root, spec_root_rel=spec_root_rel, target_dirs=target_dirs
            )
            if check_outside
            else []
        )
        is_valid = len(broken_links) == 0 and len(outside_spec_links) == 0
        payload = {
            "passed": is_valid,
            "valid": is_valid,
            "target_dirs": [normalize_path(d) for d in target_dirs],
            "broken_link_count": len(broken_links),
            "broken_links": broken_links,
            "outside_spec_links_checked": check_outside,
            "outside_spec_link_count": len(outside_spec_links),
            "outside_spec_links": outside_spec_links,
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            _print_validation_text(payload, spec_root_rel)
        return 0 if is_valid else 1

    try:
        spec_map = load_spec_map(spec_map_path)
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        if args.json:
            print(
                json.dumps(
                    {
                        "passed": False,
                        "valid": False,
                        "error_message": str(exc),
                        "spec_map": spec_map_rel,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    run_validate = bool(args.validate)
    run_sync = (
        (not run_validate)
        or bool(args.strict)
        or (args.base is not None)
        or (args.files is not None)
        or bool(args.committed_only)
        or bool(args.prefer_origin_base)
        or bool(args.markdown)
    )

    val_payload: Optional[Dict[str, Any]] = None
    val_passed = True
    if run_validate:
        missing = validate_spec_map(spec_map, repo_root=repo_root)
        toc_result = validate_toc_yml(repo_root=repo_root, spec_root_rel=spec_root_rel)
        toc_missing = toc_result["missing_hrefs"]
        toc_duplicates = toc_result["duplicate_hrefs"]
        toc_error_count = len(toc_missing) + len(toc_duplicates)
        broken_links = validate_markdown_links(repo_root=repo_root, target_dirs=target_dirs)
        check_outside = bool(args.check_outside_spec_links) or toc_result["exists"]
        outside_spec_links = (
            validate_outside_spec_links(
                repo_root=repo_root, spec_root_rel=spec_root_rel, target_dirs=target_dirs
            )
            if check_outside
            else []
        )
        val_passed = (
            len(missing) == 0
            and toc_error_count == 0
            and len(broken_links) == 0
            and len(outside_spec_links) == 0
        )
        val_payload = {
            "valid": val_passed,
            "spec_root": spec_root_rel,
            "spec_map": spec_map_rel,
            "missing_specs": missing,
            "toc_path": toc_result["toc_path"],
            "toc_exists": toc_result["exists"],
            "toc_checked_count": toc_result["checked_count"],
            "toc_missing_hrefs": toc_missing,
            "toc_duplicate_hrefs": toc_duplicates,
            "toc_error_count": toc_error_count,
            "target_dirs": [normalize_path(d) for d in target_dirs],
            "broken_link_count": len(broken_links),
            "broken_links": broken_links,
            "outside_spec_links_checked": check_outside,
            "outside_spec_link_count": len(outside_spec_links),
            "outside_spec_links": outside_spec_links,
        }

    # Validation-only mode
    if run_validate and not run_sync:
        assert val_payload is not None
        val_payload["passed"] = val_passed
        if args.json:
            print(json.dumps(val_payload, ensure_ascii=False, indent=2))
        else:
            _print_validation_text(
                val_payload, spec_root_rel, mapping_count=len(spec_map.get("mappings", []))
            )
        return 0 if val_passed else 1

    # Sync analysis (with optional validation combined)
    resolved_base_ref = ""
    if args.files is not None:
        changed_files = sorted({normalize_path(f) for f in args.files if normalize_path(f)})
        base_label = f"指定ファイル ({len(changed_files)} 件)"
    else:
        effective_base = args.base if args.base is not None else default_branch
        collected, resolved_base_ref, diff_err = collect_changed_files(
            effective_base,
            include_working=not args.committed_only,
            repo_root=repo_root,
            prefer_origin_base=args.prefer_origin_base,
        )
        if diff_err or collected is None:
            err_msg = diff_err or f"比較元 '{effective_base}' からの差分取得に失敗しました。"
            if args.json:
                print(
                    json.dumps(
                        {
                            "passed": False,
                            "valid": False,
                            "error_message": err_msg,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print(f"[ERROR] {err_msg}", file=sys.stderr)
            return 1
        changed_files = collected
        base_label = f"{resolved_base_ref}...HEAD" + (
            " + 作業ツリー" if not args.committed_only else ""
        )

    result = analyze_changes(
        changed_files,
        spec_map,
        spec_root_rel=spec_root_rel,
        canon_excluded_dirs=canon_excluded_dirs,
    )
    sync_passed = (not args.strict) or (len(result["primary_missing"]) == 0)
    overall_passed = sync_passed and val_passed

    output_obj: Dict[str, Any] = dict(result)
    output_obj["passed"] = overall_passed
    output_obj["resolved_base_ref"] = resolved_base_ref
    if val_payload is not None:
        output_obj["validation"] = val_payload
        output_obj["valid"] = val_payload["valid"]
        output_obj["missing_specs"] = val_payload["missing_specs"]
        output_obj["broken_link_count"] = val_payload["broken_link_count"]
        output_obj["broken_links"] = val_payload["broken_links"]
        output_obj["outside_spec_links_checked"] = val_payload["outside_spec_links_checked"]
        output_obj["outside_spec_link_count"] = val_payload["outside_spec_link_count"]
        output_obj["outside_spec_links"] = val_payload["outside_spec_links"]
        output_obj["toc_exists"] = val_payload["toc_exists"]
        output_obj["toc_error_count"] = val_payload["toc_error_count"]

    if args.json:
        print(json.dumps(output_obj, ensure_ascii=False, indent=2))
    elif args.markdown:
        print_markdown_report(result)
    else:
        print_text_report(result, base_label, spec_map_rel)
        if val_payload is not None:
            print()
            _print_validation_text(
                val_payload, spec_root_rel, mapping_count=len(spec_map.get("mappings", []))
            )

    return 0 if overall_passed else 1


if __name__ == "__main__":
    sys.exit(main())
