"""PySide6.QtMultimedia を用いた BGM・効果音・キャラボイス統合再生マネージャー (CN-AUD-001〜006).

- BGM チャンネル: ループ再生／ワンショット再生・フェード遷移・ボイス再生中ダッキング
- SE チャンネル: `QSoundEffect` によるプリロード低遅延再生（9 種）
- Voice チャンネル: メモリバッファ（`QBuffer` + `setSourceDevice`）による低遅延再生・割り込み停止
- 音声デバイス不在・ヘッドレス環境（CI / `pytest-qt`）やアセット欠損時も例外を投げず
  安全にサイレント継続する（CN-AUD-006 / CN-AUD-INV-001 / CN-AUD-INV-004）。
"""

from __future__ import annotations

import contextlib
import logging
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer, QSoundEffect

from shogi_mcp.application.audio_settings import AudioSettings

logger = logging.getLogger(__name__)

BGM_TRACK_HOME = "home"
BGM_TRACK_MATCH_NORMAL = "match_normal"
BGM_TRACK_MATCH_COACHING = "match_coaching"
BGM_TRACK_MATCH_CLIMAX = "match_climax"
BGM_TRACK_RESULT_WIN = "result_win"
BGM_TRACK_RESULT_LOSE = "result_lose"
BGM_TRACK_REVIEW = "review"

BGM_FILES: dict[str, str] = {
    BGM_TRACK_HOME: "bgm_home.ogg",
    BGM_TRACK_MATCH_NORMAL: "bgm_match_normal.ogg",
    BGM_TRACK_MATCH_COACHING: "bgm_match_coaching.ogg",
    BGM_TRACK_MATCH_CLIMAX: "bgm_match_climax.ogg",
    BGM_TRACK_RESULT_WIN: "bgm_result_win.ogg",
    BGM_TRACK_RESULT_LOSE: "bgm_result_lose.ogg",
    BGM_TRACK_REVIEW: "bgm_review.ogg",
}

SE_MOVE_NORMAL = "move_normal"
SE_MOVE_CAPTURE = "move_capture"
SE_PROMOTE = "promote"
SE_CHECK = "check"
SE_GAME_START = "game_start"
SE_SELECT = "select"
SE_INVALID = "invalid"
SE_CHAT_RECEIVE = "chat_receive"
SE_GAME_OVER = "game_over"

SE_FILES: dict[str, str] = {
    SE_MOVE_NORMAL: "se_move_normal.wav",
    SE_MOVE_CAPTURE: "se_move_capture.wav",
    SE_PROMOTE: "se_promote.wav",
    SE_CHECK: "se_check.wav",
    SE_GAME_START: "se_game_start.wav",
    SE_SELECT: "se_select.wav",
    SE_INVALID: "se_invalid.wav",
    SE_CHAT_RECEIVE: "se_chat_receive.wav",
    SE_GAME_OVER: "se_game_over.wav",
}

DEFAULT_DUCK_RATIO = 0.30
_FADE_INTERVAL_MS = 25


def resolve_audio_assets_dir() -> Path:
    """同梱音声アセットディレクトリを開発実行・PyInstaller 冷凍実行双方で解決する."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen_dir = Path(str(meipass)) / "shogi_mcp" / "assets" / "audio"
        if frozen_dir.is_dir():
            return frozen_dir
    return Path(__file__).resolve().parents[1] / "assets" / "audio"


def has_audio_output_device() -> bool:
    """現在利用可能な音声出力デバイスが存在するかを安全に判定する."""
    try:
        device = QMediaDevices.defaultAudioOutput()
        return not device.isNull()
    except Exception:
        return False


class AudioManager(QObject):
    """BGM・効果音・キャラボイスの 3 チャンネルを統合管理する音声再生マネージャー."""

    voice_started = Signal()
    voice_finished = Signal()

    def __init__(
        self,
        *,
        assets_dir: Path | None = None,
        settings: AudioSettings | None = None,
        duck_ratio: float = DEFAULT_DUCK_RATIO,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._assets_dir = assets_dir if assets_dir is not None else resolve_audio_assets_dir()
        self._settings = (settings or AudioSettings()).normalized()
        self._duck_ratio = max(0.0, min(1.0, float(duck_ratio)))
        self._audio_available = has_audio_output_device()
        self._shutdown_called = False

        self._current_bgm_track: str | None = None
        self._current_bgm_loop: bool = True
        self._pending_bgm: tuple[str, bool, int] | None = None
        self._bgm_fade_multiplier: float = 1.0
        self._fade_start_multiplier: float = 1.0
        self._fade_target_multiplier: float = 1.0
        self._fade_steps_total: int = 0
        self._fade_step_current: int = 0
        self._fade_phase: str = "idle"  # idle | fade_in | fade_out_switch | fade_out_stop

        self._is_ducking: bool = False
        self._is_voice_playing: bool = False
        self._voice_bytes: QByteArray | None = None
        self._voice_buffer: QBuffer | None = None
        self._bgm_output_volume: float = self._compute_bgm_output_volume()

        self._bgm_player: QMediaPlayer | None = None
        self._bgm_output: QAudioOutput | None = None
        self._voice_player: QMediaPlayer | None = None
        self._voice_output: QAudioOutput | None = None
        self._se_effects: dict[str, QSoundEffect] = {}

        self._fade_timer = QTimer(self)
        self._fade_timer.setInterval(_FADE_INTERVAL_MS)
        self._fade_timer.timeout.connect(self._on_fade_tick)

        if self._audio_available:
            self._init_qt_audio()
        else:
            logger.info("音声出力デバイスが利用できないためサイレントモードで動作します。")

    def _init_qt_audio(self) -> None:
        """QtMultimedia の各チャンネルと SE プリロードを安全に初期化する."""
        try:
            self._bgm_output = QAudioOutput(self)
            self._bgm_player = QMediaPlayer(self)
            self._bgm_player.setAudioOutput(self._bgm_output)
            self._bgm_player.errorOccurred.connect(self._on_bgm_error)
            self._bgm_output.setVolume(self._bgm_output_volume)

            self._voice_output = QAudioOutput(self)
            self._voice_player = QMediaPlayer(self)
            self._voice_player.setAudioOutput(self._voice_output)
            self._voice_player.playbackStateChanged.connect(self._on_voice_state_changed)
            self._voice_player.errorOccurred.connect(self._on_voice_error)
            self._voice_output.setVolume(self._settings.effective_voice_volume)

            self._preload_se_effects()
        except Exception as exc:
            logger.warning("QtMultimedia の初期化に失敗したためサイレント継続します: %s", exc)
            self._audio_available = False
            self._bgm_player = None
            self._bgm_output = None
            self._voice_player = None
            self._voice_output = None
            self._se_effects.clear()

    def _preload_se_effects(self) -> None:
        se_dir = self._assets_dir / "se"
        for se_id, filename in SE_FILES.items():
            path = se_dir / filename
            if not path.is_file():
                logger.warning("効果音ファイルが見つかりません: %s", path)
                continue
            try:
                effect = QSoundEffect(self)
                effect.setSource(QUrl.fromLocalFile(str(path)))
                effect.setLoopCount(1)
                effect.setVolume(self._settings.effective_se_volume)
                self._se_effects[se_id] = effect
            except Exception as exc:
                logger.warning("効果音のプリロードに失敗しました (%s): %s", se_id, exc)

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def assets_dir(self) -> Path:
        return self._assets_dir

    @property
    def audio_available(self) -> bool:
        return self._audio_available

    @property
    def settings(self) -> AudioSettings:
        return self._settings

    @property
    def current_bgm_track(self) -> str | None:
        return self._current_bgm_track

    @property
    def is_ducking(self) -> bool:
        return self._is_ducking

    @property
    def is_voice_playing(self) -> bool:
        return self._is_voice_playing

    @property
    def current_bgm_output_volume(self) -> float:
        return self._bgm_output_volume

    @property
    def se_loaded_count(self) -> int:
        return len(self._se_effects)

    # ------------------------------------------------------------------
    # Settings & Volume calculation
    # ------------------------------------------------------------------

    def _compute_bgm_output_volume(self) -> float:
        base = self._settings.effective_bgm_volume
        duck = self._duck_ratio if self._is_ducking else 1.0
        return max(0.0, min(1.0, base * duck * self._bgm_fade_multiplier))

    def _refresh_bgm_volume(self) -> None:
        vol = self._compute_bgm_output_volume()
        self._bgm_output_volume = vol
        if self._bgm_output is not None:
            self._bgm_output.setVolume(vol)

    def apply_settings(self, settings: AudioSettings) -> None:
        """音声・演出設定を各チャンネルへ即時反映する (CN-AUD-004 / CN-AUD-INV-004)."""
        self._settings = settings.normalized()
        self._refresh_bgm_volume()

        se_vol = self._settings.effective_se_volume
        for effect in self._se_effects.values():
            effect.setVolume(se_vol)

        voice_vol = self._settings.effective_voice_volume
        if self._voice_output is not None:
            self._voice_output.setVolume(voice_vol)

        if (self._settings.voice_muted or not self._settings.tts_enabled) and (
            self._is_voice_playing
        ):
            self.stop_voice()

    # ------------------------------------------------------------------
    # BGM channel
    # ------------------------------------------------------------------

    def resolve_bgm_path(self, track_id: str) -> Path | None:
        filename = BGM_FILES.get(track_id)
        if filename is None:
            return None
        path = self._assets_dir / "bgm" / filename
        return path if path.is_file() else None

    def resolve_se_path(self, se_id: str) -> Path | None:
        filename = SE_FILES.get(se_id)
        if filename is None:
            return None
        path = self._assets_dir / "se" / filename
        return path if path.is_file() else None

    def play_bgm(self, track_id: str, *, loop: bool = True, fade_ms: int = 450) -> bool:
        """指定トラックの BGM をフェード遷移付きで再生する (CN-AUD-001)."""
        if self._shutdown_called:
            return False
        if track_id not in BGM_FILES:
            logger.warning("未知の BGM トラック ID が指定されました: %s", track_id)
            return False

        bgm_path = self.resolve_bgm_path(track_id)
        if bgm_path is None:
            logger.warning("BGM アセットファイルが見つからないためスキップします: %s", track_id)
            return False

        if self._current_bgm_track == track_id and self._fade_phase in {"idle", "fade_in"}:
            return True

        clamped_fade = max(0, int(fade_ms))
        if (
            self._current_bgm_track is not None
            and clamped_fade > 0
            and self._bgm_fade_multiplier > 0.01
        ):
            self._pending_bgm = (track_id, loop, clamped_fade)
            self._start_fade(
                target=0.0,
                duration_ms=max(25, clamped_fade // 2),
                phase="fade_out_switch",
            )
            return True

        self._activate_bgm_track(track_id, bgm_path, loop=loop, fade_in_ms=clamped_fade)
        return True

    def stop_bgm(self, *, fade_ms: int = 300) -> None:
        """現在再生中の BGM をフェードアウト停止する."""
        self._pending_bgm = None
        if self._current_bgm_track is None:
            self._fade_timer.stop()
            self._fade_phase = "idle"
            self._bgm_fade_multiplier = 0.0
            self._refresh_bgm_volume()
            return

        clamped_fade = max(0, int(fade_ms))
        if clamped_fade > 0 and self._bgm_fade_multiplier > 0.01:
            self._start_fade(target=0.0, duration_ms=clamped_fade, phase="fade_out_stop")
            return

        self._finish_bgm_stop()

    def _activate_bgm_track(
        self,
        track_id: str,
        path: Path,
        *,
        loop: bool,
        fade_in_ms: int,
    ) -> None:
        self._current_bgm_track = track_id
        self._current_bgm_loop = loop
        self._pending_bgm = None

        if self._bgm_player is not None:
            try:
                self._bgm_player.stop()
                self._bgm_player.setSource(QUrl.fromLocalFile(str(path)))
                self._bgm_player.setLoops(
                    QMediaPlayer.Loops.Infinite if loop else QMediaPlayer.Loops.Once
                )
            except Exception as exc:
                logger.warning("BGM ソース設定に失敗しました (%s): %s", track_id, exc)
                self._current_bgm_track = None
                return

        if fade_in_ms > 0:
            self._bgm_fade_multiplier = 0.0
            self._refresh_bgm_volume()
            if self._bgm_player is not None:
                with contextlib.suppress(Exception):
                    self._bgm_player.play()
            self._start_fade(target=1.0, duration_ms=fade_in_ms, phase="fade_in")
        else:
            self._bgm_fade_multiplier = 1.0
            self._refresh_bgm_volume()
            if self._bgm_player is not None:
                with contextlib.suppress(Exception):
                    self._bgm_player.play()
            self._fade_timer.stop()
            self._fade_phase = "idle"

    def _finish_bgm_stop(self) -> None:
        self._fade_timer.stop()
        self._fade_phase = "idle"
        self._pending_bgm = None
        self._current_bgm_track = None
        self._bgm_fade_multiplier = 0.0
        if self._bgm_player is not None:
            with contextlib.suppress(Exception):
                self._bgm_player.stop()
        self._refresh_bgm_volume()

    def _start_fade(self, *, target: float, duration_ms: int, phase: str) -> None:
        self._fade_start_multiplier = self._bgm_fade_multiplier
        self._fade_target_multiplier = max(0.0, min(1.0, target))
        self._fade_steps_total = max(1, duration_ms // _FADE_INTERVAL_MS)
        self._fade_step_current = 0
        self._fade_phase = phase
        if not self._fade_timer.isActive():
            self._fade_timer.start()

    def _on_fade_tick(self) -> None:
        self._fade_step_current += 1
        ratio = min(1.0, self._fade_step_current / max(1, self._fade_steps_total))
        self._bgm_fade_multiplier = self._fade_start_multiplier + (
            (self._fade_target_multiplier - self._fade_start_multiplier) * ratio
        )
        self._refresh_bgm_volume()

        if ratio < 1.0:
            return

        self._fade_timer.stop()
        completed_phase = self._fade_phase
        self._fade_phase = "idle"

        if completed_phase == "fade_out_switch" and self._pending_bgm is not None:
            track_id, loop, full_fade = self._pending_bgm
            path = self.resolve_bgm_path(track_id)
            if path is not None:
                self._activate_bgm_track(
                    track_id, path, loop=loop, fade_in_ms=max(25, full_fade // 2)
                )
            else:
                self._finish_bgm_stop()
        elif completed_phase == "fade_out_stop":
            self._finish_bgm_stop()

    def _on_bgm_error(self, _error: QMediaPlayer.Error, error_string: str) -> None:
        logger.warning("BGM 再生エラーが発生したためスキップします: %s", error_string)
        self._finish_bgm_stop()

    # ------------------------------------------------------------------
    # SE channel
    # ------------------------------------------------------------------

    def play_se(self, se_id: str) -> bool:
        """プリロード済み効果音を低遅延で再生する (CN-AUD-002)."""
        if self._shutdown_called:
            return False
        if se_id not in SE_FILES:
            logger.warning("未知の効果音 ID が指定されました: %s", se_id)
            return False
        if self._settings.se_muted or self._settings.effective_se_volume <= 0.0:
            return False

        effect = self._se_effects.get(se_id)
        if effect is None:
            return False

        try:
            effect.setVolume(self._settings.effective_se_volume)
            if effect.isPlaying():
                effect.stop()
            effect.play()
            return True
        except Exception as exc:
            logger.warning("効果音再生に失敗しました (%s): %s", se_id, exc)
            return False

    # ------------------------------------------------------------------
    # Voice channel & BGM ducking
    # ------------------------------------------------------------------

    def set_ducking(self, active: bool) -> None:
        """BGM ダッキング状態を明示制御する (CN-AUD-003)."""
        target = bool(active)
        if self._is_ducking == target:
            return
        self._is_ducking = target
        self._refresh_bgm_volume()

    def play_voice_bytes(self, wav_bytes: bytes) -> bool:
        """WAV バイト列を Voice チャンネルで再生し、再生中は BGM をダッキングする."""
        if self._shutdown_called or not wav_bytes:
            return False
        if self._settings.voice_muted or not self._settings.tts_enabled:
            return False
        if self._settings.effective_voice_volume <= 0.0:
            return False

        self.stop_voice()

        if self._voice_player is None or self._voice_output is None:
            return False

        buf: QBuffer | None = None
        try:
            data = QByteArray(wav_bytes)
            buf = QBuffer(self)
            buf.setData(data)
            if not buf.open(QIODevice.OpenModeFlag.ReadOnly):
                raise RuntimeError("音声メモリバッファを開けませんでした。")
            self._voice_bytes = data
            self._voice_buffer = buf
            self._voice_output.setVolume(self._settings.effective_voice_volume)
            # URL 末尾 .wav により Qt FFmpeg バックエンドへコンテナ形式を即時認識させる
            self._voice_player.setSourceDevice(buf, QUrl("voice.wav"))
            self._is_voice_playing = True
            self.set_ducking(True)
            self._voice_player.play()
            if not self._is_voice_playing:
                return False
            self.voice_started.emit()
            return True
        except Exception as exc:
            logger.warning("キャラボイス再生に失敗したためスキップします: %s", exc)
            current_buf = self._voice_buffer
            self._release_voice_resources(stop_player=True)
            # buf.open() 失敗等で _voice_buffer 代入前に例外が出た場合のみ追加解放する
            if buf is not None and buf is not current_buf:
                self._release_voice_buffer(buf)
            return False

    def _release_voice_buffer(self, buf: QBuffer | None) -> None:
        if buf is None:
            return
        with contextlib.suppress(Exception):
            if buf.isOpen():
                buf.close()
        with contextlib.suppress(RuntimeError):
            buf.deleteLater()

    def _release_voice_resources(self, *, stop_player: bool) -> bool:
        """Voice 再生状態・ソース・メモリバッファ・ダッキングを一括解放する."""
        was_playing = self._is_voice_playing
        self._is_voice_playing = False
        if self._voice_player is not None:
            with contextlib.suppress(Exception):
                if stop_player:
                    self._voice_player.stop()
                # Windows Qt 6 FFmpeg バックエンドで setSourceDevice(None) がハングするため
                # setSource(QUrl()) で安全にソースデバイスをデタッチする
                self._voice_player.setSource(QUrl())
        old_buf = self._voice_buffer
        self._voice_buffer = None
        self._voice_bytes = None
        self._release_voice_buffer(old_buf)
        self.set_ducking(False)
        return was_playing

    def stop_voice(self) -> None:
        """再生中ボイスを即時停止し、メモリバッファ解放とダッキング解除を行う."""
        if self._release_voice_resources(stop_player=True):
            self.voice_finished.emit()

    def _on_voice_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        if state == QMediaPlayer.PlaybackState.StoppedState and self._is_voice_playing:
            self._release_voice_resources(stop_player=False)
            self.voice_finished.emit()

    def _on_voice_error(self, _error: QMediaPlayer.Error, error_string: str) -> None:
        logger.warning("キャラボイス再生エラーが発生したためスキップします: %s", error_string)
        self.stop_voice()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        """終了時に全チャンネルの再生停止・メモリバッファ解放を行う (CN-AUD-INV-004)."""
        if self._shutdown_called:
            return
        self._shutdown_called = True
        self._fade_timer.stop()
        self.stop_voice()
        self._finish_bgm_stop()
        for effect in self._se_effects.values():
            with contextlib.suppress(Exception):
                effect.stop()
        self._se_effects.clear()
