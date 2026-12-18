"""MCP Python SDK (MCPServer: Streamable HTTP) サーバおよび stdio ブリッジ層."""

from shogi_mcp.mcp_server.runner import (
    DEFAULT_MCP_HOST,
    DEFAULT_MCP_PATH,
    DEFAULT_MCP_PORT,
    LOOPBACK_HOSTS,
    EmbeddedMcpServer,
    validate_bind_host,
)
from shogi_mcp.mcp_server.schemas import (
    serialize_captured,
    serialize_chat_message,
    serialize_game_state,
    serialize_legal_moves,
    serialize_move_rejection,
    serialize_wait_outcome,
)
from shogi_mcp.mcp_server.server import create_shogi_mcp_server
from shogi_mcp.mcp_server.stdio_bridge import (
    DEFAULT_BRIDGE_URL,
    ENV_MCP_URL,
    run_stdio_bridge,
    validate_bridge_url,
)

__all__ = [
    "DEFAULT_BRIDGE_URL",
    "DEFAULT_MCP_HOST",
    "DEFAULT_MCP_PATH",
    "DEFAULT_MCP_PORT",
    "ENV_MCP_URL",
    "EmbeddedMcpServer",
    "LOOPBACK_HOSTS",
    "create_shogi_mcp_server",
    "run_stdio_bridge",
    "serialize_captured",
    "serialize_chat_message",
    "serialize_game_state",
    "serialize_legal_moves",
    "serialize_move_rejection",
    "serialize_wait_outcome",
    "validate_bind_host",
    "validate_bridge_url",
]
