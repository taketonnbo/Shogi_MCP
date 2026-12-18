"""pytest 共通設定（ヘッドレス GUI テスト用の既定環境変数を設定）."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
