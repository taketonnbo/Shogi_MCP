"""ランタイム依存ライセンス自動収集および配布ディレクトリ検証スクリプト (CN-APP-004, CN-APP-005).

配布対象に含まれるランタイム依存パッケージのライセンス表記・本文を収集し、
MIT 本体ライセンスおよび PySide6 / Qt 6 の LGPL-3.0 動的リンク案内とともに
`LICENSE`・`THIRD_PARTY_LICENSES.txt`・`licenses/` を生成・検証する。
"""

from __future__ import annotations

import argparse
import importlib.metadata
import re
import shutil
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from packaging.requirements import InvalidRequirement, Requirement

# 配布ビルド（PyInstaller）で明示除外するパッケージ（ライセンス一覧からも除外する）
EXCLUDED_DISTRIBUTION_NAMES: frozenset[str] = frozenset(
    {
        "pyside6-webengine",
        "pyside6-pdf",
    }
)

# 配布ディレクトリ内に混入してはならない除外モジュール名パターン（小文字部分一致）
FORBIDDEN_BUNDLE_PATTERNS: tuple[str, ...] = (
    "qtwebengine",
    "qt6webengine",
    "qtpdf",
    "qt6pdf",
    "qpdf.dll",
)

_LICENSE_FILE_PREFIXES: tuple[str, ...] = (
    "license",
    "licence",
    "copying",
    "notice",
    "authors",
)


@dataclass(frozen=True)
class PackageLicenseRecord:
    """収集された 1 パッケージ分のライセンス情報."""

    name: str
    normalized_name: str
    version: str
    license_summary: str
    copied_files: tuple[str, ...]


def normalize_dist_name(name: str) -> str:
    """PEP 503 規則でパッケージ名を正規化する."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


def _extract_license_summary(dist: importlib.metadata.Distribution) -> str:
    """Distribution メタデータから人間可読なライセンス要約文字列を抽出する."""
    meta = dist.metadata
    expr = (meta.get("License-Expression") or "").strip()
    if expr:
        return expr

    classifiers = [
        c.removeprefix("License ::").strip()
        for c in (meta.get_all("Classifier") or [])
        if c.startswith("License ::")
    ]
    if classifiers:
        return " / ".join(dict.fromkeys(classifiers))

    lic = (meta.get("License") or "").strip()
    if lic:
        first_line = next((line.strip() for line in lic.splitlines() if line.strip()), "")
        if first_line:
            return first_line[:120]

    return "See bundled license text or upstream package metadata"


def _iter_dist_license_files(dist: importlib.metadata.Distribution) -> list[Path]:
    """Distribution の RECORD / dist-info 内からライセンス本文ファイル一覧を抽出する."""
    found: list[Path] = []
    seen_resolved: set[Path] = set()

    for rel in dist.files or ():
        parts_lower = [p.lower() for p in rel.parts]
        name_lower = rel.name.lower()
        in_licenses_dir = any(p == "licenses" for p in parts_lower[:-1])
        is_license_name = any(name_lower.startswith(pref) for pref in _LICENSE_FILE_PREFIXES)
        if not (in_licenses_dir or is_license_name):
            continue
        if name_lower.endswith((".py", ".pyc", ".pyd", ".dll", ".so")):
            continue
        located = Path(str(dist.locate_file(rel)))
        if located.is_file():
            resolved = located.resolve()
            if resolved not in seen_resolved:
                seen_resolved.add(resolved)
                found.append(located)

    return sorted(found, key=lambda p: p.name.lower())


def collect_runtime_distributions(
    root_package: str = "shogi-mcp",
) -> list[importlib.metadata.Distribution]:
    """`root_package` の推移的ランタイム依存パッケージを BFS で収集する.

    - `extra` 依存（開発用・任意機能）および `EXCLUDED_DISTRIBUTION_NAMES` は除外する。
    - `root_package` 自体は本体 MIT ライセンスとして別枠出力するため含めない。
    """
    installed: dict[str, importlib.metadata.Distribution] = {}
    for dist in importlib.metadata.distributions():
        raw_name = (dist.metadata.get("Name") or "").strip()
        if raw_name:
            norm = normalize_dist_name(raw_name)
            installed.setdefault(norm, dist)

    root_norm = normalize_dist_name(root_package)
    if root_norm not in installed:
        raise LookupError(f"ルートパッケージ {root_package!r} が現在の環境に存在しません。")

    visited: set[str] = {root_norm}
    queue: deque[importlib.metadata.Distribution] = deque([installed[root_norm]])
    runtime_dists: list[importlib.metadata.Distribution] = []

    while queue:
        current = queue.popleft()
        for raw_req in current.requires or ():
            try:
                req = Requirement(raw_req)
            except InvalidRequirement:
                continue
            if req.marker is not None:
                # extra 専用依存はランタイム必須ではないためスキップ
                if "extra" in str(req.marker):
                    continue
                if not req.marker.evaluate():
                    continue
            dep_norm = normalize_dist_name(req.name)
            if dep_norm in EXCLUDED_DISTRIBUTION_NAMES or dep_norm in visited:
                continue
            visited.add(dep_norm)
            dep_dist = installed.get(dep_norm)
            if dep_dist is not None:
                runtime_dists.append(dep_dist)
                queue.append(dep_dist)

    return sorted(
        runtime_dists,
        key=lambda d: normalize_dist_name(d.metadata.get("Name") or ""),
    )


def generate_license_bundle(
    output_dir: Path,
    *,
    project_root: Path,
    root_package: str = "shogi-mcp",
) -> list[PackageLicenseRecord]:
    """指定ディレクトリへ `LICENSE`・`THIRD_PARTY_LICENSES.txt`・`licenses/` を出力する."""
    output_dir.mkdir(parents=True, exist_ok=True)
    root_license = project_root / "LICENSE"
    if not root_license.is_file():
        raise FileNotFoundError(f"本体ライセンスファイルが見つかりません: {root_license}")

    shutil.copy2(root_license, output_dir / "LICENSE")

    licenses_dir = output_dir / "licenses"
    if licenses_dir.exists():
        shutil.rmtree(licenses_dir)
    licenses_dir.mkdir(parents=True, exist_ok=True)

    records: list[PackageLicenseRecord] = []
    for dist in collect_runtime_distributions(root_package=root_package):
        name = (dist.metadata.get("Name") or "unknown").strip()
        norm = normalize_dist_name(name)
        version = (dist.version or "unknown").strip()
        summary = _extract_license_summary(dist)

        copied_rel: list[str] = []
        src_files = _iter_dist_license_files(dist)
        if src_files:
            pkg_dir = licenses_dir / norm
            pkg_dir.mkdir(parents=True, exist_ok=True)
            for idx, src in enumerate(src_files):
                dest_name = src.name
                dest = pkg_dir / dest_name
                if dest.exists():
                    dest = pkg_dir / f"{src.stem}_{idx}{src.suffix}"
                shutil.copy2(src, dest)
                copied_rel.append(dest.relative_to(output_dir).as_posix())
        else:
            # メタデータ内 License フィールドをフォールバック保存
            lic_body = (dist.metadata.get("License") or "").strip()
            if lic_body:
                pkg_dir = licenses_dir / norm
                pkg_dir.mkdir(parents=True, exist_ok=True)
                dest = pkg_dir / "LICENSE_METADATA.txt"
                dest.write_text(lic_body + "\n", encoding="utf-8")
                copied_rel.append(dest.relative_to(output_dir).as_posix())

        records.append(
            PackageLicenseRecord(
                name=name,
                normalized_name=norm,
                version=version,
                license_summary=summary,
                copied_files=tuple(copied_rel),
            )
        )

    lines: list[str] = [
        "Shogi_MCP — Third-Party Licenses & LGPL-3.0 Dynamic Linking Notice",
        "==================================================================",
        "",
        "1. Application License (Shogi_MCP)",
        "----------------------------------",
        "Shogi_MCP is licensed under the MIT License.",
        "The full text of the MIT License is provided in the accompanying LICENSE file.",
        "",
        "2. Qt 6 / PySide6 LGPL-3.0 Compliance Notice",
        "--------------------------------------------",
        "This distribution uses PySide6 (Qt for Python) and Qt 6 libraries under the",
        "GNU Lesser General Public License version 3 (LGPL-3.0).",
        "- Shogi_MCP is distributed in PyInstaller --onedir layout so that the Qt 6 /",
        "  PySide6 shared libraries (DLLs) remain dynamically linked and replaceable",
        "  by compatible builds under LGPL-3.0 Section 4(d).",
        "- Excluded components: PySide6-WebEngine and PySide6-Pdf are excluded from",
        "  this distribution bundle.",
        "- Corresponding Qt 6 and PySide6 source code is available from:",
        "  * https://download.qt.io/official_releases/qt/",
        "  * https://code.qt.io/cgit/pyside/pyside-setup.git/",
        "",
        "3. Bundled Runtime Dependencies",
        "-------------------------------",
    ]
    for rec in records:
        files_note = ", ".join(rec.copied_files) if rec.copied_files else "(metadata summary only)"
        lines.append(f"- {rec.name} {rec.version} | {rec.license_summary} | Files: {files_note}")

    lines.append("")
    (output_dir / "THIRD_PARTY_LICENSES.txt").write_text(
        "\n".join(lines),
        encoding="utf-8",
    )
    return records


def verify_distribution_dir(
    dist_dir: Path,
    *,
    require_executables: bool = False,
) -> list[str]:
    """配布ディレクトリのライセンス同梱および除外モジュール未混入を検証する."""
    errors: list[str] = []
    if not dist_dir.is_dir():
        return [f"配布ディレクトリが存在しません: {dist_dir}"]

    license_file = dist_dir / "LICENSE"
    if not license_file.is_file():
        errors.append("本体 LICENSE ファイルが同梱されていません。")
    else:
        lic_text = license_file.read_text(encoding="utf-8", errors="replace")
        if "MIT License" not in lic_text:
            errors.append("同梱 LICENSE ファイルに MIT License 表記がありません。")

    notice_file = dist_dir / "THIRD_PARTY_LICENSES.txt"
    if not notice_file.is_file():
        errors.append("THIRD_PARTY_LICENSES.txt が同梱されていません。")
    else:
        notice_text = notice_file.read_text(encoding="utf-8", errors="replace")
        if "PySide6" not in notice_text:
            errors.append("THIRD_PARTY_LICENSES.txt に PySide6 の表記がありません。")
        if "LGPL" not in notice_text:
            errors.append("THIRD_PARTY_LICENSES.txt に LGPL-3.0 準拠表記がありません。")

    licenses_subdir = dist_dir / "licenses"
    if not licenses_subdir.is_dir() or not any(licenses_subdir.rglob("*")):
        errors.append("licenses/ ディレクトリに依存ライセンス本文ファイルが存在しません。")

    if require_executables:
        for exe_name in ("Shogi_MCP.exe", "shogi-mcp-bridge.exe"):
            if not (dist_dir / exe_name).is_file():
                errors.append(f"必須実行ファイルが不足しています: {exe_name}")

    for path in dist_dir.rglob("*"):
        if not path.is_file():
            continue
        lower_name = path.name.lower()
        if any(pat in lower_name for pat in FORBIDDEN_BUNDLE_PATTERNS):
            rel_path = path.relative_to(dist_dir)
            errors.append(f"除外対象モジュールが配布ディレクトリへ混入しています: {rel_path}")

    return errors


def main(argv: list[str] | None = None) -> int:
    """CLI エントリポイント."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Shogi_MCP 配布用ライセンス収集・検証ツール (CN-APP-004, CN-APP-005)"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="LICENSE / THIRD_PARTY_LICENSES.txt / licenses/ を出力するディレクトリ",
    )
    parser.add_argument(
        "--verify-dir",
        type=Path,
        help="ライセンス同梱と除外モジュール未混入を検証する配布ディレクトリ",
    )
    parser.add_argument(
        "--require-executables",
        action="store_true",
        help="--verify-dir 検証時に Shogi_MCP.exe / shogi-mcp-bridge.exe の存在も必須とする",
    )
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="プロジェクトルートディレクトリ（既定: リポジトリルート）",
    )
    args = parser.parse_args(argv)

    if args.output_dir is None and args.verify_dir is None:
        parser.error("--output-dir または --verify-dir のいずれかを指定してください。")

    if args.output_dir is not None:
        records = generate_license_bundle(
            args.output_dir,
            project_root=args.project_root,
        )
        print(
            f"[OK] ライセンスバンドルを生成しました: {args.output_dir} "
            f"(対象ランタイム依存: {len(records)} パッケージ)"
        )

    if args.verify_dir is not None:
        errors = verify_distribution_dir(
            args.verify_dir,
            require_executables=args.require_executables,
        )
        if errors:
            print("[FAIL] 配布ディレクトリ検証に失敗しました:")
            for err in errors:
                print(f"  - {err}")
            return 1
        print(f"[PASS] 配布ディレクトリ検証合格: {args.verify_dir}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
