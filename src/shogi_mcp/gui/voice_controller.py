"""非ブロッキング TTS 音声合成ワーカーおよび再生コントローラ (CN-AUD-003 / CN-APP-003).

- `QThreadPool` 上で `TtsBackend.warmup()` および文単位の `TtsBackend.synthesize()` を実行し、
  GUI スレッドを一切ブロックしない。
- 長文は句点・感嘆符・疑問符等の文境界で分割し、第 1 文の合成完了直後に再生を開始しつつ
  第 2 文以降をバックグラウンドで先行合成して順次再生する。
- 連続リクエスト時は世代番号（generation token）で古い未再生チャンクを破棄し、
  最新メッセージのみを優先再生する。
- `cancel()` / `shutdown()` で進行中リクエストの再生を抑止し、`AudioManager.stop_voice()` を呼ぶ。
- 合成エラーやモデル欠損時も例外を送出せず安全にスキップする (`CN-AUD-006`)。
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections import deque
from collections.abc import Callable, Sequence

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal

from shogi_mcp.application.persona import (
    DEFAULT_VOICE_ID,
    DEFAULT_VOICE_SPEED,
    clamp_voice_speed,
    normalize_voice_id,
)
from shogi_mcp.audio.shogi_reading import normalize_for_tts
from shogi_mcp.audio.tts_backend import (
    KokoroOnnxTtsBackend,
    TtsBackend,
    split_tts_sentences,
)
from shogi_mcp.gui.audio_manager import AudioManager

logger = logging.getLogger(__name__)


class _WarmupRunnable(QRunnable):
    """バックグラウンドスレッドで TTS バックエンドのウォームアップを実行するタスク."""

    def __init__(
        self,
        *,
        backend: TtsBackend,
        is_shutdown: Callable[[], bool],
        on_completed: Callable[[bool], None],
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self._backend = backend
        self._is_shutdown = is_shutdown
        self._on_completed = on_completed

    def run(self) -> None:
        if self._is_shutdown():
            return
        warmup_fn = getattr(self._backend, "warmup", None)
        if not callable(warmup_fn):
            self._on_completed(False)
            return
        ok = False
        try:
            ok = bool(warmup_fn())
        except Exception as exc:
            logger.warning("TTS ウォームアップワーカーで例外が発生したためスキップします: %s", exc)
        if self._is_shutdown():
            return
        self._on_completed(ok)


class _SynthesisBatchRunnable(QRunnable):
    """バックグラウンドスレッドで文分割されたチャンクを順次合成するタスク."""

    def __init__(
        self,
        *,
        generation: int,
        chunks: Sequence[str],
        voice_id: str,
        speed: float,
        backend: TtsBackend,
        is_stale: Callable[[int], bool],
        on_chunk_completed: Callable[[int, int, int, bytes, str], None],
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self._generation = generation
        self._chunks = tuple(chunks)
        self._voice_id = voice_id
        self._speed = speed
        self._backend = backend
        self._is_stale = is_stale
        self._on_chunk_completed = on_chunk_completed

    def run(self) -> None:
        total = len(self._chunks)
        for idx, chunk_text in enumerate(self._chunks):
            if self._is_stale(self._generation):
                return
            wav_bytes = b""
            error_msg = ""
            try:
                wav_bytes = self._backend.synthesize(chunk_text, self._voice_id, self._speed)
            except Exception as exc:
                error_msg = str(exc)
                logger.warning(
                    "TTS 合成ワーカーで例外が発生したためスキップします (%d/%d): %s",
                    idx + 1,
                    total,
                    exc,
                )
            if self._is_stale(self._generation):
                return
            self._on_chunk_completed(self._generation, idx, total, wav_bytes, error_msg)


class VoiceController(QObject):
    """チャット発話・試し聴きの非同期 TTS 合成と `AudioManager` Voice 再生を調停する."""

    synthesis_started = Signal(int)
    synthesis_finished = Signal(int)
    synthesis_failed = Signal(int, str)
    warmup_finished = Signal(bool)
    _chunk_completed = Signal(int, int, int, bytes, str)
    _warmup_completed = Signal(bool)

    def __init__(
        self,
        audio_manager: AudioManager,
        *,
        tts_backend: TtsBackend | None = None,
        thread_pool: QThreadPool | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._audio_manager = audio_manager
        self._backend: TtsBackend = (
            tts_backend if tts_backend is not None else KokoroOnnxTtsBackend()
        )
        self._owns_pool = thread_pool is None
        if thread_pool is not None:
            self._thread_pool = thread_pool
        else:
            pool = QThreadPool(self)
            pool.setMaxThreadCount(1)
            self._thread_pool = pool

        self._lock = threading.Lock()
        self._generation = 0
        self._shutdown_called = False
        self._warmup_started = False
        self._warmup_done = False

        # メインスレッド専有の先行合成キュー状態
        self._active_gen = -1
        self._pending_chunks: deque[bytes] = deque()
        self._synth_done = 0
        self._synthesized_any = False
        self._last_error = ""
        self._advancing_chunk = False

        self._chunk_completed.connect(
            self._on_chunk_completed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._warmup_completed.connect(
            self._on_warmup_completed,
            Qt.ConnectionType.QueuedConnection,
        )
        self._audio_manager.voice_finished.connect(self._on_audio_voice_finished)

    @property
    def backend(self) -> TtsBackend:
        return self._backend

    @property
    def current_generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def is_warmed_up(self) -> bool:
        with self._lock:
            return self._warmup_done

    @property
    def has_pending_chunks(self) -> bool:
        """再生待ちの先行合成済みチャンクがキューに残っていれば True を返す."""
        return bool(self._pending_chunks)

    def is_available(self) -> bool:
        """TTS バックエンドが利用可能であれば True を返す."""
        try:
            return bool(self._backend.is_available())
        except Exception:
            return False

    def warmup(self) -> bool:
        """TTS バックエンドをワーカースレッド上で非ブロッキング事前ロードする.

        - TTS OFF・モデル欠損・終了後・既に実行開始済みの場合は安全にスキップし False を返す。
        """
        with self._lock:
            if self._shutdown_called or self._warmup_started:
                return False
        settings = self._audio_manager.settings
        if not settings.tts_enabled:
            return False
        if not self.is_available():
            return False
        if not callable(getattr(self._backend, "warmup", None)):
            return False

        with self._lock:
            if self._shutdown_called or self._warmup_started:
                return False
            self._warmup_started = True

        task = _WarmupRunnable(
            backend=self._backend,
            is_shutdown=self._is_shutdown,
            on_completed=self._notify_warmup_completed,
        )
        self._thread_pool.start(task)
        return True

    def speak(
        self,
        text: str,
        *,
        voice_id: str = DEFAULT_VOICE_ID,
        speed: float = DEFAULT_VOICE_SPEED,
    ) -> int:
        """対話メッセージを文分割先行合成・最新優先・非ブロッキングで再生する.

        Returns:
            発行した世代番号（スキップ時は `0`）。
        """
        settings = self._audio_manager.settings
        if not settings.tts_enabled or settings.voice_muted or settings.effective_voice_volume <= 0:
            return 0
        return self._enqueue(text, voice_id=voice_id, speed=speed)

    def preview(
        self,
        text: str,
        *,
        voice_id: str = DEFAULT_VOICE_ID,
        speed: float = DEFAULT_VOICE_SPEED,
    ) -> int:
        """カスタムペルソナの声色・話速を非ブロッキングで試し聴き再生する.

        ミュート・TTS OFF・音量 0 設定中は安全にスキップする (`CN-AUD-INV-004`)。
        """
        return self.speak(text, voice_id=voice_id, speed=speed)

    def _enqueue(self, text: str, *, voice_id: str, speed: float) -> int:
        with self._lock:
            if self._shutdown_called:
                return 0
        normalized = normalize_for_tts(text, preserve_newlines=True)
        if not normalized:
            return 0
        chunks = split_tts_sentences(normalized)
        if not chunks:
            return 0
        if not self.is_available():
            return 0

        safe_voice = normalize_voice_id(voice_id, default=DEFAULT_VOICE_ID)
        safe_speed = clamp_voice_speed(speed, default=DEFAULT_VOICE_SPEED)

        with self._lock:
            if self._shutdown_called:
                return 0
            self._generation += 1
            gen = self._generation

        # キューを先に切り替えてから stop_voice() を呼ぶことで、同期 voice_finished 誤進行を防ぐ
        self._reset_playback_queue(active_gen=gen)
        self._audio_manager.stop_voice()
        self.synthesis_started.emit(gen)

        task = _SynthesisBatchRunnable(
            generation=gen,
            chunks=chunks,
            voice_id=safe_voice,
            speed=safe_speed,
            backend=self._backend,
            is_stale=self._is_stale,
            on_chunk_completed=self._notify_chunk_completed,
        )
        self._thread_pool.start(task)
        return gen

    def _reset_playback_queue(self, *, active_gen: int) -> None:
        self._active_gen = active_gen
        self._pending_chunks.clear()
        self._synth_done = 0
        self._synthesized_any = False
        self._last_error = ""

    def _is_shutdown(self) -> bool:
        with self._lock:
            return self._shutdown_called

    def _is_stale(self, generation: int) -> bool:
        with self._lock:
            return self._shutdown_called or generation != self._generation

    def _notify_warmup_completed(self, ok: bool) -> None:
        if self._is_shutdown():
            return
        with contextlib.suppress(RuntimeError):
            self._warmup_completed.emit(ok)

    def _on_warmup_completed(self, ok: bool) -> None:
        if self._is_shutdown():
            return
        if ok:
            with self._lock:
                self._warmup_done = True
        self.warmup_finished.emit(ok)

    def _notify_chunk_completed(
        self,
        generation: int,
        idx: int,
        total: int,
        wav_bytes: bytes,
        error_msg: str,
    ) -> None:
        if self._is_stale(generation):
            return
        with contextlib.suppress(RuntimeError):
            # 終了直後で QObject が既に破棄されていた場合は安全に無視する
            self._chunk_completed.emit(generation, idx, total, wav_bytes, error_msg)

    def _on_chunk_completed(
        self,
        generation: int,
        _idx: int,
        total: int,
        wav_bytes: bytes,
        error_msg: str,
    ) -> None:
        if self._is_stale(generation) or generation != self._active_gen:
            return

        self._synth_done += 1
        is_last = self._synth_done >= total

        settings = self._audio_manager.settings
        can_play = (
            settings.tts_enabled
            and not settings.voice_muted
            and settings.effective_voice_volume > 0
        )

        if error_msg:
            self._last_error = error_msg
        elif not wav_bytes:
            if not self._last_error:
                self._last_error = "音声データが生成されませんでした。"
        else:
            self._synthesized_any = True
            if can_play:
                self._pending_chunks.append(wav_bytes)
                if not self._audio_manager.is_voice_playing:
                    self._play_next_chunk(generation)
            else:
                self._pending_chunks.clear()
                if is_last:
                    self.synthesis_finished.emit(generation)
                return

        if not is_last:
            return

        if not self._synthesized_any:
            self.synthesis_failed.emit(
                generation,
                self._last_error or "音声データが生成されませんでした。",
            )
            return

        self.synthesis_finished.emit(generation)

    def _play_next_chunk(self, generation: int) -> None:
        if self._advancing_chunk or self._is_stale(generation) or generation != self._active_gen:
            return
        self._advancing_chunk = True
        try:
            while self._pending_chunks:
                if self._is_stale(generation) or generation != self._active_gen:
                    self._pending_chunks.clear()
                    return
                settings = self._audio_manager.settings
                if (
                    not settings.tts_enabled
                    or settings.voice_muted
                    or settings.effective_voice_volume <= 0
                ):
                    self._pending_chunks.clear()
                    return
                next_wav = self._pending_chunks.popleft()
                if self._audio_manager.play_voice_bytes(next_wav):
                    return
        finally:
            self._advancing_chunk = False

    def _on_audio_voice_finished(self) -> None:
        if self._advancing_chunk:
            return
        gen = self._active_gen
        if gen <= 0 or self._is_stale(gen) or not self._pending_chunks:
            return
        self._play_next_chunk(gen)

    def cancel(self) -> None:
        """進行中の合成結果・待機中チャンクを無効化し、再生中ボイスを即時停止する."""
        with self._lock:
            self._generation += 1
        self._reset_playback_queue(active_gen=-1)
        self._audio_manager.stop_voice()

    def wait_for_done(self, timeout_ms: int = 2000) -> bool:
        """スレッドプール内の実行中タスク完了を待機する（主にテスト・終了補助用）."""
        return self._thread_pool.waitForDone(timeout_ms)

    def shutdown(self) -> None:
        """終了時に新規合成を抑止し、実行中・再生中リソースを安全に停止する."""
        with self._lock:
            if self._shutdown_called:
                return
            self._shutdown_called = True
            self._generation += 1
        self._reset_playback_queue(active_gen=-1)
        with contextlib.suppress(RuntimeError, TypeError):
            self._audio_manager.voice_finished.disconnect(self._on_audio_voice_finished)
        self._audio_manager.stop_voice()
        if not self._owns_pool:
            # 外部注入プール利用時は呼び出し元がライフサイクル管理を行うため競合を避ける
            return
        self._thread_pool.clear()
        # 実測初回 warmup() が約 1646ms のため、起動直後の終了でも正常完了→close() できるよう
        # 3000ms を上限としつつ無期限ブロックは回避する
        done = self._thread_pool.waitForDone(3000)
        if not done:
            # 推論ロック保持中の close() による GUI スレッド無期限ブロックを回避する
            logger.warning(
                "TTS 合成ワーカーがタイムアウトしたためバックエンド解放をスキップします。"
            )
            return
        close_fn = getattr(self._backend, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                logger.debug("TTS バックエンド終了時の解放エラーを無視しました。", exc_info=True)
