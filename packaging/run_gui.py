"""PyInstaller GUI 実行ファイル (`Shogi_MCP.exe`) エントリポイント."""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator

from shogi_mcp.main import main


@contextlib.contextmanager
def ensure_standard_streams() -> Iterator[None]:
    """console=False で標準ストリームが None の場合に os.devnull へ退避する."""
    orig_stdout = sys.stdout
    orig_stderr = sys.stderr
    with contextlib.ExitStack() as stack:
        try:
            if sys.stdout is None:
                sys.stdout = stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
            if sys.stderr is None:
                sys.stderr = stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
            yield
        finally:
            sys.stdout = orig_stdout
            sys.stderr = orig_stderr


def run() -> int:
    """標準ストリームを保護したうえで GUI アプリ本体を起動する."""
    with ensure_standard_streams():
        return main()


if __name__ == "__main__":
    sys.exit(run())
