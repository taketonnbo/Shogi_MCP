"""pytest 共通設定（ヘッドレス GUI テスト用の既定環境変数および実 TTS モデル隔離）."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def _isolate_real_tts_model_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """テスト実行時に開発機の %APPDATA% 実 TTS モデルへアクセスしないよう隔離する."""
    monkeypatch.setattr(
        "shogi_mcp.audio.tts_backend._default_user_tts_dir",
        lambda: tmp_path / "no_tts_model",
    )
