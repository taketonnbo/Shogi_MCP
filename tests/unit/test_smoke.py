"""パッケージ初期化および依存インポートのスモークテスト."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from PySide6 import QtCore

import shogi_mcp
from shogi_mcp import application, domain, gui, main, mcp_server
from shogi_mcp.mcp_server import stdio_bridge


def test_package_version_and_subpackages_importable() -> None:
    """パッケージおよび各レイヤーがエラーなくインポートできること."""
    assert shogi_mcp.__version__ == "0.1.1"
    assert domain is not None
    assert application is not None
    assert mcp_server is not None
    assert gui is not None
    assert main.main(["--version"]) == 0
    assert main.main(["--host", "0.0.0.0"]) == 2
    assert stdio_bridge.main(["--version"]) == 0


def test_pyside6_and_mcp_runtime_available() -> None:
    """PySide6 (Qt 6) および MCP SDK (MCPServer) ランタイムが利用可能であること."""
    assert QtCore.qVersion().startswith("6.")
    server = MCPServer("shogi-mcp-smoke")
    assert server.name == "shogi-mcp-smoke"
