"""PyInstaller stdio ブリッジ実行ファイル (`shogi-mcp-bridge.exe`) エントリポイント."""

from __future__ import annotations

import sys

from shogi_mcp.mcp_server.stdio_bridge import main

if __name__ == "__main__":
    sys.exit(main())
