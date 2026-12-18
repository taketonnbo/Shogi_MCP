"""PyInstaller GUI 実行ファイル (`Shogi_MCP.exe`) エントリポイント."""

from __future__ import annotations

import sys

from shogi_mcp.main import main

if __name__ == "__main__":
    sys.exit(main())
