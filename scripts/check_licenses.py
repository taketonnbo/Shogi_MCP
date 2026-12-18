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

# 禁止ライセンス判定パターン（LGPL は前処理で除外したうえで評価する）
_FORBIDDEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?<![A-Za-z])A?GPL(?:[-_\s]?(?:v?[123](?:\.0)?(?:-only|-or-later|\+)?))?(?![A-Za-z])",
        re.IGNORECASE,
    ),
    re.compile(r"GNU\s+(?:Affero\s+)?General\s+Public\s+License", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z])SSPL(?![A-Za-z])", re.IGNORECASE),
)

# 複合ライセンス式のトークナイザ: 括弧・大文字/小文字の論理演算子 (AND / OR) を分離
# NOTE: "-or-later" の "or" はハイフン連結であり、"\bor\b" の単純検索では誤判定するため、
# 独立した論理演算子（前後に空白または括弧があり、直後に "later" が続かない）のみを OR として扱う。
_TOKEN_RE = re.compile(
    r"\(|\)|(?<=\s)AND(?=\s)|(?<=\s)OR(?=\s)|(?<=\s)and(?=\s)|(?<=\s)or(?!\s+later\b)(?=\s)"
)


@dataclass(frozen=True)
class LicenseViolation:
    """禁止ライセンス違反の検出結果."""

    package: str
    version: str
    license_text: str
    reason: str


def _contains_forbidden_clause(clause: str) -> bool:
    """単一ライセンス節に GPL/AGPL/SSPL 等の禁止ライセンスが含まれるかを判定する."""
    cleaned = re.sub(r"GNU\s+Lesser\s+General\s+Public\s+License", "", clause, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"(?<![A-Za-z])LGPL(?:[-_\s]?v?[23](?:\.0)?(?:-only|-or-later|\+)?)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return any(p.search(cleaned) for p in _FORBIDDEN_PATTERNS)


def _tokenize_expression(text: str) -> list[str]:
    """ライセンス式を `(`, `)`, `AND`, `OR`, およびライセンス識別子トークン列へ分割する."""
    tokens: list[str] = []
    pos = 0
    for m in _TOKEN_RE.finditer(text):
        chunk = text[pos : m.start()].strip()
        if chunk:
            tokens.append(chunk)
        tok = m.group(0)
        if tok in ("(", ")"):
            tokens.append(tok)
        else:
            tokens.append(tok.upper())
        pos = m.end()
    tail = text[pos:].strip()
    if tail:
        tokens.append(tail)
    return tokens


class _ExpressionEvaluator:
    """SPDX ライセンス式（OR < AND < 括弧）の再帰下降評価器.

    - `A OR B` が許可 ⇔ `A` が許可 または `B` が許可
    - `A AND B` が許可 ⇔ `A` が許可 かつ `B` が許可
    - 単一ライセンス `L` が許可 ⇔ 禁止ライセンス（GPL-only / AGPL / SSPL）に該当しない
    """

    def __init__(self, tokens: list[str]) -> None:
        self._tokens = tokens
        self._idx = 0

    def evaluate(self) -> bool:
        if not self._tokens:
            return True
        result = self._parse_or()
        # 括弧不整合等で余剰トークンが残った場合は安全側（AND 結合）で評価する
        while self._idx < len(self._tokens):
            tok = self._tokens[self._idx]
            self._idx += 1
            if tok in (")", "AND", "OR"):
                continue
            result = result and (not _contains_forbidden_clause(tok))
        return result

    def _parse_or(self) -> bool:
        left = self._parse_and()
        while self._idx < len(self._tokens) and self._tokens[self._idx] == "OR":
            self._idx += 1
            right = self._parse_and()
            left = left or right
        return left

    def _parse_and(self) -> bool:
        left = self._parse_atom()
        while self._idx < len(self._tokens) and self._tokens[self._idx] == "AND":
            self._idx += 1
            right = self._parse_atom()
            left = left and right
        return left

    def _parse_atom(self) -> bool:
        if self._idx >= len(self._tokens):
            return True
        tok = self._tokens[self._idx]
        if tok == "(":
            self._idx += 1
            val = self._parse_or()
            if self._idx < len(self._tokens) and self._tokens[self._idx] == ")":
                self._idx += 1
            return val
        if tok in (")", "AND", "OR"):
            self._idx += 1
            return True
        self._idx += 1
        return not _contains_forbidden_clause(tok)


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
        tokens = _tokenize_expression(text)
        if not _ExpressionEvaluator(tokens).evaluate():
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
            # 先頭空行を除外したうえで非空行の先頭 5 行をヘッダとして抽出する
            non_empty_lines = [line.strip() for line in lic.splitlines() if line.strip()]
            header = " ".join(non_empty_lines[:5])
            if header:
                texts.append(header)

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
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="replace")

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
