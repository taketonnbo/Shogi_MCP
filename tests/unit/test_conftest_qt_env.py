"""tests/conftest.py の Qt 既定環境変数設定に関する単体テスト."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

CONFTEST_PATH = Path(__file__).resolve().parents[1] / "conftest.py"


def _load_conftest_module() -> ModuleType:
    """tests/conftest.py を独立モジュールとして読み込む."""
    spec = importlib.util.spec_from_file_location("_test_conftest_qt_env", CONFTEST_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_configure_qt_env_defaults_sets_windows_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows 環境で未指定時は QT_MEDIA_BACKEND=windows を既定設定する."""
    module = _load_conftest_module()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("QT_MEDIA_BACKEND", raising=False)

    module._configure_qt_env_defaults()

    assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
    assert os.environ["QT_MEDIA_BACKEND"] == "windows"


def test_configure_qt_env_defaults_preserves_explicit_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """明示指定された環境変数は上書きせず尊重する."""
    module = _load_conftest_module()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("QT_QPA_PLATFORM", "minimal")
    monkeypatch.setenv("QT_MEDIA_BACKEND", "ffmpeg")

    module._configure_qt_env_defaults()

    assert os.environ["QT_QPA_PLATFORM"] == "minimal"
    assert os.environ["QT_MEDIA_BACKEND"] == "ffmpeg"


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_configure_qt_env_defaults_skips_media_backend_on_non_windows(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    """非 Windows 環境では QT_MEDIA_BACKEND を設定しない."""
    module = _load_conftest_module()
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("QT_MEDIA_BACKEND", raising=False)

    module._configure_qt_env_defaults()

    assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
    assert "QT_MEDIA_BACKEND" not in os.environ


def test_configure_qt_env_defaults_preserves_explicit_media_backend_on_non_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非 Windows 環境でも明示指定された QT_MEDIA_BACKEND は維持する."""
    module = _load_conftest_module()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("QT_MEDIA_BACKEND", "gstreamer")

    module._configure_qt_env_defaults()

    assert os.environ["QT_MEDIA_BACKEND"] == "gstreamer"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 既定値のロード時検証")
def test_conftest_import_sets_windows_backend_before_qt() -> None:
    """conftest.py 読み込み時に Qt 未ロード状態で QT_MEDIA_BACKEND=windows が設定される."""
    env = os.environ.copy()
    env.pop("QT_MEDIA_BACKEND", None)
    env.pop("QT_QPA_PLATFORM", None)
    code = (
        "import importlib.util, os, sys\n"
        f"spec = importlib.util.spec_from_file_location('c', r'{CONFTEST_PATH}')\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "assert not any(m.startswith('PySide6') for m in sys.modules)\n"
        "assert os.environ.get('QT_QPA_PLATFORM') == 'offscreen'\n"
        "assert os.environ.get('QT_MEDIA_BACKEND') == 'windows'\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
