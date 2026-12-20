"""非ブロッキング TTS 音声合成ワーカーおよび再生コントローラ (CN-AUD-003 / CN-APP-003).

- `QThreadPool` 上で `TtsBackend.synthesize()` を実行し、GUI スレッドを一切ブロックしない。
- 連続リクエスト時は世代番号（generation token）で古い未再生リクエストを破棄し、
  最新メッセージのみを優先再生する。
- `cancel()` / `shutdown()` で進行中リクエストの再生を抑止し、`AudioManager.stop_voice()` を呼ぶ。
- 合成エラーやモデル欠損時も例外を送出せず安全にスキップする (`CN-AUD-006`)。
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal

from shogi_mcp.application.persona import (
    DEFAULT_VOICE_ID,
    DEFAULT_VOICE_SPEED,
    clamp_voice_speed,
    normalize_voice_id,
)
from shogi_mcp.audio.shogi_reading import normalize_for_tts
from shogi_mcp.audio.tts_backend import KokoroOnnxTtsBackend, TtsBackend
from shogi_mcp.gui.audio_manager import AudioManager

logger = logging.getLogger(__name__)


class _SynthesisRunnable(QRunnable):
    """バックグラウンドスレッドで単一リクエストの音声合成を実行するタスク."""

    def __init__(
        self,
        *,
        generation: int,
        text: str,
        voice_id: str,
        speed: float,
        backend: TtsBackend,
        is_stale: Callable[[int], bool],
        on_completed: Callable[[int, bytes, str], None],
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self._generation = generation
        self._text = text
        self._voice_id = voice_id
        self._speed = speed
        self._backend = backend
        self._is_stale = is_stale
        self._on_completed = on_completed

    def run(self) -> None:
        if self._is_stale(self._generation):
            return
        wav_bytes = b""
        error_msg = ""
        try:
            wav_bytes = self._backend.synthesize(self._text, self._voice_id, self._speed)
        except Exception as exc:
            error_msg = str(exc)
            logger.warning("TTS 合成ワーカーで例外が発生したためスキップします: %s", exc)
        self._on_completed(self._generation, wav_bytes, error_msg)


class VoiceController(QObject):
    """チャット発話・試し聴きの非同期 TTS 合成と `AudioManager` Voice 再生を調停する."""

    synthesis_started = Signal(int)
    synthesis_finished = Signal(int)
    synthesis_failed = Signal(int, str)
    _worker_completed = Signal(int, bytes, str)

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

        self._worker_completed.connect(
            self._on_worker_completed,
            Qt.ConnectionType.QueuedConnection,
        )

    @property
    def backend(self) -> TtsBackend:
        return self._backend

    @property
    def current_generation(self) -> int:
        with self._lock:
            return self._generation

    def is_available(self) -> bool:
        """TTS バックエンドが利用可能であれば True を返す."""
        try:
            return bool(self._backend.is_available())
        except Exception:
            return False

    def speak(
        self,
        text: str,
        *,
        voice_id: str = DEFAULT_VOICE_ID,
        speed: float = DEFAULT_VOICE_SPEED,
    ) -> int:
        """対話メッセージを最新優先・非ブロッキングで合成し Voice チャンネルで再生する.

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
        normalized = normalize_for_tts(text)
        if not normalized:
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

        # 連続発話時は前の再生を即座に止めて最新メッセージを優先させる
        self._audio_manager.stop_voice()
        self.synthesis_started.emit(gen)

        task = _SynthesisRunnable(
            generation=gen,
            text=normalized,
            voice_id=safe_voice,
            speed=safe_speed,
            backend=self._backend,
            is_stale=self._is_stale,
            on_completed=self._notify_worker_completed,
        )
        self._thread_pool.start(task)
        return gen

    def _is_stale(self, generation: int) -> bool:
        with self._lock:
            return self._shutdown_called or generation != self._generation

    def _notify_worker_completed(self, generation: int, wav_bytes: bytes, error_msg: str) -> None:
        if self._is_stale(generation):
            return
        with contextlib.suppress(RuntimeError):
            # 終了直後で QObject が既に破棄されていた場合は安全に無視する
            self._worker_completed.emit(generation, wav_bytes, error_msg)

    def _on_worker_completed(self, generation: int, wav_bytes: bytes, error_msg: str) -> None:
        if self._is_stale(generation):
            return
        if error_msg:
            self.synthesis_failed.emit(generation, error_msg)
            return
        if not wav_bytes:
            self.synthesis_failed.emit(generation, "音声データが生成されませんでした。")
            return

        settings = self._audio_manager.settings
        if not settings.tts_enabled or settings.voice_muted or settings.effective_voice_volume <= 0:
            self.synthesis_finished.emit(generation)
            return

        self._audio_manager.play_voice_bytes(wav_bytes)
        self.synthesis_finished.emit(generation)

    def cancel(self) -> None:
        """進行中の合成結果を無効化し、再生中ボイスを即時停止する."""
        with self._lock:
            self._generation += 1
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
        self._audio_manager.stop_voice()
        if not self._owns_pool:
            # 外部注入プール利用時は呼び出し元がライフサイクル管理を行うため競合を避ける
            return
        self._thread_pool.clear()
        done = self._thread_pool.waitForDone(1500)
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
