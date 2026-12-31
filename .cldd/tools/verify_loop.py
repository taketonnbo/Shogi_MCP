#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generic Technology- & OS-Agnostic CLDD Verifier (core/tools/verify_loop.py).

Executes CLDD built-in core gates (`canon-guard`, `spec-sync`, `commit-messages`)
and any custom plugin gates defined in `cldd.yml` (`gates.custom`), with:
  - Cross-platform file locking across parallel worktrees (Windows / POSIX)
  - Process-tree termination on custom gate timeout (Windows / POSIX)
  - Incremental change-based skipping (`when_changed`, `skip_in_fast` in `--fast`)
  - Strict `--full` mode forbidding skips for all enabled core & required custom gates
  - Structured JSON reporting (`--json-out`, `--json`) and deterministic exit codes (0 / 1)

Requires only the Python 3.11+ standard library.
"""

from __future__ import annotations

import argparse
from functools import lru_cache
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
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

from cldd_config import ClddConfigError, load_cldd_config  # noqa: E402

CORE_GATE_SPECS: Tuple[Tuple[str, str, str, str], ...] = (
    ("canon-guard", "canon_guard", "Canon Guard", "check_canon_guard.py"),
    ("spec-sync", "spec_sync", "Spec Sync", "check_spec_sync.py"),
    ("commit-messages", "commit_messages", "Commit Messages", "check_commit_messages.py"),
)

CORE_GATE_ALIAS_MAP: Dict[str, str] = {
    "canon-guard": "canon-guard",
    "canon_guard": "canon-guard",
    "spec-sync": "spec-sync",
    "spec_sync": "spec-sync",
    "commit-messages": "commit-messages",
    "commit_messages": "commit-messages",
}

HUMAN_CANON_APPROVAL_ENV = "CLDD_HUMAN_CANON_APPROVAL"
ALLOWED_CANON_GUARD_OPTIONS = frozenset({"--validate"})


def _find_disallowed_canon_guard_options(options: Sequence[str]) -> List[str]:
    """Allow only safe allowlisted options for gates.core.canon_guard.options."""
    disallowed: List[str] = []
    for raw in options:
        if not isinstance(raw, str) or raw not in ALLOWED_CANON_GUARD_OPTIONS:
            disallowed.append(repr(raw) if not isinstance(raw, str) or not raw.strip() else raw)
    return disallowed


def _build_canon_guard_evidence(
    gate_results: Sequence[Dict[str, Any]],
    *,
    full_mode: bool,
    expected_base_commit: str = "",
    expected_canon_dir: str = "",
) -> Dict[str, Any]:
    """Build structured machine-verifiable evidence for Canon Guard execution."""
    cg_gate = next((g for g in gate_results if g.get("id") == "canon-guard"), None)
    if cg_gate is None or cg_gate.get("status") == "SKIPPED":
        return {
            "executed": False,
            "strict_mode": False,
            "allow_canon_edit": False,
            "diff_executed": False,
            "validate_executed": False,
            "changed_canon_count": 0,
            "unauthorized_canon_edit": False,
            "passed": False,
        }

    rep = cg_gate.get("report")
    if not isinstance(rep, dict):
        return {
            "executed": False,
            "strict_mode": False,
            "allow_canon_edit": False,
            "diff_executed": False,
            "validate_executed": False,
            "changed_canon_count": 0,
            "unauthorized_canon_edit": False,
            "passed": False,
        }

    allow_edit = bool(rep.get("allow_canon_edit", False))
    diff_executed = bool(rep.get("diff_executed", False))
    validate_executed = bool(rep.get("validate_executed", False))
    strict_enforced = bool(rep.get("strict_guard_enforced", False))
    changed_count = int(rep.get("changed_canon_count") or 0)
    unauthorized = bool(rep.get("unauthorized_canon_edit", False))
    base_matches = (
        not expected_base_commit
        or str(rep.get("resolved_base_commit") or "") == expected_base_commit
    )
    canon_dir_matches = (
        not expected_canon_dir
        or normalize_path(str(rep.get("canon_dir") or "")).rstrip("/")
        == normalize_path(expected_canon_dir).rstrip("/")
    )
    strict_mode = (
        diff_executed
        and (not full_mode or validate_executed)
        and (not allow_edit)
        and strict_enforced
        and base_matches
        and canon_dir_matches
    )
    return {
        "executed": True,
        "strict_mode": strict_mode,
        "allow_canon_edit": allow_edit,
        "diff_executed": diff_executed,
        "validate_executed": validate_executed,
        "changed_canon_count": changed_count,
        "unauthorized_canon_edit": unauthorized,
        "passed": (cg_gate.get("status") == "PASSED") and strict_mode and (not unauthorized),
    }


def normalize_path(path_str: str) -> str:
    """Normalize separators to POSIX '/' and strip leading './'."""
    normalized = path_str.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


@lru_cache(maxsize=512)
def _compile_glob_pattern(norm_pattern: str) -> re.Pattern[str]:
    """Compile a normalized POSIX glob pattern into a strict path-aware regex.

    Semantics:
      - `**/` matches zero or more directory segments (`(?:.+/)?`)
      - `**` (at end or standalone) matches across `/` (`.*`)
      - `*` matches within a single path segment (`[^/]*`)
      - `?` matches a single non-`/` character (`[^/]`)
      - `[...]` matches a character class excluding `/`
    """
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
                # Ensure character class never matches '/'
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


def match_glob(file_path: str, pattern: str) -> bool:
    """Match a POSIX path against a glob pattern (`*` does not cross `/`, multiple `**` supported)."""
    norm_path = normalize_path(file_path)
    norm_pattern = normalize_path(pattern)
    if not norm_pattern:
        return False
    return _compile_glob_pattern(norm_pattern).match(norm_path) is not None


def matches_any_glob(changed_files: Sequence[str], patterns: Sequence[str]) -> bool:
    """Return True if any changed file matches any glob in `patterns`."""
    if not patterns:
        return True
    for file_path in changed_files:
        for pat in patterns:
            if match_glob(file_path, pat):
                return True
    return False


def is_under_dir(path_str: str, dir_str: str) -> bool:
    norm = normalize_path(path_str).rstrip("/")
    d_norm = normalize_path(dir_str).rstrip("/")
    if not d_norm:
        return False
    return norm == d_norm or norm.startswith(f"{d_norm}/")


def resolve_repo_root(explicit_root: Optional[str] = None) -> Path:
    """Resolve current repository (or worktree) root."""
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


def resolve_main_repo_root(repo_root: Path) -> Path:
    """Resolve the parent main repo root so parallel worktrees share one lock file."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            raw = proc.stdout.strip().splitlines()[0].strip()
            common = Path(raw)
            common = common.resolve() if common.is_absolute() else (repo_root / common).resolve()
            if common.name.lower() == ".git":
                return common.parent.resolve()
    except (OSError, subprocess.SubprocessError):
        pass
    return repo_root.resolve()


def is_git_worktree(repo_root: Path) -> bool:
    """Return True if `repo_root/.git` is a file (linked git worktree)."""
    return (repo_root / ".git").is_file()


class LockTimeoutError(RuntimeError):
    """Raised when the cross-platform file lock cannot be acquired within timeout."""


class CrossPlatformFileLock:
    """Advisory exclusive file lock supporting both Windows (`msvcrt`) and POSIX (`fcntl`)."""

    def __init__(self, lock_path: Path, timeout_sec: float = 300.0, poll_interval: float = 0.05) -> None:
        self.lock_path = lock_path
        self.timeout_sec = max(0.0, float(timeout_sec))
        self.poll_interval = max(0.01, float(poll_interval))
        self._fd: Optional[int] = None
        self.wait_seconds: float = 0.0

    def acquire(self) -> float:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        start = time.monotonic()
        fd = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o666)
        try:
            while True:
                if self._try_lock_fd(fd):
                    self._fd = fd
                    self.wait_seconds = round(time.monotonic() - start, 3)
                    return self.wait_seconds
                elapsed = time.monotonic() - start
                if elapsed >= self.timeout_sec:
                    self.wait_seconds = round(elapsed, 3)
                    raise LockTimeoutError(
                        f"検証ロック ({self.lock_path}) の取得がタイムアウトしました "
                        f"({self.timeout_sec}秒超過)。他の並列検証が実行中でないか確認してください。"
                    )
                time.sleep(min(self.poll_interval, max(0.005, self.timeout_sec - elapsed)))
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise

    def release(self) -> None:
        if self._fd is None:
            return
        fd = self._fd
        self._fd = None
        try:
            self._unlock_fd(fd)
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    @staticmethod
    def _try_lock_fd(fd: int) -> bool:
        if os.name == "nt":
            import msvcrt

            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                return False
        else:
            import fcntl

            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except (BlockingIOError, OSError):
                return False

    @staticmethod
    def _unlock_fd(fd: int) -> None:
        if os.name == "nt":
            import msvcrt

            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            import fcntl

            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass

    def __enter__(self) -> "CrossPlatformFileLock":
        self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.release()


def terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    """Forcefully terminate a subprocess and all its descendants on Windows and POSIX."""
    if os.name == "nt":
        if proc.poll() is not None:
            return
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            proc.kill()
        except OSError:
            pass
    else:
        # start_new_session=True sets pgid == proc.pid; keep targeting pgid even
        # if the leader exits early while grandchildren remain alive.
        try:
            pgid = os.getpgid(proc.pid)
        except ProcessLookupError:
            pgid = proc.pid
        except OSError:
            pgid = proc.pid

        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError:
            try:
                proc.terminate()
            except OSError:
                pass

        deadline = time.monotonic() + 2.0
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass

        # Poll process group liveness until either all members exit or grace deadline expires
        group_alive = True
        while time.monotonic() < deadline:
            try:
                os.killpg(pgid, 0)
            except ProcessLookupError:
                group_alive = False
                break
            except OSError:
                break
            time.sleep(0.05)

        if group_alive:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass


def run_process_with_timeout(
    command: str | Sequence[str],
    *,
    cwd: Path,
    timeout_sec: float,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Run a command with reliable cross-platform process-tree kill on timeout."""
    use_shell = isinstance(command, str)
    cmd_arg: str | List[str] = command if isinstance(command, str) else list(command)
    cmd_display = command if isinstance(command, str) else " ".join(command)

    start = time.monotonic()
    popen_kwargs: Dict[str, Any] = {
        "cwd": str(cwd),
        "shell": use_shell,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": env,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc: subprocess.Popen[str] = subprocess.Popen(cmd_arg, **popen_kwargs)
    except OSError as exc:
        return {
            "exit_code": -1,
            "timed_out": False,
            "start_failed": True,
            "start_error": str(exc),
            "stdout": "",
            "stderr": str(exc),
            "duration_seconds": round(time.monotonic() - start, 2),
            "command": cmd_display,
        }

    timed_out = False
    stdout_text = ""
    stderr_text = ""
    exit_code = -1

    try:
        stdout_text, stderr_text = proc.communicate(timeout=timeout_sec)
        exit_code = proc.returncode if proc.returncode is not None else -1
    except subprocess.TimeoutExpired:
        timed_out = True
        terminate_process_tree(proc)
        try:
            stdout_text, stderr_text = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            stdout_text, stderr_text = "", ""
        exit_code = -1

    return {
        "exit_code": exit_code,
        "timed_out": timed_out,
        "start_failed": False,
        "start_error": "",
        "stdout": stdout_text or "",
        "stderr": stderr_text or "",
        "duration_seconds": round(time.monotonic() - start, 2),
        "command": cmd_display,
    }


def _run_git(args: Sequence[str], cwd: Path, timeout: int = 30) -> Tuple[int, str, str]:
    res = run_process_with_timeout(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=cwd,
        timeout_sec=timeout,
    )
    if res["start_failed"]:
        return 1, "", res["start_error"]
    if res["timed_out"]:
        return 124, res["stdout"], f"git command timed out ({timeout}s)"
    return res["exit_code"], res["stdout"], res["stderr"]


def get_current_branch(repo_root: Path) -> str:
    rc, out, _ = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root, timeout=15)
    if rc == 0 and out.strip():
        return out.strip().splitlines()[0].strip()
    return ""


def resolve_base_commit(
    repo_root: Path,
    base_branch: str,
    *,
    prefer_origin_base: bool = False,
    fetch_base: bool = False,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Resolve base ref (optionally fetching first) to merge-base commit."""
    trimmed = base_branch.strip()
    if not trimmed:
        return None, None, "--base には空でないブランチ名またはコミット参照を指定してください。"

    if trimmed.startswith("refs/remotes/origin/"):
        normalized = "origin/" + trimmed[len("refs/remotes/origin/"):]
    elif trimmed.startswith("refs/heads/"):
        normalized = trimmed[len("refs/heads/"):]
    else:
        normalized = trimmed

    if fetch_base:
        fetch_branch = normalized[len("origin/"):] if normalized.startswith("origin/") else normalized
        refspec = f"+refs/heads/{fetch_branch}:refs/remotes/origin/{fetch_branch}"
        rc, out, err = _run_git(["fetch", "origin", refspec], cwd=repo_root, timeout=60)
        if rc != 0:
            detail = (err.strip() + " " + out.strip()).strip()
            return None, None, f"git fetch origin {refspec} に失敗しました: {detail}"

    use_origin_priority = prefer_origin_base or is_git_worktree(repo_root)
    candidates: List[Tuple[str, str]] = []
    if not normalized.startswith("origin/"):
        if use_origin_priority:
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
        rc, out, err = _run_git(["rev-parse", "--verify", "--quiet", spec], cwd=repo_root, timeout=15)
        if rc == 0 and out.strip():
            resolved_commit = out.strip().splitlines()[0].strip()
            resolved_ref = name
            break
        err_text = (err + " " + out).strip()
        if err_text:
            last_err = err_text

    if not resolved_commit or not resolved_ref:
        detail = f" ({last_err})" if last_err else ""
        return (
            None,
            None,
            f"比較元 '{base_branch}' を解決できませんでした。ブランチ名またはコミット指定を確認してください。{detail}",
        )

    mb_rc, mb_out, _ = _run_git(["merge-base", resolved_commit, "HEAD"], cwd=repo_root, timeout=15)
    if mb_rc == 0 and mb_out.strip():
        return mb_out.strip().splitlines()[0].strip(), resolved_ref, None
    return resolved_commit, resolved_ref, None


def collect_changed_files(
    repo_root: Path, base_commit: str
) -> Tuple[Optional[List[str]], Optional[str]]:
    """Collect changed files from base_commit..HEAD + staged + unstaged + untracked."""
    changed: Set[str] = set()
    rc, out, err = _run_git(
        ["diff", "--name-only", "--no-renames", f"{base_commit}..HEAD"],
        cwd=repo_root,
        timeout=30,
    )
    if rc != 0:
        detail = (err.strip() + " " + out.strip()).strip()
        return None, f"ベースコミット '{base_commit}' からの差分取得に失敗しました: {detail}"
    for line in out.splitlines():
        norm = normalize_path(line)
        if norm:
            changed.add(norm)

    for cmd in (
        ["diff", "--name-only", "--no-renames", "--cached"],
        ["diff", "--name-only", "--no-renames"],
        ["ls-files", "--others", "--exclude-standard"],
    ):
        w_rc, w_out, _ = _run_git(cmd, cwd=repo_root, timeout=30)
        if w_rc == 0:
            for line in w_out.splitlines():
                norm = normalize_path(line)
                if norm:
                    changed.add(norm)

    return sorted(changed), None


_FILTER_PLACEHOLDER_RE = re.compile(r'"\{filter\}"|\'\{filter\}\'|\{filter\}')
_WINDOWS_SHELL_FORBIDDEN_CHARS = frozenset('"%!\r\n\x00')


def _quote_shell_filter_expr(filter_expr: str, *, platform_name: Optional[str] = None) -> str:
    """Safely quote a filter expression for shell execution on POSIX or Windows."""
    if any(ch in filter_expr for ch in ("\r", "\n", "\x00")):
        raise ValueError(
            "--filter に改行または NUL 制御文字は指定できません。"
        )

    eff_os = platform_name if platform_name is not None else os.name
    if eff_os == "nt":
        bad_chars = sorted({ch for ch in filter_expr if ch in _WINDOWS_SHELL_FORBIDDEN_CHARS})
        if bad_chars or filter_expr.endswith("\\"):
            detail = ", ".join(repr(c) for c in bad_chars) if bad_chars else "末尾の '\\'"
            raise ValueError(
                f"Windows シェル実行 (command: str) の --filter に危険な文字 ({detail}) は使用できません。"
                "コマンドをリスト形式 (command: [...]) で定義するか、該当文字を除いて指定してください。"
            )
        # Inside cmd.exe double quotes, | & > < ^ ( ) and spaces are literal
        # as long as ", %, !, CR/LF, and trailing backslash are rejected.
        return f'"{filter_expr}"'

    return shlex.quote(filter_expr)


def apply_filter_arg(
    command: str | List[str],
    filter_arg: str,
    filter_expr: str,
    *,
    platform_name: Optional[str] = None,
) -> str | List[str]:
    """Attach `filter_arg` (safely interpolating `{filter}`) to a custom gate command."""
    if not filter_expr or not filter_arg.strip():
        return list(command) if isinstance(command, list) else command

    if any(ch in filter_expr for ch in ("\r", "\n", "\x00")):
        raise ValueError("--filter に改行または NUL 制御文字は指定できません。")

    if isinstance(command, list):
        # Always split filter_arg with posix=True so quoted placeholders like
        # '-k "{filter}"' do not retain literal quotes on Windows.
        tokens = shlex.split(filter_arg, posix=True)
        expanded: List[str] = []
        replaced = False
        for tok in tokens:
            if "{filter}" in tok:
                expanded.append(tok.replace("{filter}", filter_expr))
                replaced = True
            else:
                expanded.append(tok)
        if not replaced:
            expanded.append(filter_expr)
        return [*command, *expanded]

    # String command executed via shell: replace outer quotes around {filter} as well
    quoted = _quote_shell_filter_expr(filter_expr, platform_name=platform_name)
    if _FILTER_PLACEHOLDER_RE.search(filter_arg):
        suffix = _FILTER_PLACEHOLDER_RE.sub(lambda _: quoted, filter_arg)
    else:
        suffix = f"{filter_arg} {quoted}"
    return f"{command} {suffix}"


def _tail_lines(text: str, max_lines: int = 20) -> List[str]:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if len(lines) <= max_lines:
        return lines
    return lines[-max_lines:]


def _parse_json_safe(text: str) -> Optional[Dict[str, Any]]:
    stripped = text.strip()
    if not stripped:
        return None
    try:
        data = json.loads(stripped)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _run_core_gate(
    gate_id: str,
    gate_name: str,
    script_name: str,
    *,
    repo_root: Path,
    base_commit: str,
    changed_files: Sequence[str],
    cfg: Dict[str, Any],
    config_path: Optional[str],
    full_mode: bool,
    extra_options: Sequence[str],
) -> Dict[str, Any]:
    script_path = _TOOLS_DIR / script_name
    if not script_path.is_file():
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "core",
            "required": True,
            "status": "FAILED",
            "exit_code": -1,
            "timed_out": False,
            "duration_seconds": 0.0,
            "warning_count": 0,
            "error_count": 1,
            "summary": f"コア検証スクリプトが見つかりません: {script_path}",
            "details": [],
            "report": None,
        }

    spec_cfg = cfg["spec"]
    cmd: List[str] = [sys.executable, str(script_path), "--repo-root", str(repo_root), "--json"]
    if config_path:
        cmd.extend(["--config", str(config_path)])

    sub_env: Optional[Dict[str, str]] = None
    if gate_id == "canon-guard":
        disallowed_opts = _find_disallowed_canon_guard_options(extra_options)
        if disallowed_opts:
            allowed_desc = ", ".join(sorted(ALLOWED_CANON_GUARD_OPTIONS))
            return {
                "id": gate_id,
                "name": gate_name,
                "kind": "core",
                "required": True,
                "status": "FAILED",
                "exit_code": 1,
                "timed_out": False,
                "duration_seconds": 0.0,
                "warning_count": 0,
                "error_count": len(disallowed_opts),
                "summary": (
                    "Verifier 保護違反: gates.core.canon_guard.options に許可されていないオプション "
                    f"({', '.join(disallowed_opts)}) が設定されています (許可: {allowed_desc})。"
                ),
                "details": [
                    "verify_loop.py の canon-guard では --validate 以外の追加オプション指定は禁止されています。",
                    "cldd.yml の gates.core.canon_guard.options から未許可オプションを削除してください。",
                ],
                "report": None,
            }
        # Strip human-only override env var case-insensitively so verify_loop always enforces strict Canon protection
        sub_env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() != HUMAN_CANON_APPROVAL_ENV
        }
        cmd.extend(["--base", base_commit])
        canon_changed = any(is_under_dir(f, spec_cfg["canon_dir"]) for f in changed_files)
        if full_mode or canon_changed:
            cmd.append("--validate")
    elif gate_id == "spec-sync":
        cmd.extend(["--strict", "--base", base_commit])
        link_targets = list(spec_cfg["link_check_targets"])
        spec_related_changed = any(
            is_under_dir(f, target) for f in changed_files for target in link_targets
        )
        if full_mode or spec_related_changed:
            cmd.append("--validate")
    elif gate_id == "commit-messages":
        cmd.extend(["--base", base_commit])

    cmd.extend(extra_options)

    exec_res = run_process_with_timeout(cmd, cwd=repo_root, timeout_sec=120, env=sub_env)
    parsed = _parse_json_safe(exec_res["stdout"])

    if exec_res["start_failed"]:
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "core",
            "required": True,
            "status": "FAILED",
            "exit_code": -1,
            "timed_out": False,
            "duration_seconds": exec_res["duration_seconds"],
            "warning_count": 0,
            "error_count": 1,
            "summary": f"コアゲート '{gate_id}' の起動に失敗しました: {exec_res['start_error']}",
            "details": [],
            "report": None,
        }

    if exec_res["timed_out"]:
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "core",
            "required": True,
            "status": "FAILED",
            "exit_code": -1,
            "timed_out": True,
            "duration_seconds": exec_res["duration_seconds"],
            "warning_count": 0,
            "error_count": 1,
            "summary": f"コアゲート '{gate_id}' がタイムアウトしました (120秒超過)。",
            "details": _tail_lines(exec_res["stderr"] + "\n" + exec_res["stdout"]),
            "report": None,
        }

    passed = exec_res["exit_code"] == 0
    details: List[str] = []
    warning_count = 0
    error_count = 0 if passed else 1
    summary = f"{gate_name} {'合格' if passed else '失敗'} (exit={exec_res['exit_code']}, {exec_res['duration_seconds']}s)"

    if parsed is not None:
        if gate_id == "canon-guard":
            summary = parsed.get("summary") or summary
            warning_count = len(parsed.get("warnings") or [])
            error_count = int(parsed.get("blocking_count") or (0 if passed else 1))
            if parsed.get("error_message"):
                details.append(parsed["error_message"])
            for item in parsed.get("changed_canon_files") or []:
                if parsed.get("unauthorized_canon_edit"):
                    details.append(f"[{item.get('status', 'M')}] {item.get('path', '')}")
            for err in parsed.get("validation_errors") or []:
                details.append(f"[{err.get('rule_id', '')}] {err.get('file', '')}:{err.get('line', 0)} {err.get('message', '')}")
            # Defense-in-depth: fail if strict Read-Only Canon Guard was bypassed, redirected, or not fully enforced
            base_matches = str(parsed.get("resolved_base_commit") or "") == base_commit
            canon_dir_matches = (
                normalize_path(str(parsed.get("canon_dir") or "")).rstrip("/")
                == normalize_path(spec_cfg["canon_dir"]).rstrip("/")
            )
            strict_ok = (
                bool(parsed.get("diff_executed", False))
                and (not full_mode or bool(parsed.get("validate_executed", False)))
                and (not bool(parsed.get("allow_canon_edit", False)))
                and bool(parsed.get("strict_guard_enforced", False))
                and base_matches
                and canon_dir_matches
            )
            if passed and not strict_ok:
                passed = False
                error_count = max(error_count, 1)
                violation = (
                    "Verifier 保護違反: canon-guard が厳格 Read-Only モードで実行されていません "
                    "(allow_canon_edit・比較ベース/原典ディレクトリ不一致・または diff/validate 未実行)。"
                )
                details.insert(0, violation)
                summary = violation
        elif gate_id == "spec-sync":
            if parsed.get("error_message"):
                details.append(parsed["error_message"])
                summary = f"仕様書同期検証エラー: {parsed['error_message']}"
            else:
                missing_primary = parsed.get("primary_missing") or []
                missing_specs = parsed.get("missing_specs") or []
                broken_links = parsed.get("broken_links") or []
                outside_links = (
                    parsed.get("outside_spec_links")
                    or (parsed.get("validation") or {}).get("outside_spec_links")
                    or []
                )
                toc_err = int(parsed.get("toc_error_count") or 0)
                error_count = (
                    len(missing_primary)
                    + len(missing_specs)
                    + len(broken_links)
                    + len(outside_links)
                    + toc_err
                )
                if not passed and error_count == 0:
                    error_count = 1
                for item in missing_primary:
                    details.append(f"Primary 未更新: {item.get('spec', '')}")
                for m in missing_specs:
                    details.append(f"spec_map 不在仕様書: {m}")
                for bl in broken_links:
                    details.append(f"リンク切れ: {bl.get('source_file', '')}:{bl.get('line', 0)} -> {bl.get('target', '')}")
                for ol in outside_links:
                    details.append(f"仕様書外リンク: {ol.get('source_file', '')}:{ol.get('line', 0)} -> {ol.get('target', '')}")
                outside_part = f", 仕様書外リンク: {len(outside_links)}" if outside_links else ""
                summary = (
                    f"仕様書同期検証{'合格' if passed else '失敗'} "
                    f"(Primary未更新: {len(missing_primary)}, リンク切れ: {len(broken_links)}{outside_part}, {exec_res['duration_seconds']}s)"
                )
        elif gate_id == "commit-messages":
            warning_count = int(parsed.get("warning_count") or 0)
            error_count = int(parsed.get("error_count") or (0 if passed else 1))
            if parsed.get("error_message"):
                details.append(parsed["error_message"])
                summary = f"コミットメッセージ検証エラー: {parsed['error_message']}"
            else:
                for r in parsed.get("results") or []:
                    for e in r.get("errors") or []:
                        details.append(f"[{e.get('code', '')}] {r.get('header', '')}: {e.get('message', '')}")
                summary = (
                    f"コミットメッセージ検証{'合格' if passed else '失敗'} "
                    f"(対象: {parsed.get('checked_count', 0)}件, エラー: {error_count}件, 警告: {warning_count}件)"
                )
    elif gate_id == "canon-guard" and passed:
        passed = False
        error_count = 1
        violation = (
            "Verifier 保護違反: canon-guard から厳格検証の JSON レポートを取得できませんでした。"
        )
        details = [violation, *_tail_lines(exec_res["stderr"] + "\n" + exec_res["stdout"])]
        summary = violation
    elif not passed:
        details = _tail_lines(exec_res["stderr"] + "\n" + exec_res["stdout"])

    return {
        "id": gate_id,
        "name": gate_name,
        "kind": "core",
        "required": True,
        "status": "PASSED" if passed else "FAILED",
        "exit_code": exec_res["exit_code"],
        "timed_out": False,
        "duration_seconds": exec_res["duration_seconds"],
        "warning_count": warning_count,
        "error_count": error_count,
        "summary": summary,
        "details": details,
        "report": parsed,
    }


def _run_custom_gate(
    gate_cfg: Dict[str, Any],
    *,
    repo_root: Path,
    changed_files: Sequence[str],
    full_mode: bool,
    fast_mode: bool,
    filter_expr: str,
) -> Dict[str, Any]:
    gate_id = gate_cfg["id"]
    gate_name = gate_cfg["name"]
    required = bool(gate_cfg.get("required", True))
    skip_in_fast = bool(gate_cfg.get("skip_in_fast", False))
    when_changed = list(gate_cfg.get("when_changed") or [])
    timeout_sec = int(gate_cfg.get("timeout_sec", 300))
    filter_arg = str(gate_cfg.get("filter_arg") or "")
    working_dir_rel = str(gate_cfg.get("working_dir") or ".")

    if fast_mode and skip_in_fast and not full_mode:
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "custom",
            "required": required,
            "status": "SKIPPED",
            "exit_code": 0,
            "timed_out": False,
            "duration_seconds": 0.0,
            "warning_count": 0,
            "error_count": 0,
            "summary": f"--fast モードかつ skip_in_fast=true のためスキップしました。",
            "details": [],
            "report": None,
        }

    if not full_mode and when_changed and not matches_any_glob(changed_files, when_changed):
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "custom",
            "required": required,
            "status": "SKIPPED",
            "exit_code": 0,
            "timed_out": False,
            "duration_seconds": 0.0,
            "warning_count": 0,
            "error_count": 0,
            "summary": f"when_changed ({', '.join(when_changed)}) に一致する変更がないためスキップしました。",
            "details": [],
            "report": None,
        }

    work_dir = (repo_root / working_dir_rel).resolve()
    if not work_dir.is_dir():
        status = "FAILED" if required else "WARN"
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "custom",
            "required": required,
            "status": status,
            "exit_code": -1,
            "timed_out": False,
            "duration_seconds": 0.0,
            "warning_count": 0 if required else 1,
            "error_count": 1 if required else 0,
            "summary": f"working_dir が存在しません: {work_dir}",
            "details": [],
            "report": None,
        }

    effective_filter = "" if full_mode else filter_expr
    try:
        effective_cmd = apply_filter_arg(gate_cfg["command"], filter_arg, effective_filter)
    except ValueError as exc:
        status = "FAILED" if required else "WARN"
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "custom",
            "required": required,
            "status": status,
            "exit_code": 1,
            "timed_out": False,
            "duration_seconds": 0.0,
            "warning_count": 0 if required else 1,
            "error_count": 1 if required else 0,
            "summary": f"--filter 引数の検証に失敗しました: {exc}",
            "details": [str(exc)],
            "report": None,
        }
    gate_env = gate_cfg.get("env") or {}
    merged_env: Optional[Dict[str, str]] = None
    if gate_env:
        merged_env = os.environ.copy()
        merged_env.update(gate_env)
    exec_res = run_process_with_timeout(
        effective_cmd, cwd=work_dir, timeout_sec=timeout_sec, env=merged_env
    )

    if exec_res["start_failed"]:
        status = "FAILED" if required else "WARN"
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "custom",
            "required": required,
            "status": status,
            "exit_code": -1,
            "timed_out": False,
            "duration_seconds": exec_res["duration_seconds"],
            "warning_count": 0 if required else 1,
            "error_count": 1 if required else 0,
            "summary": f"コマンド起動失敗: {exec_res['start_error']}",
            "details": [exec_res["command"]],
            "report": None,
        }

    if exec_res["timed_out"]:
        status = "FAILED" if required else "WARN"
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "custom",
            "required": required,
            "status": status,
            "exit_code": -1,
            "timed_out": True,
            "duration_seconds": exec_res["duration_seconds"],
            "warning_count": 0 if required else 1,
            "error_count": 1 if required else 0,
            "summary": f"タイムアウトによりプロセスツリーを強制終了しました ({timeout_sec}秒超過)。",
            "details": _tail_lines(exec_res["stderr"] + "\n" + exec_res["stdout"]),
            "report": None,
        }

    passed = exec_res["exit_code"] == 0
    if passed:
        return {
            "id": gate_id,
            "name": gate_name,
            "kind": "custom",
            "required": required,
            "status": "PASSED",
            "exit_code": 0,
            "timed_out": False,
            "duration_seconds": exec_res["duration_seconds"],
            "warning_count": 0,
            "error_count": 0,
            "summary": f"{gate_name} 合格 (exit=0, {exec_res['duration_seconds']}s)",
            "details": [],
            "report": None,
        }

    status = "FAILED" if required else "WARN"
    return {
        "id": gate_id,
        "name": gate_name,
        "kind": "custom",
        "required": required,
        "status": status,
        "exit_code": exec_res["exit_code"],
        "timed_out": False,
        "duration_seconds": exec_res["duration_seconds"],
        "warning_count": 0 if required else 1,
        "error_count": 1 if required else 0,
        "summary": (
            f"{gate_name} {'失敗' if required else '警告終了(任意ゲート)'} "
            f"(exit={exec_res['exit_code']}, {exec_res['duration_seconds']}s)"
        ),
        "details": _tail_lines(exec_res["stderr"] + "\n" + exec_res["stdout"]),
        "report": None,
    }


def _normalize_only_gates(
    raw_only_gates: Optional[Sequence[str]],
    custom_gate_ids: Sequence[str],
) -> Tuple[Optional[Set[str]], Optional[str]]:
    """Parse and validate `--only-gate` values."""
    if not raw_only_gates:
        return None, None

    requested: Set[str] = set()
    known_custom = set(custom_gate_ids)
    unknown: List[str] = []

    for item in raw_only_gates:
        for token in item.split(","):
            t = token.strip()
            if not t:
                continue
            if t in CORE_GATE_ALIAS_MAP:
                requested.add(CORE_GATE_ALIAS_MAP[t])
            elif t in known_custom:
                requested.add(t)
            else:
                unknown.append(t)

    if unknown:
        valid_ids = [g[0] for g in CORE_GATE_SPECS] + list(custom_gate_ids)
        return (
            None,
            f"未知のゲート ID が --only-gate に指定されました: {', '.join(unknown)} "
            f"(有効な ID: {', '.join(valid_ids)})",
        )
    if not requested:
        valid_ids = [g[0] for g in CORE_GATE_SPECS] + list(custom_gate_ids)
        return (
            None,
            f"--only-gate に有効なゲート ID が指定されていません "
            f"(有効な ID: {', '.join(valid_ids)})",
        )
    return requested, None


def run_verify_loop(
    *,
    repo_root: Path,
    config_path: Optional[str] = None,
    full_mode: bool = False,
    fast_mode: bool = False,
    base_branch: Optional[str] = None,
    prefer_origin_base: bool = False,
    fetch_base: bool = False,
    filter_expr: str = "",
    only_gates: Optional[Sequence[str]] = None,
    no_lock: bool = False,
    lock_timeout_sec: float = 300.0,
) -> Dict[str, Any]:
    """Execute the full verification pipeline and return a structured report dict."""
    overall_start = time.monotonic()
    timestamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    mode = "full" if full_mode else ("fast" if fast_mode else "default")

    def _error_report(msg: str, *, base: str = "", branch: str = "", lock_wait: float = 0.0) -> Dict[str, Any]:
        return {
            "timestamp": timestamp,
            "overall_passed": False,
            "exit_code": 1,
            "repo_root": str(repo_root),
            "branch_name": branch,
            "mode": mode,
            "full_mode": full_mode,
            "fast_mode": fast_mode,
            "base_branch": base,
            "resolved_base_ref": "",
            "resolved_base_commit": "",
            "filter": filter_expr,
            "only_gates": list(only_gates or []),
            "lock_used": not no_lock,
            "lock_wait_seconds": lock_wait,
            "changed_files_count": 0,
            "total_duration_seconds": round(time.monotonic() - overall_start, 2),
            "error_message": msg,
            "canon_guard_evidence": _build_canon_guard_evidence([], full_mode=full_mode),
            "gates": [],
        }

    if full_mode and fast_mode:
        return _error_report("--full と --fast は同時に指定できません。")

    if full_mode and only_gates:
        return _error_report("--full 指定時は --only-gate によるゲートスキップは禁止されています。")

    if full_mode and filter_expr.strip():
        return _error_report("--full 指定時は --filter によるテスト絞り込みは禁止されています。")

    try:
        cfg = load_cldd_config(repo_root, config_path=config_path)
    except ClddConfigError as exc:
        return _error_report(str(exc))

    effective_base = base_branch if base_branch is not None else cfg["project"]["default_branch"]
    custom_gates = list(cfg["gates"]["custom"])
    only_set, only_err = _normalize_only_gates(
        only_gates, [g["id"] for g in custom_gates]
    )
    if only_err:
        return _error_report(only_err, base=effective_base)

    branch_name = get_current_branch(repo_root)
    log_dir = cfg["git"]["log_dir"]
    main_repo_root = resolve_main_repo_root(repo_root)
    lock_path = (main_repo_root / log_dir / "verify_loop.lock").resolve()

    lock_obj: Optional[CrossPlatformFileLock] = None
    lock_wait = 0.0
    if not no_lock:
        lock_obj = CrossPlatformFileLock(lock_path, timeout_sec=lock_timeout_sec)
        try:
            lock_wait = lock_obj.acquire()
        except LockTimeoutError as exc:
            return _error_report(str(exc), base=effective_base, branch=branch_name, lock_wait=lock_obj.wait_seconds)
        except OSError as exc:
            return _error_report(
                f"検証ロック ({lock_path}) の取得に失敗しました: {exc}",
                base=effective_base,
                branch=branch_name,
            )

    try:
        merge_base, resolved_ref, resolve_err = resolve_base_commit(
            repo_root,
            effective_base,
            prefer_origin_base=prefer_origin_base,
            fetch_base=fetch_base,
        )
        if resolve_err or not merge_base or not resolved_ref:
            return _error_report(
                resolve_err or f"比較元 '{effective_base}' を解決できませんでした。",
                base=effective_base,
                branch=branch_name,
                lock_wait=lock_wait,
            )

        changed_files, diff_err = collect_changed_files(repo_root, merge_base)
        if diff_err or changed_files is None:
            return _error_report(
                diff_err or "変更ファイルの収集に失敗しました。",
                base=effective_base,
                branch=branch_name,
                lock_wait=lock_wait,
            )

        gate_results: List[Dict[str, Any]] = []
        overall_passed = True
        core_cfg = cfg["gates"]["core"]

        # 1. Built-in core gates
        for gate_id, cfg_key, gate_name, script_name in CORE_GATE_SPECS:
            entry = core_cfg[cfg_key]
            enabled = bool(entry.get("enabled", True))
            extra_options = list(entry.get("options") or [])

            if only_set is not None and gate_id not in only_set:
                gate_results.append({
                    "id": gate_id,
                    "name": gate_name,
                    "kind": "core",
                    "required": True,
                    "status": "SKIPPED",
                    "exit_code": 0,
                    "timed_out": False,
                    "duration_seconds": 0.0,
                    "warning_count": 0,
                    "error_count": 0,
                    "summary": "--only-gate 対象外のためスキップしました。",
                    "details": [],
                    "report": None,
                })
                continue

            if not enabled:
                if full_mode and gate_id == "canon-guard":
                    gate_results.append({
                        "id": gate_id,
                        "name": gate_name,
                        "kind": "core",
                        "required": True,
                        "status": "FAILED",
                        "exit_code": 1,
                        "timed_out": False,
                        "duration_seconds": 0.0,
                        "warning_count": 0,
                        "error_count": 1,
                        "summary": (
                            "Verifier 保護違反: --full モードでは "
                            "gates.core.canon_guard.enabled: false による原典保護の無効化は禁止されています。"
                        ),
                        "details": [
                            "cldd.yml の gates.core.canon_guard.enabled を true に設定して再実行してください。",
                        ],
                        "report": None,
                    })
                    overall_passed = False
                    continue
                gate_results.append({
                    "id": gate_id,
                    "name": gate_name,
                    "kind": "core",
                    "required": False,
                    "status": "SKIPPED",
                    "exit_code": 0,
                    "timed_out": False,
                    "duration_seconds": 0.0,
                    "warning_count": 0,
                    "error_count": 0,
                    "summary": "cldd.yml で無効化 (enabled: false) されているためスキップしました。",
                    "details": [],
                    "report": None,
                })
                continue

            res = _run_core_gate(
                gate_id,
                gate_name,
                script_name,
                repo_root=repo_root,
                base_commit=merge_base,
                changed_files=changed_files,
                cfg=cfg,
                config_path=config_path,
                full_mode=full_mode,
                extra_options=extra_options,
            )
            gate_results.append(res)
            if res["status"] == "FAILED":
                overall_passed = False

        # 2. Custom plugin gates
        for custom_gate in custom_gates:
            gate_id = custom_gate["id"]
            if only_set is not None and gate_id not in only_set:
                gate_results.append({
                    "id": gate_id,
                    "name": custom_gate["name"],
                    "kind": "custom",
                    "required": bool(custom_gate.get("required", True)),
                    "status": "SKIPPED",
                    "exit_code": 0,
                    "timed_out": False,
                    "duration_seconds": 0.0,
                    "warning_count": 0,
                    "error_count": 0,
                    "summary": "--only-gate 対象外のためスキップしました。",
                    "details": [],
                    "report": None,
                })
                continue

            res = _run_custom_gate(
                custom_gate,
                repo_root=repo_root,
                changed_files=changed_files,
                full_mode=full_mode,
                fast_mode=fast_mode,
                filter_expr=filter_expr,
            )
            gate_results.append(res)
            if res["status"] == "FAILED":
                overall_passed = False

        total_duration = round(time.monotonic() - overall_start, 2)
        canon_guard_evidence = _build_canon_guard_evidence(
            gate_results,
            full_mode=full_mode,
            expected_base_commit=merge_base,
            expected_canon_dir=cfg["spec"]["canon_dir"],
        )
        return {
            "timestamp": timestamp,
            "overall_passed": overall_passed,
            "exit_code": 0 if overall_passed else 1,
            "repo_root": str(repo_root),
            "branch_name": branch_name,
            "mode": mode,
            "full_mode": full_mode,
            "fast_mode": fast_mode,
            "base_branch": effective_base,
            "resolved_base_ref": resolved_ref,
            "resolved_base_commit": merge_base,
            "filter": filter_expr,
            "only_gates": sorted(only_set) if only_set is not None else [],
            "lock_used": not no_lock,
            "lock_wait_seconds": lock_wait,
            "changed_files_count": len(changed_files),
            "total_duration_seconds": total_duration,
            "error_message": "",
            "canon_guard_evidence": canon_guard_evidence,
            "gates": gate_results,
        }
    finally:
        if lock_obj is not None:
            lock_obj.release()


def format_text_report(report: Dict[str, Any]) -> str:
    """Format human-readable summary of verification results."""
    lines: List[str] = []
    lines.append("=" * 72)
    lines.append(
        f"CLDD Verifier 検証サマリ (モード: {report['mode']} / "
        f"合計所要時間: {report['total_duration_seconds']}秒)"
    )
    lines.append("=" * 72)

    if report.get("error_message"):
        lines.append(f"  [ERROR] {report['error_message']}")
        lines.append("-" * 72)
        lines.append("  最終判定: FAIL (終了コード: 1)")
        lines.append("=" * 72)
        return "\n".join(lines)

    if report.get("resolved_base_ref"):
        lines.append(
            f"  比較ベース: {report['resolved_base_ref']} "
            f"({report['resolved_base_commit'][:12]}) | 変更ファイル: {report['changed_files_count']}件"
        )
    if report.get("lock_used") and report.get("lock_wait_seconds", 0) > 0:
        lines.append(f"  ロック待機: {report['lock_wait_seconds']}秒")

    cg_ev = report.get("canon_guard_evidence")
    if isinstance(cg_ev, dict):
        if cg_ev.get("executed"):
            strict_label = "STRICT" if cg_ev.get("strict_mode") else "NON-STRICT"
            lines.append(
                f"  原典保護証跡: {strict_label} "
                f"(allow_canon_edit={str(bool(cg_ev.get('allow_canon_edit'))).lower()}, "
                f"原典変更={cg_ev.get('changed_canon_count', 0)}件, "
                f"無断改変={str(bool(cg_ev.get('unauthorized_canon_edit'))).lower()})"
            )
        else:
            lines.append("  原典保護証跡: NOT_EXECUTED")

    for g in report.get("gates") or []:
        lines.append(
            f"  [{g['status']:<7}] {g['id']:<18} ({g['duration_seconds']:6.2f}s) | "
            f"Warn:{g['warning_count']} Err:{g['error_count']} | {g['summary']}"
        )
        if g["status"] in ("FAILED", "WARN"):
            for detail in (g.get("details") or [])[:10]:
                lines.append(f"            - {detail}")

    lines.append("-" * 72)
    if report["overall_passed"]:
        lines.append("  最終判定: PASS (終了コード: 0)")
    else:
        lines.append("  最終判定: FAIL (終了コード: 1)")
    lines.append("=" * 72)
    return "\n".join(lines)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CLDD 汎用統合検証ハーネス (コアゲート + cldd.yml カスタムゲート統一実行)"
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--full",
        action="store_true",
        help="最終完了ゲートモード。全有効コアゲート・全必須カスタムゲートのスキップを禁止して実行する",
    )
    mode_group.add_argument(
        "--fast",
        action="store_true",
        help="高速イテレーションモード。skip_in_fast=true のカスタムゲートをスキップする",
    )
    parser.add_argument(
        "--base",
        default=None,
        help="比較対象ベースブランチ/コミット (既定: cldd.yml の project.default_branch)",
    )
    parser.add_argument(
        "--prefer-origin-base",
        action="store_true",
        help="比較元解決時にローカルブランチより origin/<base> を優先する (worktree 内では自動有効)",
    )
    parser.add_argument(
        "--fetch-base",
        action="store_true",
        help="比較元解決前に git fetch origin <base> を実行して最新化する",
    )
    parser.add_argument(
        "--filter",
        dest="filter_expr",
        default="",
        help="カスタムゲートの filter_arg へ差し込むフィルタ式",
    )
    parser.add_argument(
        "--only-gate",
        action="append",
        default=None,
        help="指定したゲート ID のみ実行する (カンマ区切りまたは複数回指定可。--full と併用不可)",
    )
    parser.add_argument(
        "--no-lock",
        action="store_true",
        help="並列ワークツリー間ファイルロックを無効化する",
    )
    parser.add_argument(
        "--lock-timeout",
        type=float,
        default=300.0,
        help="ファイルロック取得のタイムアウト秒数 (既定: 300)",
    )
    parser.add_argument(
        "--json-out",
        default=None,
        help="構造化 JSON レポートの出力先ファイルパス",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="構造化 JSON レポートを標準出力へ出力する",
    )
    parser.add_argument(
        "--repo-root",
        default=None,
        help="検証対象リポジトリルート (省略時は自動解決)",
    )
    parser.add_argument(
        "--config",
        default=None,
        help="cldd.yml のパスを明示指定する",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    repo_root = resolve_repo_root(args.repo_root)
    report = run_verify_loop(
        repo_root=repo_root,
        config_path=args.config,
        full_mode=bool(args.full),
        fast_mode=bool(args.fast),
        base_branch=args.base,
        prefer_origin_base=bool(args.prefer_origin_base),
        fetch_base=bool(args.fetch_base),
        filter_expr=args.filter_expr,
        only_gates=args.only_gate,
        no_lock=bool(args.no_lock),
        lock_timeout_sec=args.lock_timeout,
    )

    json_text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.json_out:
        out_path = Path(args.json_out)
        if not out_path.is_absolute():
            out_path = (Path.cwd() / out_path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json_text + "\n", encoding="utf-8")

    if args.as_json:
        print(json_text)
    else:
        print(format_text_report(report))
        if args.json_out:
            print(f"  JSON レポート出力先: {args.json_out}")

    return int(report["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
