"""pytest 共通設定（ヘッドレス GUI テスト用の既定環境変数および実 TTS モデル隔離）."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest


def _configure_qt_env_defaults() -> None:
    """ヘッドレス GUI テスト用の Qt 環境変数を既定化する（明示指定は尊重する）."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if sys.platform == "win32":
        # Windows + PySide6 6.12 で FFmpeg バックエンドがハングする事象を回避する
        os.environ.setdefault("QT_MEDIA_BACKEND", "windows")


# Qt / PySide6 インポートより前に既定環境変数を設定する
_configure_qt_env_defaults()


@pytest.fixture(autouse=True)
def _isolate_real_tts_model_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """テスト実行時に開発機の %APPDATA% 実 TTS モデルへアクセスしないよう隔離する."""
    monkeypatch.setattr(
        "shogi_mcp.audio.tts_backend._default_user_tts_dir",
        lambda: tmp_path / "no_tts_model",
    )
