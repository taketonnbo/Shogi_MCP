"""Rust 自作将棋エンジン (`shogi-mcp-engine`) と USI 通信するスレッド安全クライアント.

- 開発環境（`engine/target/release`, `engine/target/debug`）および PyInstaller バンドル先の
  実行ファイルを自動解決する。
- 専用 stdout 読取スレッド＋キューにより Windows/POSIX 両環境でタイムアウト付き通信を行う。
- エンジン返却候補手はアプリ本体 `domain` の合法手集合で二重検証し、非合法手を絶対に通過させない
  (CN-ENG-INV-001)。
- 起動失敗・クラッシュ・タイムアウト時は例外でアプリを落とさず構造化フォールバック結果を返し、
  終了時・新規対局時・異常時に子プロセスを確実に終了・回収する (CN-ENG-006, CN-ENG-INV-004)。
"""

from __future__ import annotations

import atexit
import contextlib
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from shogi_mcp.domain import (
    Move,
    Position,
    ShogiError,
    apply_move,
    format_move_ja,
    generate_legal_moves,
    position_to_sfen,
)
from shogi_mcp.engine.models import CandidateMove, EngineAnalysisResult, StrengthLevel

logger = logging.getLogger(__name__)

ENGINE_BINARY_NAME: str = "shogi-mcp-engine.exe" if sys.platform == "win32" else "shogi-mcp-engine"
DEFAULT_HASH_MB: int = 32
DEFAULT_HANDSHAKE_TIMEOUT_SEC: float = 5.0
DEFAULT_ANALYSIS_TIMEOUT_SEC: float = 10.0


def resolve_engine_executable(explicit_path: Path | None = None) -> Path | None:
    """内蔵将棋エンジンバイナリの実在パスを解決する（見つからない場合は None）."""
    if explicit_path is not None:
        try:
            resolved_explicit = explicit_path.resolve()
        except OSError:
            return None
        return resolved_explicit if resolved_explicit.is_file() else None

    candidates: list[Path] = []
    env_path = os.environ.get("SHOGI_MCP_ENGINE_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))

    # PyInstaller 配布バンドル実行時の配置先
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / ENGINE_BINARY_NAME)
        meipass = getattr(sys, "_MEIPASS", None)
        if isinstance(meipass, str) and meipass:
            candidates.append(Path(meipass) / ENGINE_BINARY_NAME)

    # 開発環境（リポジトリルートおよびカレントディレクトリ配下）
    repo_root = Path(__file__).resolve().parents[3]
    for base in (repo_root, Path.cwd()):
        candidates.append(base / "engine" / "target" / "release" / ENGINE_BINARY_NAME)
        candidates.append(base / "engine" / "target" / "debug" / ENGINE_BINARY_NAME)

    seen: set[Path] = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


@dataclass(frozen=True)
class _ParsedInfoLine:
    depth: int
    multipv: int
    score_cp: int | None
    mate_plies: int | None
    nodes: int
    elapsed_ms: int
    pv: tuple[str, ...]


def _parse_usi_info_line(line: str) -> _ParsedInfoLine | None:
    """USI `info ... pv ...` 行を構造化データへパースする（非 PV 行は None）."""
    tokens = line.strip().split()
    if not tokens or tokens[0] != "info":
        return None
    if "string" in tokens[1:2]:
        return None

    depth = 0
    multipv = 1
    score_cp: int | None = None
    mate_plies: int | None = None
    nodes = 0
    elapsed_ms = 0
    pv: tuple[str, ...] = ()

    i = 1
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "depth" and i + 1 < n:
            with contextlib.suppress(ValueError):
                depth = int(tokens[i + 1])
            i += 2
        elif tok == "multipv" and i + 1 < n:
            with contextlib.suppress(ValueError):
                multipv = max(1, int(tokens[i + 1]))
            i += 2
        elif tok == "nodes" and i + 1 < n:
            with contextlib.suppress(ValueError):
                nodes = max(0, int(tokens[i + 1]))
            i += 2
        elif tok == "time" and i + 1 < n:
            with contextlib.suppress(ValueError):
                elapsed_ms = max(0, int(tokens[i + 1]))
            i += 2
        elif tok == "score" and i + 2 < n:
            kind = tokens[i + 1]
            raw_val = tokens[i + 2]
            if kind == "cp":
                with contextlib.suppress(ValueError):
                    score_cp = int(raw_val)
                i += 3
            elif kind == "mate":
                if raw_val.startswith("+"):
                    raw_val = raw_val[1:]
                with contextlib.suppress(ValueError):
                    mate_plies = int(raw_val)
                i += 3
            else:
                i += 2
        elif tok == "pv":
            pv = tuple(tokens[i + 1 :])
            break
        else:
            i += 1

    if not pv:
        return None
    return _ParsedInfoLine(
        depth=depth,
        multipv=multipv,
        score_cp=score_cp,
        mate_plies=mate_plies,
        nodes=nodes,
        elapsed_ms=elapsed_ms,
        pv=pv,
    )


def _sanitize_pv_with_domain(position: Position, raw_pv: tuple[str, ...]) -> tuple[str, ...]:
    """PV 読み筋をアプリ本体ドメイン上で 1 手ずつ合法性検証し、合法部分のみ返す."""
    cur = position
    clean: list[str] = []
    for move_usi in raw_pv:
        try:
            mv = Move.from_usi(move_usi)
            cur = apply_move(cur, mv)
            clean.append(mv.to_usi())
        except (ShogiError, ValueError):
            break
    return tuple(clean)


def _cleanup_weak_client(ref: weakref.ReferenceType[UsiEngineClient]) -> None:
    client = ref()
    if client is not None:
        with contextlib.suppress(Exception):
            client.close()


class UsiEngineClient:
    """`shogi-mcp-engine` 子プロセスを遅延起動・USI 制御・確実回収するクライアント."""

    def __init__(
        self,
        *,
        executable_path: Path | None = None,
        command: Sequence[str] | None = None,
        hash_mb: int = DEFAULT_HASH_MB,
        handshake_timeout_sec: float = DEFAULT_HANDSHAKE_TIMEOUT_SEC,
    ) -> None:
        self._explicit_path = executable_path
        self._explicit_command: tuple[str, ...] | None = (
            tuple(str(part) for part in command) if command is not None else None
        )
        self._hash_mb = max(1, min(256, hash_mb))
        self._handshake_timeout_sec = max(0.5, handshake_timeout_sec)

        # 解析直列化ロック（解析実行中保持）とプロセス参照ロック（stop/close 割り込み用）を分離
        self._io_lock = threading.Lock()
        self._proc_lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_queue: queue.Queue[str | None] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._closed = False
        self._cancel_requested = threading.Event()
        self._pending_new_game = threading.Event()
        self._current_level: StrengthLevel | None = None
        self._current_multi_pv: int | None = None

        atexit.register(_cleanup_weak_client, weakref.ref(self))

    @property
    def is_running(self) -> bool:
        """エンジン子プロセスが現在稼働中であれば True を返す."""
        with self._proc_lock:
            return self._proc is not None and self._proc.poll() is None

    def _start_reader_thread(
        self,
        proc: subprocess.Popen[str],
        out_queue: queue.Queue[str | None],
    ) -> threading.Thread:
        def _reader() -> None:
            stdout = proc.stdout
            if stdout is None:
                out_queue.put(None)
                return
            try:
                for line in stdout:
                    out_queue.put(line.rstrip("\r\n"))
            except (OSError, ValueError):
                pass
            finally:
                out_queue.put(None)

        thread = threading.Thread(target=_reader, name="shogi-usi-reader", daemon=True)
        thread.start()
        return thread

    def _send_line_unlocked(self, line: str) -> bool:
        """現在稼働中の子プロセス stdin へ 1 行送信する（失敗時 False）."""
        with self._proc_lock:
            proc = self._proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return False
            try:
                proc.stdin.write(line + "\n")
                proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def _read_line(
        self,
        out_queue: queue.Queue[str | None],
        deadline: float,
    ) -> tuple[str | None, bool]:
        """キューから 1 行読み取る。戻り値は `(line_or_eof_none, timed_out)`."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, True
        try:
            item = out_queue.get(timeout=remaining)
            return item, False
        except queue.Empty:
            return None, True

    def _terminate_process(self) -> None:
        """子プロセスへ `stop`/`quit` を送り、応答なければ強制終了して確実に回収する."""
        with self._proc_lock:
            proc = self._proc
            self._proc = None
            reader = self._reader_thread
            self._reader_thread = None
            self._current_level = None
            self._current_multi_pv = None

        if proc is None:
            return

        if proc.poll() is None and proc.stdin is not None:
            with contextlib.suppress(OSError, ValueError):
                proc.stdin.write("stop\nquit\n")
                proc.stdin.flush()

        if proc.stdin is not None:
            with contextlib.suppress(OSError, ValueError):
                proc.stdin.close()

        if proc.poll() is None:
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(OSError):
                        proc.kill()
                    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                        proc.wait(timeout=1.0)

        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                with contextlib.suppress(OSError, ValueError):
                    stream.close()

        if reader is not None and reader.is_alive():
            reader.join(timeout=0.5)

    def _ensure_started(self) -> tuple[bool, str | None, str | None]:
        """子プロセスが未起動なら起動・USI 初期化を行う."""
        if self._closed:
            return False, "engine_closed", "エンジンは終了済みです。"

        with self._proc_lock:
            if self._proc is not None and self._proc.poll() is None:
                return True, None, None

        # 既存の死亡プロセスがあれば確実に後始末
        self._terminate_process()

        if self._explicit_command is not None:
            launch_cmd = list(self._explicit_command)
        else:
            exe_path = resolve_engine_executable(self._explicit_path)
            if exe_path is None:
                return (
                    False,
                    "engine_not_found",
                    f"内蔵将棋エンジンバイナリ ({ENGINE_BINARY_NAME}) が見つかりません。",
                )
            launch_cmd = [str(exe_path)]

        creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            proc = subprocess.Popen(
                launch_cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
        except OSError as exc:
            logger.warning("内蔵将棋エンジンの起動に失敗しました: %s", exc)
            return False, "engine_start_failed", f"エンジンの起動に失敗しました: {exc}"

        out_queue: queue.Queue[str | None] = queue.Queue()
        reader = self._start_reader_thread(proc, out_queue)
        with self._proc_lock:
            self._proc = proc
            self._stdout_queue = out_queue
            self._reader_thread = reader
            self._current_level = None
            self._current_multi_pv = None

        # USI ハンドシェイク: usi -> usiok, setoption USI_Hash, isready -> readyok
        deadline = time.monotonic() + self._handshake_timeout_sec
        if not self._send_line_unlocked("usi"):
            self._terminate_process()
            return False, "engine_start_failed", "エンジンへの usi 送信に失敗しました。"

        if not self._wait_for_token(out_queue, "usiok", deadline):
            self._terminate_process()
            return False, "engine_start_failed", "エンジンから usiok 応答が得られませんでした。"

        if not self._send_line_unlocked(f"setoption name USI_Hash value {self._hash_mb}"):
            self._terminate_process()
            return False, "engine_start_failed", "USI_Hash オプション設定に失敗しました。"

        if not self._send_line_unlocked("isready"):
            self._terminate_process()
            return False, "engine_start_failed", "isready 送信に失敗しました。"

        if not self._wait_for_token(out_queue, "readyok", deadline):
            self._terminate_process()
            return False, "engine_start_failed", "エンジンから readyok 応答が得られませんでした。"

        return True, None, None

    def _wait_for_token(
        self,
        out_queue: queue.Queue[str | None],
        expected: str,
        deadline: float,
    ) -> bool:
        while True:
            if self._closed or self._cancel_requested.is_set():
                return False
            slice_deadline = min(deadline, time.monotonic() + 0.1)
            line, timed_out = self._read_line(out_queue, slice_deadline)
            if timed_out:
                if time.monotonic() >= deadline:
                    return False
                continue
            if line is None:
                return False
            if line.strip() == expected:
                return True

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = DEFAULT_ANALYSIS_TIMEOUT_SEC,
    ) -> EngineAnalysisResult:
        """指定局面を読み取り専用で解析し、ドメイン二重検証済みの候補手・評価値・PV を返す."""
        legal_moves = generate_legal_moves(position)
        if not legal_moves:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                candidates=(),
                best_move=None,
                error_code="no_legal_moves",
                error_message="現在局面には合法手がありません（詰み）。",
            )

        legal_map: dict[str, Move] = {m.to_usi(): m for m in legal_moves}
        requested_multi_pv = max(1, min(10, multi_pv, len(legal_moves)))
        effective_timeout = max(0.5, timeout_sec)

        with self._io_lock:
            if self._closed:
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    error_code="engine_closed",
                    error_message="エンジンは終了済みです。",
                )
            self._cancel_requested.clear()
            ok, err_code, err_msg = self._ensure_started()
            if not ok:
                if self._closed:
                    return EngineAnalysisResult(
                        available=False,
                        strength_level=strength_level,
                        error_code="engine_closed",
                        error_message="エンジンは終了済みです。",
                    )
                if self._cancel_requested.is_set():
                    return EngineAnalysisResult(
                        available=False,
                        strength_level=strength_level,
                        error_code="cancelled",
                        error_message="エンジン解析が中断されました。",
                    )
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    error_code=err_code,
                    error_message=err_msg,
                )

            if self._closed:
                self._terminate_process()
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    error_code="engine_closed",
                    error_message="エンジンは終了済みです。",
                )
            if self._cancel_requested.is_set():
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    error_code="cancelled",
                    error_message="エンジン解析が中断されました。",
                )

            out_queue = self._stdout_queue
            # キュー内に残留した古い行を排出
            while not out_queue.empty():
                with contextlib.suppress(queue.Empty):
                    out_queue.get_nowait()

            # 保留中の新規対局リセットがあれば適用する
            if self._pending_new_game.is_set():
                self._pending_new_game.clear()
                if not self._send_line_unlocked("usinewgame"):
                    self._terminate_process()
                    return self._crashed_result(strength_level, "usinewgame 送信中に切断")

            # オプション変更時のみ setoption を送信
            if self._current_level != strength_level:
                if not self._send_line_unlocked(
                    f"setoption name StrengthLevel value {strength_level.value}"
                ):
                    self._terminate_process()
                    return self._crashed_result(strength_level, "StrengthLevel 設定中に切断")
                self._current_level = strength_level

            if self._current_multi_pv != requested_multi_pv:
                if not self._send_line_unlocked(
                    f"setoption name MultiPV value {requested_multi_pv}"
                ):
                    self._terminate_process()
                    return self._crashed_result(strength_level, "MultiPV 設定中に切断")
                self._current_multi_pv = requested_multi_pv

            # `go` 送信直前にも終了・キャンセルを再確認し、先行 stop の無効化・無駄探索を防ぐ
            if self._closed:
                self._terminate_process()
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    error_code="engine_closed",
                    error_message="エンジンは終了済みです。",
                )
            if self._cancel_requested.is_set():
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    error_code="cancelled",
                    error_message="エンジン解析が中断されました。",
                )

            sfen = position_to_sfen(position)
            go_cmd = f"go movetime {max(50, movetime_ms)}" if movetime_ms is not None else "go"

            if not (
                self._send_line_unlocked(f"position sfen {sfen}")
                and self._send_line_unlocked(go_cmd)
            ):
                self._terminate_process()
                return self._crashed_result(strength_level, "局面・思考コマンド送信中に切断")

            deadline = time.monotonic() + effective_timeout
            latest_by_rank: dict[int, _ParsedInfoLine] = {}
            best_move_raw: str | None = None
            timed_out = False
            crashed = False
            cancelled_abort = False

            while True:
                if self._closed:
                    self._terminate_process()
                    return EngineAnalysisResult(
                        available=False,
                        strength_level=strength_level,
                        error_code="engine_closed",
                        error_message="エンジンは終了済みです。",
                    )

                if self._cancel_requested.is_set():
                    cancelled_abort = True
                    self._send_line_unlocked("stop")
                    stop_deadline = time.monotonic() + 0.8
                    while True:
                        if self._closed:
                            self._terminate_process()
                            return EngineAnalysisResult(
                                available=False,
                                strength_level=strength_level,
                                error_code="engine_closed",
                                error_message="エンジンは終了済みです。",
                            )
                        s_slice = min(stop_deadline, time.monotonic() + 0.1)
                        sline, stimeout = self._read_line(out_queue, s_slice)
                        if stimeout:
                            if time.monotonic() >= stop_deadline:
                                self._terminate_process()
                                break
                            continue
                        if sline is None:
                            self._terminate_process()
                            break
                        if sline.startswith("bestmove "):
                            parts = sline.split()
                            if len(parts) >= 2:
                                best_move_raw = parts[1]
                            break
                    break

                slice_deadline = min(deadline, time.monotonic() + 0.1)
                line, is_timeout = self._read_line(out_queue, slice_deadline)
                if is_timeout:
                    if time.monotonic() < deadline:
                        continue
                    timed_out = True
                    # タイムアウト時は stop を送信して回収を試みる
                    self._send_line_unlocked("stop")
                    stop_deadline = time.monotonic() + 0.8
                    while True:
                        s_slice = min(stop_deadline, time.monotonic() + 0.1)
                        sline, stimeout = self._read_line(out_queue, s_slice)
                        if stimeout:
                            if time.monotonic() >= stop_deadline:
                                self._terminate_process()
                                break
                            continue
                        if sline is None:
                            self._terminate_process()
                            break
                        if sline.startswith("bestmove "):
                            parts = sline.split()
                            if len(parts) >= 2:
                                best_move_raw = parts[1]
                            break
                    break

                if line is None:
                    crashed = True
                    self._terminate_process()
                    break

                if line.startswith("info "):
                    parsed = _parse_usi_info_line(line)
                    if parsed is not None:
                        latest_by_rank[parsed.multipv] = parsed
                elif line.startswith("bestmove "):
                    parts = line.split()
                    if len(parts) >= 2:
                        best_move_raw = parts[1]
                    break

            if self._closed:
                self._terminate_process()
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    error_code="engine_closed",
                    error_message="エンジンは終了済みです。",
                )

            if crashed:
                return self._crashed_result(
                    strength_level,
                    "解析中に内蔵将棋エンジンが予期せず終了しました。",
                )

            candidates = self._build_verified_candidates(
                position,
                legal_map,
                latest_by_rank,
                best_move_raw,
            )

            verified_best: str | None = None
            if best_move_raw is not None and best_move_raw in legal_map:
                verified_best = best_move_raw
            elif candidates:
                verified_best = candidates[0].move_usi

            max_depth = max((c.depth for c in candidates), default=0)
            max_nodes = max((info.nodes for info in latest_by_rank.values()), default=0)
            max_elapsed = max((info.elapsed_ms for info in latest_by_rank.values()), default=0)

            if cancelled_abort or self._cancel_requested.is_set():
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    candidates=candidates,
                    best_move=verified_best,
                    depth=max_depth,
                    nodes=max_nodes,
                    elapsed_ms=max_elapsed,
                    error_code="cancelled",
                    error_message="エンジン解析が中断されました。",
                )

            if timed_out:
                return EngineAnalysisResult(
                    available=False,
                    strength_level=strength_level,
                    candidates=candidates,
                    best_move=verified_best,
                    depth=max_depth,
                    nodes=max_nodes,
                    elapsed_ms=max_elapsed,
                    error_code="engine_timeout",
                    error_message=(
                        f"エンジン解析がタイムアウト（{effective_timeout:.1f}秒）しました。"
                    ),
                )

            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                candidates=candidates,
                best_move=verified_best,
                depth=max_depth,
                nodes=max_nodes,
                elapsed_ms=max_elapsed,
            )

    @staticmethod
    def _build_verified_candidates(
        position: Position,
        legal_map: dict[str, Move],
        latest_by_rank: dict[int, _ParsedInfoLine],
        best_move_raw: str | None,
    ) -> tuple[CandidateMove, ...]:
        """エンジンの `info` / `bestmove` をドメイン合法手集合で二重検証して構築する."""
        verified: list[CandidateMove] = []
        seen_moves: set[str] = set()

        for rank_key in sorted(latest_by_rank):
            info = latest_by_rank[rank_key]
            first_usi = info.pv[0]
            if first_usi not in legal_map or first_usi in seen_moves:
                continue
            move_obj = legal_map[first_usi]
            seen_moves.add(first_usi)
            clean_pv = _sanitize_pv_with_domain(position, info.pv)
            if not clean_pv:
                clean_pv = (first_usi,)
            next_pos = apply_move(position, move_obj)
            verified.append(
                CandidateMove(
                    rank=len(verified) + 1,
                    move_usi=first_usi,
                    move_ja=format_move_ja(move_obj, next_pos),
                    score_cp=info.score_cp,
                    mate_plies=info.mate_plies,
                    pv=clean_pv,
                    depth=info.depth,
                )
            )

        # `info` が得られなかった場合でも合法な `bestmove` があれば 1 件候補として採用する
        if not verified and best_move_raw is not None and best_move_raw in legal_map:
            move_obj = legal_map[best_move_raw]
            next_pos = apply_move(position, move_obj)
            verified.append(
                CandidateMove(
                    rank=1,
                    move_usi=best_move_raw,
                    move_ja=format_move_ja(move_obj, next_pos),
                    score_cp=None,
                    mate_plies=None,
                    pv=(best_move_raw,),
                    depth=0,
                )
            )

        return tuple(verified)

    @staticmethod
    def _crashed_result(level: StrengthLevel, message: str) -> EngineAnalysisResult:
        return EngineAnalysisResult(
            available=False,
            strength_level=level,
            error_code="engine_crashed",
            error_message=message,
        )

    def cancel_current_analysis(self) -> None:
        """進行中の解析へ中断要求 (`stop`) を送る（別スレッドから安全に呼出可能）."""
        self._cancel_requested.set()
        self._send_line_unlocked("stop")

    def notify_new_game(self) -> None:
        """新規対局開始時に進行中解析を非ブロッキング中断し、`usinewgame` を適用・予約する.

        GUI メインスレッドから呼ばれても `_io_lock` を無制限待機しない (CN-ENG-INV-002)。
        解析実行中でロックを即時取得できない場合は中断要求のみ送出し、次回 `analyze()` 冒頭で
        `usinewgame` を適用する。
        """
        self._pending_new_game.set()
        self.cancel_current_analysis()
        if self._io_lock.acquire(blocking=False):
            try:
                if self.is_running:
                    self._send_line_unlocked("usinewgame")
                self._pending_new_game.clear()
            finally:
                self._io_lock.release()

    def close(self) -> None:
        """エンジン子プロセスを有限時間内に確実に終了・回収する（冪等: CN-ENG-INV-004）."""
        self._closed = True
        self._cancel_requested.set()
        self._send_line_unlocked("stop")
        acquired = self._io_lock.acquire(timeout=1.5)
        try:
            self._terminate_process()
        finally:
            if acquired:
                self._io_lock.release()
