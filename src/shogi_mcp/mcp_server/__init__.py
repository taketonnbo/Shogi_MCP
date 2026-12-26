"""MCP Python SDK (MCPServer: Streamable HTTP) サーバおよび stdio ブリッジ層."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from shogi_mcp.mcp_server.runner import (
    DEFAULT_CLIENT_NAME,
    DEFAULT_MCP_HOST,
    DEFAULT_MCP_PATH,
    DEFAULT_MCP_PORT,
    DEFAULT_SESSION_IDLE_TIMEOUT_SEC,
    LOOPBACK_HOSTS,
    ConnectionStateListener,
    EmbeddedMcpServer,
    McpClientActivity,
    validate_bind_host,
)
from shogi_mcp.mcp_server.schemas import (
    serialize_captured,
    serialize_chat_message,
    serialize_coaching_context,
    serialize_game_state,
    serialize_legal_moves,
    serialize_move_rejection,
    serialize_resign_rejection,
    serialize_review_question,
    serialize_review_response,
    serialize_wait_outcome,
)
from shogi_mcp.mcp_server.server import create_shogi_mcp_server

if TYPE_CHECKING:
    from shogi_mcp.mcp_server import stdio_bridge as stdio_bridge
    from shogi_mcp.mcp_server.stdio_bridge import (
        DEFAULT_BRIDGE_URL,
        ENV_MCP_URL,
        BridgeConnectionError,
        run_stdio_bridge,
        validate_bridge_url,
    )

_LAZY_BRIDGE_ATTRS: frozenset[str] = frozenset(
    {
        "DEFAULT_BRIDGE_URL",
        "ENV_MCP_URL",
        "BridgeConnectionError",
        "run_stdio_bridge",
        "validate_bridge_url",
    }
)


def __getattr__(name: str) -> Any:
    """`python -m shogi_mcp.mcp_server.stdio_bridge` 時の RuntimeWarning を防ぐ遅延インポート."""
    if name in _LAZY_BRIDGE_ATTRS:
        from shogi_mcp.mcp_server import stdio_bridge as _bridge

        return getattr(_bridge, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BridgeConnectionError",
    "ConnectionStateListener",
    "DEFAULT_BRIDGE_URL",
    "DEFAULT_CLIENT_NAME",
    "DEFAULT_MCP_HOST",
    "DEFAULT_MCP_PATH",
    "DEFAULT_MCP_PORT",
    "DEFAULT_SESSION_IDLE_TIMEOUT_SEC",
    "ENV_MCP_URL",
    "EmbeddedMcpServer",
    "LOOPBACK_HOSTS",
    "McpClientActivity",
    "create_shogi_mcp_server",
    "run_stdio_bridge",
    "serialize_captured",
    "serialize_chat_message",
    "serialize_coaching_context",
    "serialize_game_state",
    "serialize_legal_moves",
    "serialize_move_rejection",
    "serialize_resign_rejection",
    "serialize_review_question",
    "serialize_review_response",
    "serialize_wait_outcome",
    "validate_bind_host",
    "validate_bridge_url",
]
