#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-Platform Non-Destructive Branch Sync Tool (core/tools/sync_branch.py).

Synchronizes the current working branch (including inside git worktrees) with
the latest `origin/<base>` via non-destructive merge (`git merge --no-edit origin/<base>`),
emitting structured JSON and deterministic exit codes:
  - 0: UP_TO_DATE / MERGED / DRY_RUN / ABORTED
  - 1: DIRTY_WORKTREE / ERROR
  - 2: CONFLICT (with `conflict_files` list in JSON output)

Works on both Windows and POSIX with Python standard library only.
"""

from __future__ import annotations

import argparse
import json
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


def _split_non_empty_lines(text: str) -> List[str]:
    return [line.strip().replace("\\", "/") for line in text.splitlines() if line.strip()]


def _normalize_branch_name(branch: str) -> str:
    cleaned = branch.strip()
    for prefix in ("refs/heads/", "refs/remotes/origin/", "origin/"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break
    return cleaned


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
        conflict_files = payload.get("conflict_files") or []
        if conflict_files:
            print("  コンフリクトファイル:")
            for f in conflict_files:
                print(f"    - {f}")


def sync_branch(
    *,
    base_branch: Optional[str] = None,
    dry_run: bool = False,
    abort: bool = False,
    skip_fetch: bool = False,
    work_dir: Optional[str | Path] = None,
    config_path: Optional[str | Path] = None,
) -> Tuple[Dict[str, Any], int]:
    """Execute branch sync workflow and return (payload, exit_code)."""
    resolved_dir = Path(work_dir).resolve() if work_dir else Path.cwd().resolve()
    current_branch = ""
    base_ref = ""

    try:
        if not resolved_dir.is_dir():
            raise RuntimeError(f"作業ディレクトリが存在しません: {resolved_dir}")

        top_rc, top_out, _ = run_git(["rev-parse", "--show-toplevel"], cwd=resolved_dir, timeout=15)
        if top_rc != 0 or not top_out.strip():
            raise RuntimeError(f"Git リポジトリではありません: {resolved_dir}")
        repo_top = Path(top_out.strip().splitlines()[0].strip()).resolve()

        br_rc, br_out, _ = run_git(
            ["rev-parse", "--abbrev-ref", "HEAD"], cwd=resolved_dir, timeout=15
        )
        if br_rc == 0 and br_out.strip():
            current_branch = br_out.strip().splitlines()[0].strip()

        # --abort: rollback in-progress merge BEFORE loading cldd.yml so rollback
        # still succeeds even if cldd.yml itself has merge conflict markers.
        if abort:
            if base_branch is not None:
                norm_abort_base = _normalize_branch_name(base_branch)
                base_ref = f"origin/{norm_abort_base}" if norm_abort_base else ""

            mh_rc, _, _ = run_git(
                ["rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=resolved_dir, timeout=15
            )
            if mh_rc != 0:
                raise RuntimeError("進行中のマージが存在しないため、マージ中止を実行できません。")

            ab_rc, ab_out, ab_err = run_git(["merge", "--abort"], cwd=resolved_dir, timeout=30)
            if ab_rc != 0:
                detail = (ab_err.strip() + " " + ab_out.strip()).strip()
                raise RuntimeError(f"git merge --abort に失敗しました: {detail}")

            return (
                {
                    "status": "ABORTED",
                    "branch": current_branch,
                    "base_ref": base_ref,
                    "behind_count": 0,
                    "ahead_count": 0,
                    "conflict_files": [],
                    "overlap_files": [],
                    "merge_commit": None,
                    "message": "進行中のマージを安全に中止（ロールバック）しました。",
                },
                0,
            )

        # Resolve default base branch from cldd.yml when not explicitly passed
        effective_base = base_branch
        if effective_base is None:
            cfg = load_cldd_config(repo_top, config_path=config_path)
            effective_base = cfg["project"]["default_branch"]

        norm_base = _normalize_branch_name(effective_base)
        if not norm_base:
            raise RuntimeError("--base には空でないブランチ名を指定してください。")
        base_ref = f"origin/{norm_base}"

        # Ensure working tree is clean
        st_rc, st_out, st_err = run_git(["status", "--porcelain"], cwd=resolved_dir, timeout=15)
        if st_rc != 0:
            raise RuntimeError(f"git status の取得に失敗しました: {st_err.strip()}")
        if st_out.strip():
            return (
                {
                    "status": "DIRTY_WORKTREE",
                    "branch": current_branch,
                    "base_ref": base_ref,
                    "behind_count": 0,
                    "ahead_count": 0,
                    "conflict_files": [],
                    "overlap_files": [],
                    "merge_commit": None,
                    "message": (
                        "未コミットの変更が存在するためブランチ最新化を中止しました。"
                        "先にコミットまたは退避してください。"
                    ),
                },
                1,
            )

        # Fetch latest remote base unless --skip-fetch
        if not skip_fetch:
            fetch_refspec = f"+refs/heads/{norm_base}:refs/remotes/origin/{norm_base}"
            f_rc, _, f_err = run_git(
                ["fetch", "origin", fetch_refspec], cwd=resolved_dir, timeout=60
            )
            if f_rc != 0:
                raise RuntimeError(f"git fetch origin {fetch_refspec} に失敗しました: {f_err.strip()}")

        v_rc, _, _ = run_git(
            ["rev-parse", "-q", "--verify", f"{base_ref}^{{commit}}"],
            cwd=resolved_dir,
            timeout=15,
        )
        if v_rc != 0:
            raise RuntimeError(f"ベースリファレンス '{base_ref}' が見つかりません。")

        c_rc, c_out, c_err = run_git(
            ["rev-list", "--left-right", "--count", f"HEAD...{base_ref}"],
            cwd=resolved_dir,
            timeout=30,
        )
        if c_rc != 0:
            raise RuntimeError(f"コミット差分件数の算出に失敗しました: {c_err.strip()}")
        parts = c_out.strip().split()
        if len(parts) < 2:
            raise RuntimeError(f"git rev-list の出力形式が不正です: {c_out.strip()}")
        ahead_count = int(parts[0])
        behind_count = int(parts[1])

        if behind_count == 0:
            return (
                {
                    "status": "UP_TO_DATE",
                    "branch": current_branch,
                    "base_ref": base_ref,
                    "behind_count": behind_count,
                    "ahead_count": ahead_count,
                    "conflict_files": [],
                    "overlap_files": [],
                    "merge_commit": None,
                    "message": (
                        f"ブランチ '{current_branch}' は '{base_ref}' に対して最新です"
                        f"（ahead={ahead_count}, behind=0）。"
                    ),
                },
                0,
            )

        if dry_run:
            h_rc, h_out, h_err = run_git(
                ["diff", "--name-only", f"{base_ref}...HEAD"], cwd=resolved_dir, timeout=30
            )
            if h_rc != 0:
                raise RuntimeError(f"HEAD 側の差分ファイル取得に失敗しました: {h_err.strip()}")
            b_rc, b_out, b_err = run_git(
                ["diff", "--name-only", f"HEAD...{base_ref}"], cwd=resolved_dir, timeout=30
            )
            if b_rc != 0:
                raise RuntimeError(f"ベース側の差分ファイル取得に失敗しました: {b_err.strip()}")

            head_files = _split_non_empty_lines(h_out)
            base_files = _split_non_empty_lines(b_out)
            overlap_files = sorted(set(head_files) & set(base_files))

            return (
                {
                    "status": "DRY_RUN",
                    "branch": current_branch,
                    "base_ref": base_ref,
                    "behind_count": behind_count,
                    "ahead_count": ahead_count,
                    "conflict_files": [],
                    "overlap_files": overlap_files,
                    "head_files": head_files,
                    "base_files": base_files,
                    "merge_commit": None,
                    "message": (
                        f"DryRun: '{current_branch}' は '{base_ref}' より {behind_count} コミット遅れています"
                        f"（ahead={ahead_count}, 重複変更ファイル候補={len(overlap_files)} 件）。"
                    ),
                },
                0,
            )

        # Non-destructive merge
        m_rc, m_out, m_err = run_git(
            ["merge", "--no-edit", base_ref], cwd=resolved_dir, timeout=60
        )
        if m_rc == 0:
            hc_rc, hc_out, _ = run_git(["rev-parse", "HEAD"], cwd=resolved_dir, timeout=15)
            merge_commit = hc_out.strip().splitlines()[0].strip() if hc_rc == 0 and hc_out.strip() else None
            return (
                {
                    "status": "MERGED",
                    "branch": current_branch,
                    "base_ref": base_ref,
                    "behind_count": behind_count,
                    "ahead_count": ahead_count,
                    "conflict_files": [],
                    "overlap_files": [],
                    "merge_commit": merge_commit,
                    "message": (
                        f"'{base_ref}' を '{current_branch}' へ非破壊マージしました"
                        f"（commit: {merge_commit}）。"
                    ),
                },
                0,
            )

        # Check for merge conflicts
        cf_rc, cf_out, _ = run_git(
            ["diff", "--name-only", "--diff-filter=U"], cwd=resolved_dir, timeout=30
        )
        conflict_files = _split_non_empty_lines(cf_out) if cf_rc == 0 else []
        if conflict_files:
            return (
                {
                    "status": "CONFLICT",
                    "branch": current_branch,
                    "base_ref": base_ref,
                    "behind_count": behind_count,
                    "ahead_count": ahead_count,
                    "conflict_files": conflict_files,
                    "overlap_files": [],
                    "merge_commit": None,
                    "message": (
                        f"'{base_ref}' のマージで {len(conflict_files)} 件のコンフリクトが発生しました。"
                        "解消するか --abort でロールバックしてください。"
                    ),
                },
                2,
            )

        detail = (m_err.strip() + " " + m_out.strip()).strip()
        raise RuntimeError(f"git merge --no-edit {base_ref} に失敗しました: {detail}")

    except (RuntimeError, ClddConfigError, OSError) as exc:
        msg = str(exc)
        return (
            {
                "status": "ERROR",
                "branch": current_branch,
                "base_ref": base_ref,
                "behind_count": 0,
                "ahead_count": 0,
                "conflict_files": [],
                "overlap_files": [],
                "merge_commit": None,
                "error": msg,
                "message": msg,
            },
            1,
        )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="作業ブランチを非破壊マージで最新リモートベースへ追従させ、コンフリクトを検知します。"
    )
    parser.add_argument(
        "--base",
        default=None,
        help="追従元のリモートベースブランチ名 (既定: cldd.yml の project.default_branch)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="マージを実行せず、behind/ahead 件数および変更ファイル重複候補のみを出力する",
    )
    parser.add_argument(
        "--abort",
        action="store_true",
        help="進行中のマージを git merge --abort でロールバックし、ABORTED を返す",
    )
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="git fetch origin <base> をスキップする",
    )
    parser.add_argument(
        "--work-dir",
        "--working-directory",
        dest="work_dir",
        default=None,
        help="対象リポジトリまたはワークツリーの作業ディレクトリ (省略時はカレントディレクトリ)",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="cldd.yml のパスを明示指定する",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="構造化 JSON を標準出力へ出力する",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="構造化 JSON の出力先ファイルパス",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    payload, exit_code = sync_branch(
        base_branch=args.base,
        dry_run=args.dry_run,
        abort=args.abort,
        skip_fetch=args.skip_fetch,
        work_dir=args.work_dir,
        config_path=args.config,
    )
    _emit_output(payload, as_json=args.as_json, json_out=args.json_out)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
