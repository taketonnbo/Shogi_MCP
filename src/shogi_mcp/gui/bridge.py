"""バックグラウンドイベントを Qt メインスレッドへ安全に転送するシグナルブリッジ."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, Signal

from shogi_mcp.application import (
    GameApplicationService,
    GameEvent,
    GameEventKind,
    GameSnapshot,
)
from shogi_mcp.gui.mcp_status_widget import McpConnectionInfo

ConnectionInfoListener = Callable[[McpConnectionInfo], None]
ConnectionInfoSubscriber = Callable[[ConnectionInfoListener], Callable[[], None]]


@dataclass
class _BridgeLifetime:
    """`QObject` 本体を強参照せずに購読解除を安全に管理する内部状態."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    disposed: bool = False
    unsubscribe: Callable[[], None] | None = None

    def dispose(self) -> None:
        with self.lock:
            if self.disposed:
                return
            self.disposed = True
            unsub = self.unsubscribe
            self.unsubscribe = None
        if unsub is not None:
            unsub()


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
    persona_changed = Signal(object)
    strength_level_changed = Signal(object)
    coaching_updated = Signal(object)
    blunder_detected = Signal(object)
    hint_updated = Signal(object)
    support_frequency_changed = Signal(object)
    move_undone = Signal(object)
    review_response_received = Signal(object)

    def __init__(
        self,
        service: GameApplicationService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._lifetime = _BridgeLifetime()
        self._last_revision = -1
        self._raw_event.connect(self._on_main_thread, Qt.ConnectionType.QueuedConnection)
        self._lifetime.unsubscribe = service.subscribe(self._on_service_event)

        # 親 QObject 破棄時にも `self` 循環参照を作らず購読解除する
        lifetime = self._lifetime
        self.destroyed.connect(lambda *_args: lifetime.dispose())

    def _on_service_event(self, event: GameEvent) -> None:
        """任意のワーカースレッドから呼ばれる購読コールバック（Qt キューへ安全転送）."""
        with self._lifetime.lock:
            if self._lifetime.disposed:
                return
            try:
                self._raw_event.emit(event)
            except RuntimeError:
                # Qt C++ オブジェクト破棄との稀な競合時は無害に終了する
                self._lifetime.disposed = True

    def _on_main_thread(self, event: object) -> None:
        """GUI メインスレッド上で単調増加 revision を検証しつつ各シグナルを配信する."""
        with self._lifetime.lock:
            if self._lifetime.disposed or not isinstance(event, GameEvent):
                return
        snapshot: GameSnapshot = event.snapshot
        if snapshot.revision < self._last_revision:
            return
        if snapshot.revision > self._last_revision:
            self._last_revision = snapshot.revision
            self.snapshot_updated.emit(snapshot)
            with self._lifetime.lock:
                if self._lifetime.disposed:
                    return
        if event.kind is GameEventKind.CHAT_ADDED and event.chat_message is not None:
            self.chat_added.emit(event.chat_message)
        elif event.kind is GameEventKind.GAME_FINISHED:
            self.game_finished.emit(snapshot)
        elif event.kind is GameEventKind.PERSONA_CHANGED:
            self.persona_changed.emit(snapshot.agent_persona)
        elif event.kind is GameEventKind.STRENGTH_LEVEL_CHANGED:
            self.strength_level_changed.emit(snapshot.strength_level)
        elif event.kind is GameEventKind.COACHING_UPDATED:
            self.coaching_updated.emit(snapshot)
        elif event.kind is GameEventKind.BLUNDER_DETECTED:
            if (
                snapshot.coaching_state is not None
                and snapshot.coaching_state.pending_blunder is not None
            ):
                self.blunder_detected.emit(snapshot.coaching_state.pending_blunder)
        elif event.kind is GameEventKind.HINT_UPDATED:
            self.hint_updated.emit(snapshot)
        elif event.kind is GameEventKind.SUPPORT_FREQUENCY_CHANGED:
            self.support_frequency_changed.emit(snapshot.support_frequency)
        elif event.kind is GameEventKind.MOVE_UNDONE:
            self.move_undone.emit(snapshot)
        elif (
            event.kind is GameEventKind.REVIEW_RESPONSE_RECEIVED
            and event.review_response is not None
        ):
            self.review_response_received.emit(event.review_response)

    def dispose(self) -> None:
        """イベント購読を解除して破棄後のシグナル配信を防止する（冪等）."""
        self._lifetime.dispose()


class McpConnectionSignalBridge(QObject):
    """MCP サーバ接続状態の変化を Qt メインスレッドへ安全に転送するブリッジ.

    `gui` 層が `mcp_server` 層へ直接依存しない境界を維持するため、購読登録コールバック経由で
    `McpConnectionInfo` の更新を受信し、`Qt.ConnectionType.QueuedConnection` でメインスレッドの
    `connection_info_updated` シグナルへ転送する (CN-APP-INV-001, CN-PLAY-007, CN-PLAY-INV-002)。
    """

    _raw_info = Signal(object)
    connection_info_updated = Signal(object)

    def __init__(
        self,
        subscribe: ConnectionInfoSubscriber,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._lifetime = _BridgeLifetime()
        self._raw_info.connect(self._on_main_thread, Qt.ConnectionType.QueuedConnection)
        self._lifetime.unsubscribe = subscribe(self._on_connection_info)

        # 親 QObject 破棄時にも `self` 循環参照を作らず購読解除する
        lifetime = self._lifetime
        self.destroyed.connect(lambda *_args: lifetime.dispose())

    def _on_connection_info(self, info: McpConnectionInfo) -> None:
        """任意のワーカースレッドから呼ばれる購読コールバック（Qt キューへ安全転送）."""
        with self._lifetime.lock:
            if self._lifetime.disposed:
                return
            try:
                self._raw_info.emit(info)
            except RuntimeError:
                # Qt C++ オブジェクト破棄との稀な競合時は無害に終了する
                self._lifetime.disposed = True

    def _on_main_thread(self, info: object) -> None:
        """GUI メインスレッド上で最新の `McpConnectionInfo` を配信する."""
        with self._lifetime.lock:
            if self._lifetime.disposed or not isinstance(info, McpConnectionInfo):
                return
        self.connection_info_updated.emit(info)

    def dispose(self) -> None:
        """接続状態購読を解除して破棄後のシグナル配信を防止する（冪等）."""
        self._lifetime.dispose()
