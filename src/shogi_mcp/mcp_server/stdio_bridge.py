"""MCP stdio ブリッジ CLI エントリポイント."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    """stdio ブリッジを起動するエントリポイント."""
    _ = argv
    return 0


if __name__ == "__main__":
    sys.exit(main())
