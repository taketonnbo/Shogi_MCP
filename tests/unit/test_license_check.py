"""ライセンス整合性検証スクリプト (scripts/check_licenses.py) の単体テスト."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# scripts/ をインポートパスに追加
_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from check_licenses import check_installed_distributions, is_license_allowed, main  # noqa: E402


@pytest.mark.parametrize(
    "texts",
    [
        ["MIT"],
        ["Apache-2.0"],
        ["BSD-3-Clause"],
        ["LGPL-3.0-only"],
        ["License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)"],
        ["LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only"],
        ["MIT OR Apache-2.0"],
        ["License :: OSI Approved :: MIT License"],
        ["BSD or GPL"],
    ],
)
def test_allowed_licenses_pass(texts: list[str]) -> None:
    """許可ライセンスおよび LGPL/MIT 選択可能なデュアルライセンスが合格すること."""
    allowed, reason = is_license_allowed(texts)
    assert allowed, f"許可されるべきライセンスが拒否されました: {texts} ({reason})"


@pytest.mark.parametrize(
    "texts",
    [
        ["GPL-3.0-only"],
        ["GPL-2.0-or-later"],
        ["AGPL-3.0-only"],
        ["License :: OSI Approved :: GNU General Public License v3 (GPLv3)"],
        ["License :: OSI Approved :: GNU Affero General Public License v3"],
        ["GPL-2.0-only OR GPL-3.0-only"],
        ["SSPL-1.0"],
    ],
)
def test_forbidden_licenses_fail(texts: list[str]) -> None:
    """GPL-only / AGPL / SSPL 等の禁止ライセンスが確実に検出・拒否されること."""
    allowed, _ = is_license_allowed(texts)
    assert not allowed, f"禁止されるべきライセンスが許可されました: {texts}"


def test_current_environment_has_no_license_violations() -> None:
    """現在の仮想環境に禁止ライセンス依存が 0 件であること (CN-APP-004)."""
    assert check_installed_distributions() == []
    assert main() == 0
