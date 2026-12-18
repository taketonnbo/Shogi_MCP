#!/usr/bin/env python3
"""Read-only branch audit script (local/remote branches, worktrees, and GitHub PRs).

Reads project.default_branch from cldd.yml when available so that merged-branch
detection, protected base branches, and local default-branch sync status work
across any repository layout (main / develop / custom default branch).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


BASE_PROTECTED_BRANCHES: set[str] = {"main", "develop", "master"}


def run_cmd(
    cmd: list[str],
    *,
    check: bool = True,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=check,
    )


def detect_repo_root(explicit_root: str | None = None) -> Path:
    if explicit_root:
        return Path(explicit_root).resolve()
    res = run_cmd(["git", "rev-parse", "--show-toplevel"], check=False)
    if res.returncode == 0 and res.stdout.strip():
        return Path(res.stdout.strip()).resolve()
    return Path.cwd().resolve()


def _find_cldd_config_module(repo_root: Path) -> Path | None:
    candidates = [
        repo_root / ".cldd" / "tools" / "cldd_config.py",
        repo_root / "core" / "tools" / "cldd_config.py",
    ]
    script_path = Path(__file__).resolve()
    for parent in script_path.parents:
        candidates.append(parent / ".cldd" / "tools" / "cldd_config.py")
        candidates.append(parent / "core" / "tools" / "cldd_config.py")
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def load_default_branch(repo_root: Path) -> str:
    """Load project.default_branch from cldd.yml via cldd_config.py (fallback: 'main').

    Raises ValueError / RuntimeError if cldd.yml exists but cannot be loaded or fails validation.
    """
    cldd_yml = repo_root / "cldd.yml"
    module_path = _find_cldd_config_module(repo_root)
    if module_path is None:
        if cldd_yml.is_file():
            raise RuntimeError(
                f"{cldd_yml} が存在しますが cldd_config.py が見つからないため読み込めませんでした。"
            )
        return "main"

    spec = importlib.util.spec_from_file_location("_cldd_config_audit_branches", module_path)
    if not spec or not spec.loader:
        if cldd_yml.is_file():
            raise RuntimeError(f"cldd_config.py ({module_path}) のロードに失敗しました。")
        return "main"

    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cfg = mod.load_cldd_config(repo_root)
    return str(cfg["project"]["default_branch"])


def get_protected_base_branches(default_branch: str) -> set[str]:
    protected = set(BASE_PROTECTED_BRANCHES)
    if default_branch:
        protected.add(default_branch)
    return protected


def resolve_base_ref(
    preferred: str | None,
    *,
    default_branch: str = "main",
    remote: str = "origin",
    cwd: Path | None = None,
) -> str:
    """Resolve the merge-base reference strictly without falling back to HEAD."""
    if preferred:
        res = run_cmd(
            ["git", "rev-parse", "--verify", "--quiet", f"{preferred}^{{commit}}"],
            check=False,
            cwd=cwd,
        )
        if res.returncode == 0:
            return preferred
        raise RuntimeError(
            f"指定されたベース参照 '{preferred}' を解決できませんでした。"
            "git fetch を実行するか正しい --base を指定してください。"
        )

    candidates = [
        (f"refs/remotes/{remote}/{default_branch}", f"{remote}/{default_branch}"),
        (f"refs/heads/{default_branch}", default_branch),
    ]
    for full_ref, display_ref in candidates:
        res = run_cmd(["git", "rev-parse", "--verify", "--quiet", full_ref], check=False, cwd=cwd)
        if res.returncode == 0:
            return display_ref
    raise RuntimeError(
        f"ベース参照 '{remote}/{default_branch}' および '{default_branch}' を解決できませんでした。"
        "git fetch を実行するか --base で明示指定してください。"
    )


def _resolve_commit_oid(ref: str, *, cwd: Path | None = None) -> str:
    res = run_cmd(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=cwd)
    return res.stdout.strip()


def is_ancestor(ref: str, base_ref: str, *, cwd: Path | None = None) -> bool:
    res = run_cmd(["git", "merge-base", "--is-ancestor", ref, base_ref], check=False, cwd=cwd)
    return res.returncode == 0


def get_worktrees(*, cwd: Path | None = None) -> list[dict[str, str]]:
    res = run_cmd(["git", "worktree", "list", "--porcelain"], cwd=cwd)
    worktrees: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in res.stdout.splitlines():
        if not line.strip():
            if current:
                worktrees.append(current)
                current = {}
            continue
        if line.startswith("worktree "):
            current["path"] = line[len("worktree ") :].strip()
        elif line.startswith("HEAD "):
            current["head"] = line[len("HEAD ") :].strip()
        elif line.startswith("branch "):
            ref = line[len("branch ") :].strip()
            prefix = "refs/heads/"
            current["branch"] = ref[len(prefix) :] if ref.startswith(prefix) else ref
        elif line == "detached":
            current["detached"] = "true"
    if current:
        worktrees.append(current)
    return worktrees


def get_current_branch(*, cwd: Path | None = None) -> str | None:
    res = run_cmd(["git", "symbolic-ref", "--short", "HEAD"], check=False, cwd=cwd)
    if res.returncode != 0:
        return None
    return res.stdout.strip() or None


def get_local_branches(*, cwd: Path | None = None) -> list[dict[str, Any]]:
    fmt = "%(refname:short)\x1f%(objectname:short)\x1f%(committerdate:iso-strict)\x1f%(upstream:short)\x1f%(upstream:track)\x1f%(subject)"
    res = run_cmd(["git", "for-each-ref", f"--format={fmt}", "refs/heads"], cwd=cwd)
    branches: list[dict[str, Any]] = []
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\x1f")
        if len(parts) < 6:
            continue
        name, sha, date, upstream, track, subject = parts[:6]
        branches.append(
            {
                "name": name,
                "sha": sha,
                "date": date,
                "upstream": upstream,
                "track": track,
                "subject": subject,
            }
        )
    return branches


def get_remote_branches(remote: str, *, cwd: Path | None = None) -> list[dict[str, Any]]:
    fmt = "%(refname:short)\x1f%(objectname:short)\x1f%(committerdate:iso-strict)\x1f%(subject)"
    res = run_cmd(["git", "for-each-ref", f"--format={fmt}", f"refs/remotes/{remote}"], cwd=cwd)
    branches: list[dict[str, Any]] = []
    prefix = f"{remote}/"
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\x1f")
        if len(parts) < 4:
            continue
        full_name, sha, date, subject = parts[:4]
        if full_name == f"{remote}/HEAD" or not full_name.startswith(prefix):
            continue
        short_name = full_name[len(prefix) :]
        branches.append(
            {
                "name": short_name,
                "remoteRef": full_name,
                "sha": sha,
                "date": date,
                "subject": subject,
            }
        )
    return branches


def get_default_branch_sync_status(
    base_commit: str,
    default_branch: str,
    *,
    cwd: Path | None = None,
) -> dict[str, Any]:
    local_ref = f"refs/heads/{default_branch}"
    has_local = (
        run_cmd(
            ["git", "rev-parse", "--verify", "--quiet", local_ref],
            check=False,
            cwd=cwd,
        ).returncode
        == 0
    )
    if not has_local:
        return {"branch": default_branch, "exists": False, "ahead": 0, "behind": 0}
    res = run_cmd(
        ["git", "rev-list", "--left-right", "--count", f"{local_ref}...{base_commit}"],
        check=False,
        cwd=cwd,
    )
    if res.returncode != 0:
        return {
            "branch": default_branch,
            "exists": True,
            "ahead": 0,
            "behind": 0,
            "error": res.stderr.strip(),
        }
    parts = res.stdout.strip().split()
    ahead = int(parts[0]) if len(parts) >= 1 else 0
    behind = int(parts[1]) if len(parts) >= 2 else 0
    return {"branch": default_branch, "exists": True, "ahead": ahead, "behind": behind}


def get_open_prs(*, cwd: Path | None = None) -> tuple[list[dict[str, Any]], str | None]:
    try:
        res = run_cmd(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "open",
                "--limit",
                "200",
                "--json",
                "number,title,headRefName,baseRefName,isDraft,url",
            ],
            check=False,
            cwd=cwd,
        )
    except OSError as exc:
        return [], f"gh CLI の実行に失敗しました: {exc}"
    if res.returncode != 0:
        return [], res.stderr.strip() or "gh pr list failed"
    try:
        return json.loads(res.stdout or "[]"), None
    except json.JSONDecodeError as exc:
        return [], f"JSON parse error: {exc}"


def get_prs_for_head(branch_name: str, *, cwd: Path | None = None) -> list[dict[str, Any]]:
    try:
        res = run_cmd(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "all",
                "--head",
                branch_name,
                "--limit",
                "20",
                "--json",
                "number,state,mergedAt,baseRefName,title,url",
            ],
            check=False,
            cwd=cwd,
        )
    except OSError:
        return []
    if res.returncode != 0:
        return []
    try:
        return json.loads(res.stdout or "[]")
    except json.JSONDecodeError:
        return []


def build_report(
    base_ref: str | None,
    remote: str,
    skip_gh: bool,
    *,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    root = repo_root.resolve() if repo_root is not None else detect_repo_root()
    default_branch = load_default_branch(root)
    resolved_base = resolve_base_ref(
        base_ref,
        default_branch=default_branch,
        remote=remote,
        cwd=root,
    )
    base_oid = _resolve_commit_oid(resolved_base, cwd=root)
    protected_bases = get_protected_base_branches(default_branch)

    current_branch = get_current_branch(cwd=root)
    worktrees = get_worktrees(cwd=root)
    worktree_branches: dict[str, str] = {}
    for wt in worktrees:
        b = wt.get("branch")
        if b:
            worktree_branches[b] = wt.get("path", "")

    open_prs: list[dict[str, Any]] = []
    gh_warning: str | None = None
    if not skip_gh:
        open_prs, gh_warning = get_open_prs(cwd=root)

    open_pr_heads: dict[str, list[dict[str, Any]]] = {}
    open_pr_bases: dict[str, list[dict[str, Any]]] = {}
    for pr in open_prs:
        head = pr.get("headRefName", "")
        base = pr.get("baseRefName", "")
        if head:
            open_pr_heads.setdefault(head, []).append(pr)
        if base:
            open_pr_bases.setdefault(base, []).append(pr)

    local_branches = get_local_branches(cwd=root)
    remote_branches = get_remote_branches(remote, cwd=root)
    default_branch_sync = get_default_branch_sync_status(base_oid, default_branch, cwd=root)

    def protect_reasons(branch_name: str) -> list[str]:
        reasons: list[str] = []
        if branch_name in protected_bases:
            reasons.append("base-branch")
        if current_branch and branch_name == current_branch:
            reasons.append("current-HEAD")
        if branch_name in worktree_branches:
            reasons.append(f"worktree:{worktree_branches[branch_name]}")
        if branch_name in open_pr_heads:
            nums = ", ".join(f"#{p['number']}" for p in open_pr_heads[branch_name])
            reasons.append(f"open-PR-head:{nums}")
        if branch_name in open_pr_bases:
            nums = ", ".join(f"#{p['number']}" for p in open_pr_bases[branch_name])
            reasons.append(f"open-PR-base:{nums}")
        return reasons

    protected_local: list[dict[str, Any]] = []
    merged_local: list[dict[str, Any]] = []
    unmerged_local: list[dict[str, Any]] = []

    for item in local_branches:
        name = item["name"]
        reasons = protect_reasons(name)
        merged = is_ancestor(f"refs/heads/{name}", base_oid, cwd=root)
        entry = {**item, "mergedIntoBase": merged, "protectReasons": reasons}
        if reasons:
            protected_local.append(entry)
        elif merged:
            merged_local.append(entry)
        else:
            unmerged_local.append(entry)

    protected_remote: list[dict[str, Any]] = []
    merged_remote: list[dict[str, Any]] = []
    unmerged_remote: list[dict[str, Any]] = []

    for item in remote_branches:
        name = item["name"]
        remote_ref = item["remoteRef"]
        reasons = protect_reasons(name)
        merged = is_ancestor(f"refs/remotes/{remote_ref}", base_oid, cwd=root)
        entry = {**item, "mergedIntoBase": merged, "protectReasons": reasons}
        if reasons:
            protected_remote.append(entry)
        elif merged:
            merged_remote.append(entry)
        else:
            unmerged_remote.append(entry)

    unmerged_names = sorted(
        {b["name"] for b in unmerged_local} | {b["name"] for b in unmerged_remote}
    )
    pr_history_by_branch: dict[str, list[dict[str, Any]]] = {}
    if not skip_gh and gh_warning is None:
        for name in unmerged_names:
            pr_history_by_branch[name] = get_prs_for_head(name, cwd=root)

    for entry in unmerged_local:
        entry["relatedPRs"] = pr_history_by_branch.get(entry["name"], [])
    for entry in unmerged_remote:
        entry["relatedPRs"] = pr_history_by_branch.get(entry["name"], [])

    return {
        "defaultBranch": default_branch,
        "baseRef": resolved_base,
        "remote": remote,
        "currentBranch": current_branch,
        "defaultBranchSync": default_branch_sync,
        "worktrees": worktrees,
        "openPRs": open_prs,
        "ghWarning": gh_warning,
        "summary": {
            "protectedLocalCount": len(protected_local),
            "mergedLocalCount": len(merged_local),
            "unmergedLocalCount": len(unmerged_local),
            "protectedRemoteCount": len(protected_remote),
            "mergedRemoteCount": len(merged_remote),
            "unmergedRemoteCount": len(unmerged_remote),
        },
        "protectedLocal": protected_local,
        "mergedLocal": merged_local,
        "unmergedLocal": unmerged_local,
        "protectedRemote": protected_remote,
        "mergedRemote": merged_remote,
        "unmergedRemote": unmerged_remote,
    }


def format_pr_tags(prs: list[dict[str, Any]]) -> str:
    if not prs:
        return "PRなし"
    tags: list[str] = []
    for pr in prs:
        state = pr.get("state", "UNKNOWN")
        num = pr.get("number")
        base = pr.get("baseRefName", "")
        if state == "MERGED":
            tags.append(f"PR #{num} MERGED->'{base}' (Squash/Rebase済みの可能性)")
        else:
            tags.append(f"PR #{num} {state}->'{base}'")
    return "; ".join(tags)


def print_text_report(report: dict[str, Any]) -> None:
    s = report["summary"]
    sync = report["defaultBranchSync"]
    default_branch = report.get("defaultBranch", sync.get("branch", "main"))
    print(f"=== Branch Audit Report (base: {report['baseRef']}) ===")
    print(f"Current HEAD      : {report['currentBranch'] or '(detached)'}")
    if sync.get("exists"):
        print(
            f"Local {default_branch:<12}: ahead={sync.get('ahead', 0)}, behind={sync.get('behind', 0)} vs {report['baseRef']}"
        )
    else:
        print(f"Local {default_branch:<12}: (not found)")
    if report["ghWarning"]:
        print(f"[WARNING] GitHub PR 照会失敗: {report['ghWarning']}")
        print("          Open PR 保護が不完全な可能性があるため、削除前に手動確認してください。")

    print()
    print(
        f"Summary: protected(L={s['protectedLocalCount']}, R={s['protectedRemoteCount']}) | "
        f"merged-deletable(L={s['mergedLocalCount']}, R={s['mergedRemoteCount']}) | "
        f"unmerged-review(L={s['unmergedLocalCount']}, R={s['unmergedRemoteCount']})"
    )

    print("\n--- [A] 保護対象ブランチ (削除禁止) ---")
    seen_protected: dict[str, dict[str, Any]] = {}
    for b in report["protectedLocal"]:
        seen_protected[b["name"]] = {"local": True, "remote": False, "reasons": b["protectReasons"]}
    for b in report["protectedRemote"]:
        cur = seen_protected.setdefault(
            b["name"], {"local": False, "remote": False, "reasons": b["protectReasons"]}
        )
        cur["remote"] = True
    for name in sorted(seen_protected):
        info = seen_protected[name]
        loc = "L+R" if (info["local"] and info["remote"]) else ("L" if info["local"] else "R")
        reasons = ", ".join(info["reasons"])
        print(f"  [{loc}] {name}  ({reasons})")

    print(f"\n--- [B] マージ済みローカルブランチ ({s['mergedLocalCount']} 件 / 削除候補) ---")
    if not report["mergedLocal"]:
        print("  (なし)")
    else:
        for b in report["mergedLocal"]:
            track = f" {b['track']}" if b.get("track") else ""
            print(f"  - {b['name']}  ({b['sha']} {b['date'][:10]}){track}  {b['subject']}")

    print(f"\n--- [C] マージ済みリモートブランチ ({s['mergedRemoteCount']} 件 / 削除候補) ---")
    if not report["mergedRemote"]:
        print("  (なし)")
    else:
        for b in report["mergedRemote"]:
            print(f"  - {b['remoteRef']}  ({b['sha']} {b['date'][:10]})  {b['subject']}")

    print(
        f"\n--- [D] 未マージかつ保護対象外の要確認ブランチ (L={s['unmergedLocalCount']}, R={s['unmergedRemoteCount']}) ---"
    )
    unmerged_map: dict[str, dict[str, Any]] = {}
    for b in report["unmergedLocal"]:
        unmerged_map[b["name"]] = {
            "local": True,
            "remote": False,
            "sha": b["sha"],
            "date": b["date"],
            "subject": b["subject"],
            "prs": b.get("relatedPRs", []),
        }
    for b in report["unmergedRemote"]:
        cur = unmerged_map.get(b["name"])
        if cur:
            cur["remote"] = True
        else:
            unmerged_map[b["name"]] = {
                "local": False,
                "remote": True,
                "sha": b["sha"],
                "date": b["date"],
                "subject": b["subject"],
                "prs": b.get("relatedPRs", []),
            }
    if not unmerged_map:
        print("  (なし)")
    else:
        for name in sorted(unmerged_map):
            info = unmerged_map[name]
            loc = "L+R" if (info["local"] and info["remote"]) else ("L" if info["local"] else "R")
            pr_info = format_pr_tags(info["prs"])
            print(
                f"  [{loc}] {name}  ({info['sha']} {info['date'][:10]})  [{pr_info}]  {info['subject']}"
            )


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Audit local and remote branches against cldd.yml project.default_branch."
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory (default: auto-detected git root or cwd)",
    )
    parser.add_argument(
        "--base",
        default=None,
        help="Base ref for merged check (default: <remote>/<project.default_branch> from cldd.yml)",
    )
    parser.add_argument("--remote", default="origin", help="Target remote name (default: origin)")
    parser.add_argument("--json", action="store_true", help="Output JSON to stdout")
    parser.add_argument("--json-out", help="Write JSON (UTF-8 without BOM) to the specified path")
    parser.add_argument("--skip-gh", action="store_true", help="Skip gh CLI PR lookup")
    args = parser.parse_args(argv)

    try:
        repo_root = detect_repo_root(args.repo_root)
        report = build_report(
            base_ref=args.base,
            remote=args.remote,
            skip_gh=args.skip_gh,
            repo_root=repo_root,
        )

        if args.json_out:
            out_path = Path(args.json_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print_text_report(report)
    except (RuntimeError, ValueError, subprocess.CalledProcessError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
