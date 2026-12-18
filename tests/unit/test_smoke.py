"""パッケージ初期化および依存インポートのスモークテスト."""

from __future__ import annotations

from PySide6 import QtCore

import shogi_mcp
from shogi_mcp import application, domain, gui, main, mcp_server
from shogi_mcp.mcp_server import stdio_bridge


def test_package_version_and_subpackages_importable() -> None:
    """パッケージおよび各レイヤーがエラーなくインポートできること."""
    assert shogi_mcp.__version__ == "0.1.0"
    assert domain is not None
    assert application is not None
    assert mcp_server is not None
    assert gui is not None
    assert main.main([]) == 0
    assert stdio_bridge.main([]) == 0


def test_pyside6_runtime_available() -> None:
    """PySide6 (Qt 6) ランタイムがインポート・参照できること."""
    assert QtCore.qVersion().startswith("6.")
