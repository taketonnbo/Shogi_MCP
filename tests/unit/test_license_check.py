"""ライセンス整合性検証スクリプト (scripts/check_licenses.py) の単体テスト."""

from __future__ import annotations

import importlib.metadata
from email.message import Message
from pathlib import Path
from typing import cast

import pytest

from check_licenses import (
    _extract_license_texts,
    check_installed_distributions,
    check_rust_engine_license,
    is_license_allowed,
    main,
)


class _FakeDistribution:
    """`_extract_license_texts` 検証用の最小 Distribution スタブ."""

    def __init__(self, metadata: Message) -> None:
        self.metadata = metadata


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
        ["Artistic-2.0 OR BSL-1.0"],
        ["License :: OSI Approved :: MIT License"],
        ["BSD or GPL"],
        ["(MIT AND Apache-2.0) OR GPL-3.0-only"],
    ],
)
def test_allowed_licenses_pass(texts: list[str]) -> None:
    """許可ライセンスおよび許可選択肢を持つ OR デュアルライセンスが合格すること."""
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
        ["MIT AND GPL-3.0-or-later"],
        ["BSD-3-Clause AND GNU General Public License v3 or later"],
        ["(MIT OR Apache-2.0) AND GPL-3.0-only"],
        ["GPL-3.0-only AND (MIT OR Apache-2.0)"],
    ],
)
def test_forbidden_licenses_fail(texts: list[str]) -> None:
    """GPL-only / AGPL / SSPL および AND 必須の複合 GPL 式が確実に拒否されること."""
    allowed, _ = is_license_allowed(texts)
    assert not allowed, f"禁止されるべきライセンスが許可されました: {texts}"


def test_extract_license_texts_prefers_expression_and_skips_leading_blank_lines() -> None:
    """License-Expression の優先および先頭空行を含む License 本文の抽出を確認する."""
    msg_expr = Message()
    msg_expr["License-Expression"] = "MIT OR Apache-2.0"
    msg_expr["License"] = "GPL-3.0-only"
    assert _extract_license_texts(
        cast(importlib.metadata.Distribution, _FakeDistribution(msg_expr))
    ) == ["MIT OR Apache-2.0"]

    msg_blank = Message()
    msg_blank["License"] = "\n\n\n\n\n\nGNU General Public License v3\n"
    msg_blank["Classifier"] = "License :: OSI Approved :: GNU General Public License v3 (GPLv3)"
    extracted = _extract_license_texts(
        cast(importlib.metadata.Distribution, _FakeDistribution(msg_blank))
    )
    assert any("GNU General Public License v3" in t for t in extracted)
    allowed, _ = is_license_allowed(extracted)
    assert not allowed


def test_current_environment_has_no_license_violations() -> None:
    """仮想環境および同梱 Rust エンジンに禁止ライセンス依存が 0 件であること."""
    assert check_installed_distributions() == []
    assert check_rust_engine_license() == []
    assert main() == 0


def test_tts_dependencies_installed_and_allowed() -> None:
    """内蔵 TTS 関連の追加依存が許可ライセンスであり GPL 系パッケージが未導入であること."""
    installed_names = {
        (dist.metadata.get("Name") or "").strip().lower().replace("_", "-")
        for dist in importlib.metadata.distributions()
    }
    for required in (
        "onnxruntime",
        "numpy",
        "pyopenjtalk-plus",
        "sudachipy",
        "sudachidict-core",
        "protobuf",
        "flatbuffers",
    ):
        assert required in installed_names, f"{required} が仮想環境に存在しません"
        dist = importlib.metadata.distribution(required)
        allowed, reason = is_license_allowed(_extract_license_texts(dist))
        assert allowed, f"{required} が禁止ライセンスと判定されました: {reason}"

    for forbidden_pkg in ("kokoro-onnx", "misaki", "phonemizer", "espeakng-loader"):
        assert forbidden_pkg not in installed_names, (
            f"GPL 推移依存回避対象の {forbidden_pkg} が導入されています"
        )


def test_check_rust_engine_license_rejects_gpl_and_missing(tmp_path: Path) -> None:
    """Rust エンジンの GPL 指定や license 未記載を確実に検知すること."""
    eng_dir = tmp_path / "engine"
    eng_dir.mkdir(parents=True)

    (eng_dir / "Cargo.toml").write_text(
        '[package]\nname = "shogi-mcp-engine"\nversion = "0.1.0"\nlicense = "GPL-3.0-only"\n',
        encoding="utf-8",
    )
    gpl_violations = check_rust_engine_license(tmp_path)
    assert len(gpl_violations) == 1
    assert "GPL" in gpl_violations[0].reason

    (eng_dir / "Cargo.toml").write_text(
        '[package]\nname = "shogi-mcp-engine"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    missing_violations = check_rust_engine_license(tmp_path)
    assert len(missing_violations) == 1
    assert "未記載" in missing_violations[0].reason

    # Cargo.lock が未生成でも Cargo.toml の [dependencies] 追加を検知して検証経路へ回すこと
    (eng_dir / "Cargo.toml").write_text(
        '[package]\nname = "shogi-mcp-engine"\nversion = "0.1.0"\nlicense = "MIT"\n'
        '[dependencies]\nnonexistent_gpl_crate = "99.0.0"\n',
        encoding="utf-8",
    )
    dep_violations = check_rust_engine_license(tmp_path)
    assert any("nonexistent_gpl_crate" in v.package for v in dep_violations)
