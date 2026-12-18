"""依存パッケージのライセンス整合性検証スクリプト (CN-APP-004 準拠).

MIT / Apache-2.0 / BSD / PSF / ISC / LGPL-3.0 (PySide6) 等を許可し、
GPL-only / AGPL / SSPL 等のコピーレフト制約のある依存パッケージ混入を検知する。
"""

from __future__ import annotations

import importlib.metadata
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass

# 禁止ライセンス判定パターン（LGPL を誤検知しないよう負の後読みを使用）
_FORBIDDEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?<![A-Za-z])A?GPL(?:[-_\s]?(?:v?[123](?:\.0)?(?:-only|-or-later|\+)?))?(?![A-Za-z])",
        re.IGNORECASE,
    ),
    re.compile(r"GNU\s+(?:Affero\s+)?General\s+Public\s+License", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z])SSPL(?![A-Za-z])", re.IGNORECASE),
)

# デュアル/選択ライセンス（OR 区切り）で許可可能な選択肢パターン
_PERMISSIVE_OR_LGPL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![A-Za-z])LGPL(?![A-Za-z])", re.IGNORECASE),
    re.compile(r"GNU\s+Lesser\s+General\s+Public\s+License", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z])MIT(?![A-Za-z])", re.IGNORECASE),
    re.compile(r"Apache", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z])BSD(?![A-Za-z])", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z])PSF(?![A-Za-z])|Python\s+Software\s+Foundation", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z])ISC(?![A-Za-z])", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z])MPL(?![A-Za-z])", re.IGNORECASE),
    re.compile(r"Zero-Clause|0BSD|Unlicense|CC0|Public\s+Domain|Zlib|HPND", re.IGNORECASE),
)


@dataclass(frozen=True)
class LicenseViolation:
    """禁止ライセンス違反の検出結果."""

    package: str
    version: str
    license_text: str
    reason: str


def _matches_any(text: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    return any(p.search(text) for p in patterns)


def _contains_forbidden_clause(clause: str) -> bool:
    """単一ライセンス節に GPL/AGPL/SSPL 等の禁止ライセンスが含まれるかを判定する."""
    # LGPL 表記は禁止対象外
    cleaned = re.sub(r"GNU\s+Lesser\s+General\s+Public\s+License", "", clause, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"(?<![A-Za-z])LGPL(?:[-_\s]?v?[23](?:\.0)?(?:-only|-or-later|\+)?)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return _matches_any(cleaned, _FORBIDDEN_PATTERNS)


def is_license_allowed(license_texts: Iterable[str]) -> tuple[bool, str]:
    """パッケージのライセンス記述群がプロジェクト方針（CN-APP-004）に適合するか判定する.

    Args:
        license_texts: `License-Expression`, `License`, および `Classifier` の License 文字列群。

    Returns:
        `(allowed, reason)` のタプル。
    """
    normalized = [t.strip() for t in license_texts if t and t.strip()]
    if not normalized:
        return True, "ライセンス表記なし（メタデータ未記載のためスキップ）"

    for text in normalized:
        # SPDX の OR 選択（デュアルライセンス）を判定:
        # 少なくとも 1 つの選択肢が許可ライセンスであり禁止ライセンスを含まなければ許可する
        or_parts = re.split(r"\s+OR\s+", text)
        if len(or_parts) > 1:
            if any(
                _matches_any(part, _PERMISSIVE_OR_LGPL_PATTERNS)
                and not _contains_forbidden_clause(part)
                for part in or_parts
            ):
                continue
            return False, f"選択可能な許可ライセンスがない複合表記: {text}"

        if _contains_forbidden_clause(text):
            # 同一フィールド内に明確な許可ライセンス併記（例: "BSD or GPL"）がある場合を救済
            if re.search(r"\bor\b", text, flags=re.IGNORECASE) and _matches_any(
                text, _PERMISSIVE_OR_LGPL_PATTERNS
            ):
                continue
            return False, f"禁止ライセンス (GPL/AGPL/SSPL) を検出: {text}"

    return True, "OK"


def _extract_license_texts(dist: importlib.metadata.Distribution) -> list[str]:
    """Distribution メタデータからライセンス関連文字列を抽出する."""
    meta = dist.metadata
    texts: list[str] = []

    expr = meta.get("License-Expression")
    if expr and expr.strip():
        texts.append(expr.strip())

    # License-Expression がある場合はそれを優先し、ない場合のみ License / Classifier を検査
    if not texts:
        lic = meta.get("License")
        if lic and lic.strip():
            # 長文全文が格納されている場合は先頭数行のヘッダのみを参照して誤検知を防ぐ
            first_lines = " ".join(line.strip() for line in lic.splitlines()[:5] if line.strip())
            if first_lines:
                texts.append(first_lines)

        classifiers = meta.get_all("Classifier") or []
        for cls in classifiers:
            if cls.startswith("License ::"):
                texts.append(cls)

    return texts


def check_installed_distributions() -> list[LicenseViolation]:
    """現在環境にインストールされている全パッケージのライセンスを検査する."""
    violations: list[LicenseViolation] = []
    seen: set[str] = set()

    for dist in importlib.metadata.distributions():
        name = (dist.metadata.get("Name") or "unknown").strip()
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)

        version = (dist.version or "unknown").strip()
        texts = _extract_license_texts(dist)
        allowed, reason = is_license_allowed(texts)
        if not allowed:
            violations.append(
                LicenseViolation(
                    package=name,
                    version=version,
                    license_text=" | ".join(texts),
                    reason=reason,
                )
            )

    return sorted(violations, key=lambda v: v.package.lower())


def main() -> int:
    """CLI エントリポイント."""
    violations = check_installed_distributions()
    if violations:
        print("[FAIL] 禁止ライセンス (GPL/AGPL/SSPL 等) の依存パッケージを検出しました:")
        for v in violations:
            print(f"  - {v.package}=={v.version}: {v.reason} ({v.license_text})")
        return 1

    print("[PASS] ライセンス整合性検証合格 (CN-APP-004: 禁止ライセンス依存 0 件)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
