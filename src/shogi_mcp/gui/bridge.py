"""バックグラウンドイベントを Qt メインスレッドへ安全に転送するシグナルブリッジ."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal

from shogi_mcp.application import (
    GameApplicationService,
    GameEvent,
    GameEventKind,
    GameSnapshot,
)


class GameSignalBridge(QObject):
    """`GameApplicationService` のイベント購読を Qt シグナル (`QueuedConnection`) へ変換する.

    MCP バックグラウンドスレッドから Qt ウィジェットを直接操作せず、
    必ずメインスレッドのイベントループ経由で最新スナップショットを反映する
    (CN-APP-INV-001, CN-PLAY-INV-002)。
    """

    _raw_event = Signal(object)
    snapshot_updated = Signal(object)
    chat_added = Signal(object)
    game_finished = Signal(object)

    def __init__(
        self,
        service: GameApplicationService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._disposed = False
        self._last_revision = -1
        self._raw_event.connect(self._on_main_thread, Qt.ConnectionType.QueuedConnection)
        self._unsubscribe: Callable[[], None] | None = service.subscribe(self._on_service_event)

    def _on_service_event(self, event: GameEvent) -> None:
        """任意のワーカースレッドから呼ばれる購読コールバック（Qt キューへ安全転送）."""
        if self._disposed:
            return
        self._raw_event.emit(event)

    def _on_main_thread(self, event: object) -> None:
        """GUI メインスレッド上で単調増加 revision を検証しつつ各シグナルを配信する."""
        if self._disposed or not isinstance(event, GameEvent):
            return
        snapshot: GameSnapshot = event.snapshot
        if snapshot.revision < self._last_revision:
            return
        if snapshot.revision > self._last_revision:
            self._last_revision = snapshot.revision
            self.snapshot_updated.emit(snapshot)
        if event.kind is GameEventKind.CHAT_ADDED and event.chat_message is not None:
            self.chat_added.emit(event.chat_message)
        elif event.kind is GameEventKind.GAME_FINISHED:
            self.game_finished.emit(snapshot)

    def dispose(self) -> None:
        """イベント購読を解除して破棄後のシグナル配信を防止する（冪等）."""
        if self._disposed:
            return
        self._disposed = True
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
