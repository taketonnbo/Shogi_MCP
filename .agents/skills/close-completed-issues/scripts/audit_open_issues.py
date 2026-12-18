#!/usr/bin/env python3
"""Read-only audit script for open GitHub Issues against merged PRs and Git history.

Reads project.default_branch and github.labels.epic from cldd.yml when available,
and classifies open issues into Epics (progress update only) vs non-Epic issues
with matched PRs and Git commits.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any


STALE_TABLE_STATUS_KEYWORDS: tuple[str, ...] = (
    "未着手",
    "進行中",
    "未完了",
    "作業中",
    "todo",
    "in progress",
    "pending",
    "⬜",
    "🔄",
)


def run_cmd(cmd: list[str], cwd: Path | None = None) -> str:
    return subprocess.check_output(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def detect_repo_root(explicit_root: str | None = None) -> Path:
    if explicit_root:
        return Path(explicit_root).resolve()
    res = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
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


def load_cldd_settings(repo_root: Path) -> dict[str, str]:
    """Load default_branch and epic_label from cldd.yml via cldd_config.py.

    Raises ValueError / RuntimeError if cldd.yml exists but cannot be loaded or fails validation.
    """
    cldd_yml = repo_root / "cldd.yml"
    module_path = _find_cldd_config_module(repo_root)
    if module_path is None:
        if cldd_yml.is_file():
            raise RuntimeError(
                f"{cldd_yml} が存在しますが cldd_config.py が見つからないため読み込めませんでした。"
            )
        return {"default_branch": "main", "epic_label": "epic"}

    spec = importlib.util.spec_from_file_location("_cldd_config_audit_issues", module_path)
    if not spec or not spec.loader:
        if cldd_yml.is_file():
            raise RuntimeError(f"cldd_config.py ({module_path}) のロードに失敗しました。")
        return {"default_branch": "main", "epic_label": "epic"}

    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cfg = mod.load_cldd_config(repo_root)
    return {
        "default_branch": str(cfg["project"]["default_branch"]),
        "epic_label": str(cfg["github"]["labels"]["epic"]),
    }


def is_epic_issue(issue: dict[str, Any], epic_label: str = "epic") -> bool:
    labels = [lb["name"].lower() for lb in issue.get("labels", [])]
    title = issue.get("title", "")
    return (
        epic_label.lower() in labels
        or "epic" in labels
        or "[epic]" in title.lower()
        or "親issue" in title.lower()
    )


def extract_issue_refs(text: str) -> set[int]:
    return {int(m) for m in re.findall(r"(?:#|/|issue[ -]?)(\d+)", text, re.IGNORECASE)}


def extract_closing_refs(text: str) -> set[int]:
    return {
        int(m)
        for m in re.findall(
            r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)",
            text,
            re.IGNORECASE,
        )
    }


def resolve_git_target_ref(
    preferred_ref: str,
    default_branch: str = "main",
    cwd: Path | None = None,
) -> str:
    candidates: list[str] = []
    for cand in (preferred_ref, f"origin/{default_branch}", default_branch, "HEAD"):
        if cand and cand not in candidates:
            candidates.append(cand)
    for candidate in candidates:
        res = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", candidate],
            cwd=str(cwd) if cwd is not None else None,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if res.returncode == 0:
            return candidate
    return "HEAD"


def audit_issues(
    base_ref: str | None,
    issue_limit: int,
    pr_limit: int,
    git_limit: int,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    root = repo_root.resolve() if repo_root is not None else detect_repo_root()
    settings = load_cldd_settings(root)
    default_branch = settings["default_branch"]
    epic_label = settings["epic_label"]
    effective_base_ref = base_ref or f"origin/{default_branch}"

    open_issues = json.loads(
        run_cmd(
            [
                "gh",
                "issue",
                "list",
                "--state",
                "open",
                "--limit",
                str(issue_limit),
                "--json",
                "number,title,labels,body,comments,url,createdAt,updatedAt",
            ],
            cwd=root,
        )
    )
    closed_issues = json.loads(
        run_cmd(
            [
                "gh",
                "issue",
                "list",
                "--state",
                "closed",
                "--limit",
                str(issue_limit),
                "--json",
                "number,title,closedAt",
            ],
            cwd=root,
        )
    )
    merged_prs = json.loads(
        run_cmd(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "merged",
                "--limit",
                str(pr_limit),
                "--json",
                "number,title,headRefName,baseRefName,mergedAt,body",
            ],
            cwd=root,
        )
    )
    open_prs = json.loads(
        run_cmd(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "open",
                "--limit",
                "100",
                "--json",
                "number,title,headRefName,baseRefName,body",
            ],
            cwd=root,
        )
    )

    git_ref = resolve_git_target_ref(effective_base_ref, default_branch=default_branch, cwd=root)
    git_log = run_cmd(["git", "log", git_ref, "--oneline", "-n", str(git_limit)], cwd=root)
    git_head_sha = run_cmd(["git", "rev-parse", "--short", git_ref], cwd=root).strip()

    closed_issue_map = {i["number"]: i for i in closed_issues}
    open_issue_nums = {i["number"] for i in open_issues}

    merged_pr_by_issue: dict[int, list[dict[str, Any]]] = {}
    for pr in merged_prs:
        text = f"{pr['title']} {pr['headRefName']} {pr.get('body') or ''}"
        refs = extract_issue_refs(text)
        closing = extract_closing_refs(text)
        for num in refs:
            if num == pr["number"]:
                continue
            merged_pr_by_issue.setdefault(num, []).append(
                {
                    "prNumber": pr["number"],
                    "title": pr["title"],
                    "headRefName": pr["headRefName"],
                    "baseRefName": pr.get("baseRefName", ""),
                    "mergedAt": pr.get("mergedAt", ""),
                    "isClosingRef": num in closing,
                }
            )

    open_pr_by_issue: dict[int, list[dict[str, Any]]] = {}
    for pr in open_prs:
        text = f"{pr['title']} {pr['headRefName']} {pr.get('body') or ''}"
        refs = extract_issue_refs(text)
        for num in refs:
            if num == pr["number"]:
                continue
            open_pr_by_issue.setdefault(num, []).append(
                {
                    "prNumber": pr["number"],
                    "title": pr["title"],
                    "headRefName": pr["headRefName"],
                    "baseRefName": pr.get("baseRefName", ""),
                }
            )

    git_by_issue: dict[int, list[str]] = {}
    for line in git_log.splitlines():
        for m in re.findall(r"#(\d+)", line):
            git_by_issue.setdefault(int(m), []).append(line)

    epics: list[dict[str, Any]] = []
    non_epics: list[dict[str, Any]] = []

    for iss in sorted(open_issues, key=lambda x: x["number"]):
        num = iss["number"]
        labels = [lb["name"] for lb in iss.get("labels", [])]
        if is_epic_issue(iss, epic_label=epic_label):
            checked_refs: set[int] = set()
            unchecked_refs: set[int] = set()
            table_refs: set[int] = set()
            stale_table_refs: set[int] = set()
            for line in (iss.get("body") or "").splitlines():
                m_checked = re.search(r"^\s*-\s*\[[xX]\]\s*(?:\*\*[^*]+\*\*:\s*)?#(\d+)", line)
                if m_checked:
                    checked_refs.add(int(m_checked.group(1)))
                    continue
                m_unchecked = re.search(r"^\s*-\s*\[\s\]\s*(?:\*\*[^*]+\*\*:\s*)?#(\d+)", line)
                if m_unchecked:
                    unchecked_refs.add(int(m_unchecked.group(1)))
                    continue
                stripped = line.strip()
                if stripped.startswith("|") and stripped.endswith("|"):
                    m_tbl_issue = re.search(r"#(\d+)", stripped)
                    if m_tbl_issue:
                        tbl_num = int(m_tbl_issue.group(1))
                        if tbl_num != num:
                            table_refs.add(tbl_num)
                            lowered = stripped.lower()
                            if any(kw in lowered for kw in STALE_TABLE_STATUS_KEYWORDS):
                                stale_table_refs.add(tbl_num)

            checklist_refs = checked_refs | unchecked_refs
            all_child_refs = checklist_refs | table_refs
            unchecked_closed_children = sorted(
                n for n in (unchecked_refs - checked_refs) if n in closed_issue_map
            )
            stale_table_closed_children = sorted(
                n for n in stale_table_refs if n in closed_issue_map
            )
            open_children = sorted(n for n in checklist_refs if n in open_issue_nums and n != num)

            in_progress_children: list[dict[str, Any]] = []
            for child_num in sorted(n for n in all_child_refs if n in open_issue_nums and n != num):
                closing_merged_prs = [
                    pr
                    for pr in merged_pr_by_issue.get(child_num, [])
                    if pr["isClosingRef"]
                ]
                child_open_prs = open_pr_by_issue.get(child_num, [])
                if closing_merged_prs or child_open_prs:
                    in_progress_children.append(
                        {
                            "issue": child_num,
                            "mergedClosingPrs": [
                                {"prNumber": p["prNumber"], "baseRefName": p["baseRefName"]}
                                for p in closing_merged_prs
                            ],
                            "openPrs": [
                                {"prNumber": p["prNumber"], "baseRefName": p["baseRefName"]}
                                for p in child_open_prs
                            ],
                        }
                    )

            epics.append(
                {
                    "number": num,
                    "title": iss["title"],
                    "labels": labels,
                    "url": iss.get("url", ""),
                    "uncheckedClosedChildren": unchecked_closed_children,
                    "staleTableClosedChildren": stale_table_closed_children,
                    "inProgressChildren": in_progress_children,
                    "openChecklistChildren": open_children,
                    "checklistChildCount": len(checklist_refs),
                }
            )
        else:
            non_epics.append(
                {
                    "number": num,
                    "title": iss["title"],
                    "labels": labels,
                    "url": iss.get("url", ""),
                    "commentCount": len(iss.get("comments", [])),
                    "matchedMergedPrs": merged_pr_by_issue.get(num, []),
                    "matchedOpenPrs": open_pr_by_issue.get(num, []),
                    "matchedGitCommits": git_by_issue.get(num, [])[:10],
                }
            )

    recent_closed = sorted(
        closed_issues,
        key=lambda x: x.get("closedAt") or "",
        reverse=True,
    )[:15]

    return {
        "defaultBranch": default_branch,
        "gitRef": git_ref,
        "gitHeadSha": git_head_sha,
        "summary": {
            "totalOpenIssues": len(open_issues),
            "epicOpenIssues": len(epics),
            "nonEpicOpenIssues": len(non_epics),
            "mergedPrCount": len(merged_prs),
            "openPrCount": len(open_prs),
        },
        "epics": epics,
        "nonEpics": non_epics,
        "recentClosedIssues": recent_closed,
    }


def print_report(data: dict[str, Any]) -> None:
    s = data["summary"]
    print(
        f"Base ref: {data['gitRef']} ({data['gitHeadSha']}) [default_branch: {data.get('defaultBranch', '')}] | "
        f"Open Issues: {s['totalOpenIssues']} (Epic: {s['epicOpenIssues']}, Non-Epic: {s['nonEpicOpenIssues']}) | "
        f"Merged PRs: {s['mergedPrCount']} | Open PRs: {s['openPrCount']}"
    )

    print(f"\n=== EPICS (EXCLUDE FROM AUTO-CLOSE / UPDATE PROGRESS ONLY: {len(data['epics'])}) ===")
    for e in data["epics"]:
        notes: list[str] = []
        if e["checklistChildCount"] > 0 and not e["openChecklistChildren"]:
            notes.append("all checklist children closed")
        if e["uncheckedClosedChildren"]:
            nums = ", ".join(f"#{n}" for n in e["uncheckedClosedChildren"])
            notes.append(f"unchecked but closed: {nums}")
        if e.get("staleTableClosedChildren"):
            nums = ", ".join(f"#{n}" for n in e["staleTableClosedChildren"])
            notes.append(f"table stale (closed): {nums}")
        if e.get("inProgressChildren"):
            prog_parts: list[str] = []
            for item in e["inProgressChildren"]:
                pr_tags = [
                    f"MERGED PR #{p['prNumber']}->{p['baseRefName']}"
                    for p in item["mergedClosingPrs"]
                ] + [
                    f"OPEN PR #{p['prNumber']}->{p['baseRefName']}"
                    for p in item["openPrs"]
                ]
                prog_parts.append(f"#{item['issue']}({', '.join(pr_tags)})")
            notes.append(f"in-progress: {'; '.join(prog_parts)}")
        suffix = f"  <-- {'; '.join(notes)}" if notes else ""
        print(f"  #{e['number']}: {e['title']} {e['labels']}{suffix}")

    print(f"\n=== NON-EPIC OPEN ISSUES ({len(data['nonEpics'])}) ===")
    for iss in data["nonEpics"]:
        tags: list[str] = []
        if iss["matchedMergedPrs"]:
            tags.append("MERGED_PR")
        if iss["matchedGitCommits"]:
            tags.append("GIT")
        if iss["matchedOpenPrs"]:
            tags.append("OPEN_PR")
        if iss["commentCount"] > 0:
            tags.append(f"COMMENTS:{iss['commentCount']}")
        tag_str = f" [{' '.join(tags)}]" if tags else ""
        print(f"#{iss['number']}{tag_str}: {iss['title']} {iss['labels']}")
        for pr in iss["matchedMergedPrs"]:
            cl = " (CLOSES)" if pr["isClosingRef"] else " (REF)"
            merged_day = pr["mergedAt"][:10] if pr["mergedAt"] else ""
            print(
                f"    MERGED PR #{pr['prNumber']}{cl} -> {pr['baseRefName']} "
                f"({pr['headRefName']}, {merged_day}): {pr['title']}"
            )
        for pr in iss["matchedOpenPrs"]:
            print(
                f"    OPEN PR #{pr['prNumber']} -> {pr['baseRefName']} "
                f"({pr['headRefName']}): {pr['title']}"
            )
        for commit in iss["matchedGitCommits"][:5]:
            print(f"    GIT: {commit}")

    print("\n=== RECENTLY CLOSED ISSUES (TOP 15) ===")
    for c in data["recentClosedIssues"]:
        print(f"  #{c['number']} ({c.get('closedAt', '')}): {c['title']}")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description="Audit open GitHub issues against merged PRs and git history (cldd.yml default_branch aware)."
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="Repository root directory (default: auto-detected git root or cwd)",
    )
    parser.add_argument(
        "--base-ref",
        default=None,
        help="Git ref to inspect commit history (default: origin/<project.default_branch> from cldd.yml)",
    )
    parser.add_argument("--issue-limit", type=int, default=500)
    parser.add_argument("--pr-limit", type=int, default=500)
    parser.add_argument("--git-limit", type=int, default=2000)
    parser.add_argument("--json", action="store_true", help="Output raw JSON to stdout")
    parser.add_argument(
        "--json-out",
        help="Write raw JSON (UTF-8 without BOM) to the specified file path",
    )
    args = parser.parse_args(argv)

    try:
        repo_root = detect_repo_root(args.repo_root)
        data = audit_issues(
            base_ref=args.base_ref,
            issue_limit=args.issue_limit,
            pr_limit=args.pr_limit,
            git_limit=args.git_limit,
            repo_root=repo_root,
        )

        if args.json_out:
            out_path = Path(args.json_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        if args.json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        elif not args.json_out:
            print_report(data)
    except (RuntimeError, ValueError, subprocess.CalledProcessError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
