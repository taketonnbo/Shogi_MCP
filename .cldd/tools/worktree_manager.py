#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-Platform Git Worktree Manager (core/tools/worktree_manager.py).

Manages isolated git worktrees under `<worktree_dir>/issue-<N>` and
`<worktree_dir>/epic-<N>` with:
  - Actions: `create`, `list`, `remove`, `prune`
  - Max parallel slot enforcement (`loop.max_parallel` in cldd.yml)
  - Parent repository conflict guard (blocks `create` when main repo has
    in-progress merge/rebase/cherry-pick/revert/bisect markers such as MERGE_HEAD)
  - Branch naming convention check (`git.branch_types` in cldd.yml)
  - Structured JSON output (`--json`, `--json-out`)

Works on both Windows and POSIX with Python standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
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

from cldd_config import ClddConfigError, load_cldd_config  # noqa: E402

PARENT_CONFLICT_MARKERS: Tuple[str, ...] = (
    "MERGE_HEAD",
    "REBASE_HEAD",
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
)

ISSUE_DIR_RE = re.compile(r"^issue-(\d+)$", re.IGNORECASE)
EPIC_DIR_RE = re.compile(r"^epic-(\d+)(?:-[A-Za-z0-9._-]+)?$", re.IGNORECASE)


def run_git(args: Sequence[str], cwd: Path, timeout: int = 60) -> Tuple[int, str, str]:
    """Run git command with UTF-8 output."""
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotepath=false", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"git コマンドがタイムアウトしました ({timeout}s): git {' '.join(args)}"
    except OSError as exc:
        return 1, "", str(exc)


def normalize_path_key(path: Path | str) -> str:
    """Normalize a filesystem path for cross-platform equality/prefix comparison."""
    resolved = os.path.normcase(os.path.realpath(str(path)))
    return resolved.rstrip("\\/")


def resolve_main_repo_root(explicit_root: Optional[str] = None) -> Path:
    """Resolve the main (parent) git repository root even when invoked from a linked worktree."""
    base_dir = Path(explicit_root).resolve() if explicit_root else Path.cwd().resolve()
    if not base_dir.exists():
        raise RuntimeError(f"指定されたリポジトリパスが存在しません: {base_dir}")

    rc, out, _ = run_git(["rev-parse", "--git-common-dir"], cwd=base_dir, timeout=15)
    if rc == 0 and out.strip():
        raw_common = out.strip().splitlines()[0].strip()
        common_path = Path(raw_common)
        if not common_path.is_absolute():
            common_path = (base_dir / common_path).resolve()
        else:
            common_path = common_path.resolve()
        if common_path.name.lower() == ".git":
            return common_path.parent.resolve()

    rc_top, out_top, _ = run_git(["rev-parse", "--show-toplevel"], cwd=base_dir, timeout=15)
    if rc_top == 0 and out_top.strip():
        return Path(out_top.strip().splitlines()[0].strip()).resolve()

    raise RuntimeError(f"Git リポジトリを解決できませんでした: {base_dir}")


def resolve_main_git_dir(main_repo_root: Path) -> Path:
    """Return the `.git` directory of the main repository."""
    dot_git = main_repo_root / ".git"
    if dot_git.is_dir():
        return dot_git
    rc, out, _ = run_git(["rev-parse", "--git-common-dir"], cwd=main_repo_root, timeout=15)
    if rc == 0 and out.strip():
        p = Path(out.strip().splitlines()[0].strip())
        return p.resolve() if p.is_absolute() else (main_repo_root / p).resolve()
    return dot_git


def check_parent_repo_conflicts(main_repo_root: Path) -> List[str]:
    """Detect in-progress git conflict/operation markers in the parent repository."""
    git_dir = resolve_main_git_dir(main_repo_root)
    if not git_dir.is_dir():
        return []
    detected: List[str] = []
    for marker in PARENT_CONFLICT_MARKERS:
        if (git_dir / marker).exists():
            detected.append(marker)
    return detected


def _handle_remove_readonly(func: Any, path: str, _exc: Any) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        func(path)
    except OSError:
        raise


def remove_directory_safe(target_path: Path) -> bool:
    """Safely remove a directory tree, clearing read-only attributes if needed."""
    if not target_path.exists():
        return False
    if sys.version_info >= (3, 12):
        shutil.rmtree(target_path, onexc=_handle_remove_readonly)
    else:
        shutil.rmtree(target_path, onerror=_handle_remove_readonly)
    return True


def normalize_branch_input(branch: str) -> str:
    cleaned = branch.strip()
    for prefix in ("refs/heads/", "refs/remotes/origin/", "origin/"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break
    return cleaned


def validate_branch_name(
    branch_name: str,
    *,
    kind: str,
    number: int,
    allowed_branch_types: Sequence[str],
) -> Optional[str]:
    """Validate branch name against CLDD conventions. Returns error message or None."""
    if not branch_name or not branch_name.strip():
        example = f"epic/{number}-description" if kind == "epic" else f"feat/{number}-description"
        return f"create 実行時は --branch が必須です（例: {example}）。"

    if kind == "epic":
        pattern = rf"^epic/{number}-[A-Za-z0-9._-]+$"
        if not re.fullmatch(pattern, branch_name):
            return (
                f"Epic 統合ブランチ名 '{branch_name}' は規約 'epic/{number}-<slug>' に一致しません。"
            )
        return None

    types_clean = [t.strip() for t in allowed_branch_types if t.strip()]
    escaped = "|".join(re.escape(t) for t in types_clean)
    pattern = rf"^({escaped})/{number}-[A-Za-z0-9._-]+$"
    if not re.fullmatch(pattern, branch_name):
        return (
            f"ブランチ名 '{branch_name}' は規約 '<Type>/{number}-<slug>' に一致しません。"
            f"許可 <Type>: {', '.join(types_clean)}"
        )
    return None


def get_managed_worktrees(
    main_repo_root: Path,
    worktree_dir_rel: str = ".agent_worktrees",
) -> List[Dict[str, Any]]:
    """Return list of git-registered worktrees located inside `<main_repo_root>/<worktree_dir_rel>`."""
    worktrees_root = (main_repo_root / worktree_dir_rel).resolve()
    root_key = normalize_path_key(worktrees_root)
    prefix = root_key + os.sep

    rc, out, err = run_git(["worktree", "list", "--porcelain"], cwd=main_repo_root, timeout=30)
    if rc != 0:
        raise RuntimeError(f"git worktree list に失敗しました: {err.strip() or out.strip()}")

    raw_entries: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None

    for raw_line in out.splitlines():
        line = raw_line.strip()
        if not line:
            if current is not None:
                raw_entries.append(current)
                current = None
            continue
        if line.startswith("worktree "):
            if current is not None:
                raw_entries.append(current)
            current = {
                "path": str(Path(line[len("worktree "):].strip()).resolve()),
                "head": "",
                "branch": "",
                "detached": False,
                "prunable": False,
            }
        elif current is not None:
            if line.startswith("HEAD "):
                current["head"] = line[len("HEAD "):].strip()
            elif line.startswith("branch refs/heads/"):
                current["branch"] = line[len("branch refs/heads/"):].strip()
            elif line.startswith("branch "):
                current["branch"] = line[len("branch "):].strip()
            elif line == "detached":
                current["detached"] = True
            elif line.startswith("prunable"):
                current["prunable"] = True

    if current is not None:
        raw_entries.append(current)

    managed: List[Dict[str, Any]] = []
    for entry in raw_entries:
        entry_key = normalize_path_key(entry["path"])
        if not entry_key.startswith(prefix):
            continue

        wt_path = Path(entry["path"])
        leaf = wt_path.name
        wt_kind = "other"
        parsed_issue: Optional[int] = None
        parsed_epic: Optional[int] = None

        m_issue = ISSUE_DIR_RE.fullmatch(leaf)
        m_epic = EPIC_DIR_RE.fullmatch(leaf)
        if m_issue:
            wt_kind = "issue"
            parsed_issue = int(m_issue.group(1))
        elif m_epic:
            wt_kind = "epic"
            parsed_epic = int(m_epic.group(1))

        exists = wt_path.exists()
        is_dirty = False
        if exists:
            st_rc, st_out, _ = run_git(["status", "--porcelain"], cwd=wt_path, timeout=15)
            if st_rc == 0 and bool(st_out.strip()):
                is_dirty = True

        managed.append({
            "name": leaf,
            "kind": wt_kind,
            "issue_number": parsed_issue,
            "epic_number": parsed_epic,
            "path": str(wt_path),
            "branch": entry["branch"],
            "head": entry["head"],
            "detached": entry["detached"],
            "prunable": entry["prunable"],
            "exists": exists,
            "is_dirty": is_dirty,
        })

    return managed


def resolve_target(
    action_name: str,
    issue_number: Optional[int],
    epic_number: Optional[int],
) -> Dict[str, Any]:
    """Validate mutually exclusive --issue / --epic target specification."""
    has_issue = issue_number is not None and issue_number > 0
    has_epic = epic_number is not None and epic_number > 0

    if issue_number is not None and issue_number <= 0:
        raise RuntimeError(f"--issue には 1 以上の整数を指定してください: {issue_number}")
    if epic_number is not None and epic_number <= 0:
        raise RuntimeError(f"--epic には 1 以上の整数を指定してください: {epic_number}")
    if has_issue and has_epic:
        raise RuntimeError("--issue と --epic は同時に指定できません。どちらか一方のみを指定してください。")
    if not has_issue and not has_epic:
        raise RuntimeError(f"{action_name} 実行時は 1 以上の --issue または --epic のいずれかが必須です。")

    if has_epic:
        assert epic_number is not None
        return {
            "kind": "epic",
            "name": f"epic-{epic_number}",
            "number": epic_number,
            "issue_number": None,
            "epic_number": epic_number,
        }

    assert issue_number is not None
    return {
        "kind": "issue",
        "name": f"issue-{issue_number}",
        "number": issue_number,
        "issue_number": issue_number,
        "epic_number": None,
    }


def _emit_output(
    payload: Dict[str, Any],
    *,
    as_json: bool,
    json_out: Optional[str],
) -> None:
    json_text = json.dumps(payload, ensure_ascii=False, indent=2)
    if json_out:
        out_path = Path(json_out)
        if not out_path.is_absolute():
            out_path = (Path.cwd() / out_path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_text + "\n", encoding="utf-8")

    if as_json:
        print(json_text)
    else:
        print(f"[{payload['status']}] {payload['message']}")
        for wt in payload.get("worktrees") or []:
            dirty_label = "dirty" if wt.get("is_dirty") else "clean"
            print(f"  - {wt['name']} | {wt.get('branch') or '(detached)'} | {dirty_label} | {wt['path']}")


def resolve_and_validate_worktrees_root(
    main_repo_root: Path,
    worktree_dir_rel: str,
) -> Path:
    """Resolve `git.worktree_dir` and enforce that it is a strict safe subdirectory of `main_repo_root`."""
    raw = worktree_dir_rel.strip()
    if not raw:
        raise RuntimeError("git.worktree_dir は空でないリポジトリ内相対パスを指定してください。")

    main_root = main_repo_root.resolve()
    git_dir = resolve_main_git_dir(main_root).resolve()
    candidate_raw = main_root / raw

    if candidate_raw.is_symlink():
        raise RuntimeError(
            f"git.worktree_dir ({worktree_dir_rel!r}) にシンボリックリンクは指定できません。"
        )

    resolved = candidate_raw.resolve()
    if resolved == main_root:
        raise RuntimeError(
            f"git.worktree_dir ({worktree_dir_rel!r}) にリポジトリルート自身は指定できません。"
        )
    if not resolved.is_relative_to(main_root):
        raise RuntimeError(
            f"git.worktree_dir ({worktree_dir_rel!r}) がリポジトリルート外 ({resolved}) を指しています。"
        )
    if resolved == git_dir or resolved.is_relative_to(git_dir):
        raise RuntimeError(
            f"git.worktree_dir ({worktree_dir_rel!r}) に .git ディレクトリ配下は指定できません。"
        )
    rel_parts = resolved.relative_to(main_root).parts
    if any(part.lower() == ".git" for part in rel_parts):
        raise RuntimeError(
            f"git.worktree_dir ({worktree_dir_rel!r}) に .git を含むパスは指定できません。"
        )

    return resolved


def _is_safe_worktree_child(child: Path, worktrees_root: Path) -> bool:
    """Return True iff `child` is a non-symlink path strictly nested inside `worktrees_root`."""
    if child.is_symlink():
        return False
    try:
        resolved = child.resolve()
    except OSError:
        return False
    return resolved != worktrees_root and resolved.is_relative_to(worktrees_root)


def execute_action(
    action: str,
    *,
    issue_number: Optional[int] = None,
    epic_number: Optional[int] = None,
    branch_name: Optional[str] = None,
    base_branch: Optional[str] = None,
    max_parallel: Optional[int] = None,
    use_existing_branch: bool = False,
    force: bool = False,
    skip_fetch: bool = False,
    repo_root: Optional[str] = None,
    config_path: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    """Execute worktree action and return (payload, exit_code)."""
    resolved_repo_root_str = ""
    try:
        main_repo_root = resolve_main_repo_root(repo_root)
        resolved_repo_root_str = str(main_repo_root)
        cfg = load_cldd_config(main_repo_root, config_path=config_path)

        effective_max_parallel = (
            max_parallel if max_parallel is not None else int(cfg["loop"]["max_parallel"])
        )
        if effective_max_parallel < 1:
            raise RuntimeError(f"--max-parallel には 1 以上を指定してください: {effective_max_parallel}")

        worktree_dir_rel = cfg["git"]["worktree_dir"]
        allowed_branch_types = list(cfg["git"]["branch_types"])
        effective_base_branch = base_branch if base_branch is not None else cfg["project"]["default_branch"]
        worktrees_root = resolve_and_validate_worktrees_root(main_repo_root, worktree_dir_rel)

        if action == "list":
            worktrees = get_managed_worktrees(main_repo_root, worktree_dir_rel)
            active_count = len(worktrees)
            available_slots = max(0, effective_max_parallel - active_count)
            return (
                {
                    "action": "list",
                    "status": "OK",
                    "repo_root": resolved_repo_root_str,
                    "worktrees_root": str(worktrees_root),
                    "max_parallel": effective_max_parallel,
                    "active_count": active_count,
                    "available_slots": available_slots,
                    "worktrees": worktrees,
                    "message": (
                        f"稼働中ワークツリー: {active_count}/{effective_max_parallel} "
                        f"(空きスロット: {available_slots})"
                    ),
                },
                0,
            )

        if action == "create":
            target = resolve_target("create", issue_number, epic_number)

            # Parent repository conflict guard
            conflict_markers = check_parent_repo_conflicts(main_repo_root)
            if conflict_markers:
                markers_str = ", ".join(conflict_markers)
                return (
                    {
                        "action": "create",
                        "status": "PARENT_REPO_CONFLICT",
                        "repo_root": resolved_repo_root_str,
                        "conflict_markers": conflict_markers,
                        "error": (
                            f"親リポジトリで未完了の Git 操作 ({markers_str}) が進行中のため、"
                            "ワークツリー作成を中止しました。親リポジトリの状態を解消してから再実行してください。"
                        ),
                        "message": (
                            f"親リポジトリで未完了の Git 操作 ({markers_str}) が進行中のため、"
                            "ワークツリー作成を中止しました。"
                        ),
                    },
                    1,
                )

            if not branch_name or not branch_name.strip():
                example = (
                    f"epic/{target['epic_number']}-description"
                    if target["kind"] == "epic"
                    else f"feat/{target['issue_number']}-description"
                )
                raise RuntimeError(f"create 実行時は --branch が必須です（例: {example}）。")

            if not use_existing_branch:
                name_err = validate_branch_name(
                    branch_name.strip(),
                    kind=target["kind"],
                    number=target["number"],
                    allowed_branch_types=allowed_branch_types,
                )
                if name_err:
                    raise RuntimeError(name_err)

            existing_worktrees = get_managed_worktrees(main_repo_root, worktree_dir_rel)
            active_count = len(existing_worktrees)
            if active_count >= effective_max_parallel:
                raise RuntimeError(
                    f"最大並列数上限（{effective_max_parallel}）に達しているためワークツリーを作成できません"
                    f"（現在稼働中: {active_count} 件）。既存ワークツリーを削除してから再実行してください。"
                )

            target_path = (worktrees_root / target["name"]).resolve()
            if target_path.exists():
                raise RuntimeError(f"対象ワークツリーパスが既に存在します: {target_path}")

            worktrees_root.mkdir(parents=True, exist_ok=True)

            base_ref: Optional[str] = None
            if not use_existing_branch:
                norm_base = normalize_branch_input(effective_base_branch)
                if not norm_base:
                    raise RuntimeError("--base には空でないブランチ名を指定してください。")

                if not skip_fetch:
                    fetch_refspec = f"+refs/heads/{norm_base}:refs/remotes/origin/{norm_base}"
                    f_rc, _, f_err = run_git(
                        ["fetch", "origin", fetch_refspec], cwd=main_repo_root, timeout=60
                    )
                    if f_rc != 0:
                        raise RuntimeError(
                            f"git fetch origin {fetch_refspec} に失敗しました: {f_err.strip()}"
                        )
                    base_ref = f"origin/{norm_base}"
                    v_rc, _, _ = run_git(
                        ["rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}"],
                        cwd=main_repo_root,
                        timeout=15,
                    )
                    if v_rc != 0:
                        raise RuntimeError(f"派生元リファレンス '{base_ref}' が見つかりません。")
                else:
                    # Prefer origin/<base>, fallback to local <base> when --skip-fetch
                    for cand in (f"origin/{norm_base}", norm_base):
                        v_rc, _, _ = run_git(
                            ["rev-parse", "--verify", "--quiet", f"{cand}^{{commit}}"],
                            cwd=main_repo_root,
                            timeout=15,
                        )
                        if v_rc == 0:
                            base_ref = cand
                            break
                    if not base_ref:
                        raise RuntimeError(
                            f"派生元リファレンス 'origin/{norm_base}' または '{norm_base}' が見つかりません。"
                        )

                add_rc, add_out, add_err = run_git(
                    ["worktree", "add", "-b", branch_name.strip(), str(target_path), base_ref],
                    cwd=main_repo_root,
                    timeout=60,
                )
            else:
                add_rc, add_out, add_err = run_git(
                    ["worktree", "add", str(target_path), branch_name.strip()],
                    cwd=main_repo_root,
                    timeout=60,
                )

            if add_rc != 0:
                detail = (add_err.strip() + " " + add_out.strip()).strip()
                raise RuntimeError(f"git worktree add に失敗しました: {detail}")

            after_worktrees = get_managed_worktrees(main_repo_root, worktree_dir_rel)
            return (
                {
                    "action": "create",
                    "status": "CREATED",
                    "repo_root": resolved_repo_root_str,
                    "kind": target["kind"],
                    "name": target["name"],
                    "issue_number": target["issue_number"],
                    "epic_number": target["epic_number"],
                    "branch": branch_name.strip(),
                    "base_ref": base_ref,
                    "worktree_path": str(target_path),
                    "max_parallel": effective_max_parallel,
                    "active_count": len(after_worktrees),
                    "available_slots": max(0, effective_max_parallel - len(after_worktrees)),
                    "message": (
                        f"ワークツリーを作成しました: {target_path} "
                        f"(branch: {branch_name.strip()}, 稼働数: {len(after_worktrees)}/{effective_max_parallel})"
                    ),
                },
                0,
            )

        if action == "remove":
            target = resolve_target("remove", issue_number, epic_number)
            raw_target_path = worktrees_root / target["name"]
            if raw_target_path.is_symlink():
                raise RuntimeError(f"削除対象がシンボリックリンクのため安全のため中止しました: {raw_target_path}")
            target_path = raw_target_path.resolve()
            if target_path == worktrees_root or not target_path.is_relative_to(worktrees_root):
                raise RuntimeError(f"削除対象がワークツリー管理ディレクトリ外を指しています: {target_path}")

            rm_args = ["worktree", "remove"]
            if force:
                rm_args.append("--force")
            rm_args.append(str(target_path))

            rm_rc, rm_out, rm_err = run_git(rm_args, cwd=main_repo_root, timeout=60)
            if rm_rc != 0:
                managed = get_managed_worktrees(main_repo_root, worktree_dir_rel)
                target_key = normalize_path_key(target_path)
                is_registered = any(normalize_path_key(wt["path"]) == target_key for wt in managed)
                if (
                    not is_registered
                    and raw_target_path.exists()
                    and force
                    and _is_safe_worktree_child(raw_target_path, worktrees_root)
                ):
                    remove_directory_safe(target_path)
                else:
                    detail = (rm_err.strip() + " " + rm_out.strip()).strip()
                    raise RuntimeError(f"git worktree remove に失敗しました: {detail}")

            p_rc, _, p_err = run_git(["worktree", "prune"], cwd=main_repo_root, timeout=30)
            if p_rc != 0:
                raise RuntimeError(f"git worktree prune に失敗しました: {p_err.strip()}")

            if (
                force
                and raw_target_path.exists()
                and _is_safe_worktree_child(raw_target_path, worktrees_root)
            ):
                remove_directory_safe(target_path)

            after_worktrees = get_managed_worktrees(main_repo_root, worktree_dir_rel)
            return (
                {
                    "action": "remove",
                    "status": "REMOVED",
                    "repo_root": resolved_repo_root_str,
                    "kind": target["kind"],
                    "name": target["name"],
                    "issue_number": target["issue_number"],
                    "epic_number": target["epic_number"],
                    "worktree_path": str(target_path),
                    "max_parallel": effective_max_parallel,
                    "active_count": len(after_worktrees),
                    "available_slots": max(0, effective_max_parallel - len(after_worktrees)),
                    "message": (
                        f"ワークツリーを削除しました: {target_path} "
                        f"(残稼働数: {len(after_worktrees)}/{effective_max_parallel})"
                    ),
                },
                0,
            )

        if action == "prune":
            p_rc, _, p_err = run_git(["worktree", "prune"], cwd=main_repo_root, timeout=30)
            if p_rc != 0:
                raise RuntimeError(f"git worktree prune に失敗しました: {p_err.strip()}")

            managed = get_managed_worktrees(main_repo_root, worktree_dir_rel)
            registered_keys = {normalize_path_key(wt["path"]) for wt in managed}

            removed_orphans: List[str] = []
            failed_cleanups: List[Dict[str, str]] = []

            if worktrees_root.is_dir():
                for child in sorted(worktrees_root.iterdir()):
                    if child.is_symlink():
                        continue
                    if not child.is_dir():
                        continue
                    if not _is_safe_worktree_child(child, worktrees_root):
                        continue
                    child_key = normalize_path_key(child)
                    if child_key not in registered_keys:
                        try:
                            if remove_directory_safe(child):
                                removed_orphans.append(str(child.resolve()))
                        except OSError as exc:
                            failed_cleanups.append({"path": str(child.resolve()), "error": str(exc)})

            after_worktrees = get_managed_worktrees(main_repo_root, worktree_dir_rel)
            return (
                {
                    "action": "prune",
                    "status": "PRUNED",
                    "repo_root": resolved_repo_root_str,
                    "removed_orphans": removed_orphans,
                    "failed_cleanups": failed_cleanups,
                    "max_parallel": effective_max_parallel,
                    "active_count": len(after_worktrees),
                    "available_slots": max(0, effective_max_parallel - len(after_worktrees)),
                    "message": (
                        f"ワークツリーを整理しました（孤立ディレクトリ削除: {len(removed_orphans)} 件, "
                        f"削除スキップ: {len(failed_cleanups)} 件）"
                    ),
                },
                0,
            )

        raise RuntimeError(f"未知のアクションです: {action}")

    except (RuntimeError, ClddConfigError, OSError) as exc:
        msg = str(exc)
        return (
            {
                "action": action,
                "status": "ERROR",
                "repo_root": resolved_repo_root_str,
                "error": msg,
                "message": msg,
            },
            1,
        )


def build_arg_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--max-parallel", type=int, default=None, help="最大同時稼働ワークツリー数 (既定: cldd.yml)")
    common.add_argument("--repo-root", default=None, help="対象リポジトリルート (省略時は自動解決)")
    common.add_argument("--config", default=None, help="cldd.yml のパスを明示指定する")
    common.add_argument("--json", action="store_true", dest="as_json", help="構造化 JSON を標準出力へ出力する")
    common.add_argument("--json-out", default=None, help="構造化 JSON の出力先ファイルパス")

    parser = argparse.ArgumentParser(
        description="CLDD 並列ループ用ワークツリー管理 CLI (create / list / remove / prune)"
    )
    sub = parser.add_subparsers(dest="action", required=True)

    p_create = sub.add_parser("create", parents=[common], help="新しいワークツリーを作成する")
    p_create.add_argument("--issue", type=int, default=None, help="対象 Issue 番号 (--epic と排他)")
    p_create.add_argument("--epic", type=int, default=None, help="対象 Epic 番号 (--issue と排他)")
    p_create.add_argument("--branch", required=True, help="作業ブランチ名 (例: feat/12-desc, epic/1-desc)")
    p_create.add_argument("--base", default=None, help="派生元ベースブランチ (既定: cldd.yml の project.default_branch)")
    p_create.add_argument("--use-existing-branch", action="store_true", help="新規作成せず既存ブランチをチェックアウトする")
    p_create.add_argument("--skip-fetch", action="store_true", help="git fetch origin <base> をスキップする")

    sub.add_parser("list", parents=[common], help="稼働中の管理対象ワークツリー一覧を表示する")

    p_remove = sub.add_parser("remove", parents=[common], help="指定のワークツリーを削除する")
    p_remove.add_argument("--issue", type=int, default=None, help="対象 Issue 番号 (--epic と排他)")
    p_remove.add_argument("--epic", type=int, default=None, help="対象 Epic 番号 (--issue と排他)")
    p_remove.add_argument("--force", action="store_true", help="未コミット変更がある場合でも強制削除する")

    sub.add_parser("prune", parents=[common], help="git worktree prune および孤立ディレクトリの整理を行う")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    payload, exit_code = execute_action(
        args.action,
        issue_number=getattr(args, "issue", None),
        epic_number=getattr(args, "epic", None),
        branch_name=getattr(args, "branch", None),
        base_branch=getattr(args, "base", None),
        max_parallel=args.max_parallel,
        use_existing_branch=getattr(args, "use_existing_branch", False),
        force=getattr(args, "force", False),
        skip_fetch=getattr(args, "skip_fetch", False),
        repo_root=args.repo_root,
        config_path=args.config,
    )
    _emit_output(payload, as_json=args.as_json, json_out=args.json_out)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
