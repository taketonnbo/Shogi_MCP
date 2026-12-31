"""ランタイム依存ライセンス自動収集および配布ディレクトリ検証スクリプト (CN-APP-004, CN-APP-005).

配布対象に含まれるランタイム依存パッケージ（`Requirement.extras` 経由の推移依存を含む）の
ライセンス表記・本文を収集し、MIT 本体ライセンス・PySide6 / Qt 6 の LGPL-3.0 動的リンク案内・
LGPL-3.0 / GPL-3.0 原文とあわせて `LICENSE`・`THIRD_PARTY_LICENSES.txt`・`licenses/` を生成する。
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

# LGPL-3.0 Section 4(b) 準拠のため PySide6 / Qt 6 動的リンク配布物へ必須同梱する原文ファイル
REQUIRED_QT_LGPL_FILES: tuple[tuple[str, str, str], ...] = (
    ("LGPL-3.0-only.txt", "GNU LESSER GENERAL PUBLIC LICENSE", "Version 3"),
    ("GPL-3.0-only.txt", "GNU GENERAL PUBLIC LICENSE", "Version 3"),
)

# 音声アセットおよび内蔵 TTS モデルのライセンス表記ファイル (CN-APP-004, CN-AUD-INV-003)
AUDIO_ASSETS_NOTICE_FILENAME = "AUDIO_ASSETS_NOTICE.txt"
REQUIRED_BGM_FILENAMES: tuple[str, ...] = (
    "bgm_home.ogg",
    "bgm_match_normal.ogg",
    "bgm_match_coaching.ogg",
    "bgm_match_climax.ogg",
    "bgm_result_win.ogg",
    "bgm_result_lose.ogg",
    "bgm_review.ogg",
)
REQUIRED_SE_FILENAMES: tuple[str, ...] = (
    "se_move_normal.wav",
    "se_move_capture.wav",
    "se_promote.wav",
    "se_check.wav",
    "se_game_start.wav",
    "se_select.wav",
    "se_invalid.wav",
    "se_chat_receive.wav",
    "se_game_over.wav",
)
REQUIRED_BRANDING_FILENAMES: tuple[str, ...] = (
    "app_icon.svg",
    "app_icon.png",
    "Shogi_MCP.ico",
    "brand_logo.svg",
    "brand_logo.png",
    "installer_wizard.bmp",
    "installer_wizard_small.bmp",
)
REQUIRED_ICON_FILENAMES: tuple[str, ...] = (
    "history.svg",
    "volume_on.svg",
    "volume_off.svg",
    "match_normal.svg",
    "coaching.svg",
    "hint.svg",
    "clipboard.svg",
    "import_kif.svg",
    "export_kif.svg",
    "warning.svg",
    "sparkle.svg",
    "home.svg",
    "pin.svg",
    "settings_note.svg",
    "undo.svg",
    "play.svg",
    "pause.svg",
    "flip.svg",
    "check.svg",
    "close.svg",
    "arrow_left.svg",
    "arrow_right.svg",
    "send.svg",
    "emblem_default_ai.svg",
    "emblem_custom.svg",
)
REQUIRED_TTS_MODEL_FILENAMES: tuple[str, ...] = (
    "kokoro-v1.0.int8.onnx",
    "voices-v1.0.bin",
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

    - `(dist_norm, active_extra)` 単位で辿ることで、`mcp -> pyjwt[crypto] -> cryptography` のような
      ランタイム必須 extra 経由の推移依存も漏れなく収集する。
    - 要求されていない extra（開発専用や任意機能）および `EXCLUDED_DISTRIBUTION_NAMES` は除外する。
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

    visited_states: set[tuple[str, str]] = {(root_norm, "")}
    queue: deque[tuple[str, str]] = deque([(root_norm, "")])
    collected: dict[str, importlib.metadata.Distribution] = {}

    while queue:
        current_norm, active_extra = queue.popleft()
        current_dist = installed.get(current_norm)
        if current_dist is None:
            continue

        for raw_req in current_dist.requires or ():
            try:
                req = Requirement(raw_req)
            except InvalidRequirement:
                continue

            if req.marker is not None:
                marker_env = {"extra": active_extra}
                if not req.marker.evaluate(marker_env):
                    continue

            dep_norm = normalize_dist_name(req.name)
            if dep_norm in EXCLUDED_DISTRIBUTION_NAMES or dep_norm == root_norm:
                continue
            dep_dist = installed.get(dep_norm)
            if dep_dist is None:
                continue

            collected.setdefault(dep_norm, dep_dist)

            # 基本依存（extra=""）と、要求された各 extra（例: crypto）をともに探索対象へ積む
            next_extras = [""] + sorted(normalize_dist_name(e) for e in req.extras)
            for ext in next_extras:
                state = (dep_norm, ext)
                if state not in visited_states:
                    visited_states.add(state)
                    queue.append(state)

    return sorted(
        collected.values(),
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

    qt_lgpl_src_dir = project_root / "packaging" / "licenses"
    for fname, _, _ in REQUIRED_QT_LGPL_FILES:
        src_file = qt_lgpl_src_dir / fname
        if not src_file.is_file():
            raise FileNotFoundError(f"LGPL-3.0 準拠用ライセンス原文が見つかりません: {src_file}")

    audio_notice_src = qt_lgpl_src_dir / AUDIO_ASSETS_NOTICE_FILENAME
    if not audio_notice_src.is_file():
        raise FileNotFoundError(
            f"音声アセット・TTS モデルライセンス表記が見つかりません: {audio_notice_src}"
        )

    shutil.copy2(root_license, output_dir / "LICENSE")

    licenses_dir = output_dir / "licenses"
    if licenses_dir.exists():
        shutil.rmtree(licenses_dir)
    licenses_dir.mkdir(parents=True, exist_ok=True)

    # PySide6 / Qt 6 用 LGPL-3.0 および GPL-3.0 公式全文を確実同梱 (LGPL-3.0 Section 4(b))
    qt_lgpl_dest_dir = licenses_dir / "qt-lgpl-3.0"
    qt_lgpl_dest_dir.mkdir(parents=True, exist_ok=True)
    for fname, _, _ in REQUIRED_QT_LGPL_FILES:
        shutil.copy2(qt_lgpl_src_dir / fname, qt_lgpl_dest_dir / fname)

    # BGM / SE / Kokoro-82M ライセンス表記ファイルを同梱 (CN-APP-004, CN-AUD-INV-003)
    audio_notice_dest_dir = licenses_dir / "audio-assets"
    audio_notice_dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(audio_notice_src, audio_notice_dest_dir / AUDIO_ASSETS_NOTICE_FILENAME)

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
                dest = pkg_dir / src.name
                if dest.exists():
                    dest = pkg_dir / f"{src.stem}_{idx}{src.suffix}"
                shutil.copy2(src, dest)
                copied_rel.append(dest.relative_to(output_dir).as_posix())
        else:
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
        "Shogi_MCP - Third-Party Licenses & LGPL-3.0 Dynamic Linking Notice",
        "==================================================================",
        "",
        "1. Application & Built-in Shogi Engine License (Shogi_MCP)",
        "----------------------------------------------------------",
        "Shogi_MCP and its bundled USI Shogi engine (shogi-mcp-engine /",
        "shogi-mcp-engine.exe) are licensed under the MIT License.",
        "shogi-mcp-engine is implemented from scratch in Rust using only the Rust",
        "standard library (zero third-party crate dependencies).",
        "The full text of the MIT License is provided in the accompanying LICENSE file.",
        "",
        "2. Qt 6 / PySide6 LGPL-3.0 Compliance Notice",
        "--------------------------------------------",
        "This distribution uses PySide6 (Qt for Python) and Qt 6 libraries under the",
        "GNU Lesser General Public License version 3 (LGPL-3.0).",
        "- Full license texts included with this distribution (LGPL-3.0 Section 4(b)):",
        "  * licenses/qt-lgpl-3.0/LGPL-3.0-only.txt",
        "  * licenses/qt-lgpl-3.0/GPL-3.0-only.txt",
        "- Shogi_MCP is distributed in PyInstaller --onedir layout so that the Qt 6 /",
        "  PySide6 shared libraries (DLLs, including QtMultimedia) remain dynamically",
        "  linked and replaceable by compatible builds under LGPL-3.0 Section 4(d).",
        "- Excluded components: PySide6-WebEngine and PySide6-Pdf are excluded from",
        "  this distribution bundle.",
        "- Corresponding Qt 6 and PySide6 source code is available from:",
        "  * https://download.qt.io/official_releases/qt/",
        "  * https://code.qt.io/cgit/pyside/pyside-setup.git/",
        "",
        "3. Audio Assets & Built-in TTS Model Notice",
        "-------------------------------------------",
        "Detailed notice file: licenses/audio-assets/AUDIO_ASSETS_NOTICE.txt",
        "- BGM Assets (7 tracks under shogi_mcp/assets/audio/bgm/):",
        "  bgm_home.ogg, bgm_match_normal.ogg, bgm_match_coaching.ogg,",
        "  bgm_match_climax.ogg, bgm_result_win.ogg, bgm_result_lose.ogg,",
        "  bgm_review.ogg.",
        "  These tracks are project-specific assets generated under a paid Suno Pro",
        "  plan and bundled with Shogi_MCP. They are NOT covered by the MIT License",
        "  that governs the Shogi_MCP source code.",
        "- Sound Effect (SE) Assets (9 files under shogi_mcp/assets/audio/se/):",
        "  se_move_normal.wav, se_move_capture.wav, se_promote.wav, se_check.wav,",
        "  se_game_start.wav, se_select.wav, se_invalid.wav, se_chat_receive.wav,",
        "  se_game_over.wav.",
        "  Original procedurally synthesized assets licensed under the MIT License.",
        "- Built-in TTS Model - Kokoro-82M (kokoro-v1.0.int8.onnx / voices-v1.0.bin):",
        "  Licensed under Apache-2.0 (https://huggingface.co/hexgrad/Kokoro-82M).",
        "  Bundled in release builds under shogi_mcp/assets/audio/tts/ (fetched with",
        "  SHA-256 verification) or placed by the user in %APPDATA%\\Shogi_MCP\\tts\\.",
        "  Packages with GPL-3.0 transitive dependencies",
        "  (kokoro-onnx [MIT], misaki [Apache-2.0]) and GPL-licensed packages",
        "  (phonemizer, espeakng-loader) are NOT used; Shogi_MCP runs direct ONNX",
        "  inference via onnxruntime (MIT), numpy, pyopenjtalk-plus (MIT),",
        "  SudachiPy (Apache-2.0), and sudachidict-core (Apache-2.0).",
        "",
        "4. Bundled Runtime Dependencies",
        "-------------------------------",
    ]
    for rec in records:
        files_note = ", ".join(rec.copied_files) if rec.copied_files else "(metadata summary only)"
        lines.append(f"- {rec.name} {rec.version} | {rec.license_summary} | Files: {files_note}")

    lines.append("")
    # Inno Setup 6 の InfoAfterFile が確実に UTF-8 として解釈できるよう UTF-8 (BOM 付き) で出力
    (output_dir / "THIRD_PARTY_LICENSES.txt").write_text(
        "\n".join(lines),
        encoding="utf-8-sig",
    )
    return records


def verify_distribution_dir(
    dist_dir: Path,
    *,
    require_executables: bool = False,
    require_audio_assets: bool = False,
    require_tts_models: bool = False,
) -> list[str]:
    """配布ディレクトリのライセンス同梱・音声アセット同梱・除外モジュール未混入を検証する."""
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
        notice_text = notice_file.read_text(encoding="utf-8-sig", errors="replace")
        if "PySide6" not in notice_text:
            errors.append("THIRD_PARTY_LICENSES.txt に PySide6 の表記がありません。")
        if "LGPL-3.0" not in notice_text:
            errors.append("THIRD_PARTY_LICENSES.txt に LGPL-3.0 準拠表記がありません。")
        if "Suno" not in notice_text:
            errors.append("THIRD_PARTY_LICENSES.txt に BGM（Suno）の表記がありません。")
        if "Kokoro-82M" not in notice_text or "Apache-2.0" not in notice_text:
            errors.append(
                "THIRD_PARTY_LICENSES.txt に Kokoro-82M (Apache-2.0) の表記がありません。"
            )

    licenses_subdir = dist_dir / "licenses"
    if not licenses_subdir.is_dir() or not any(p.is_file() for p in licenses_subdir.rglob("*")):
        errors.append("licenses/ ディレクトリに依存ライセンス本文ファイルが存在しません。")

    # PySide6 / Qt 6 の LGPL-3.0 / GPL-3.0 原文同梱を検証 (LGPL-3.0 Section 4(b))
    qt_lgpl_dir = licenses_subdir / "qt-lgpl-3.0"
    for fname, expected_title, expected_ver in REQUIRED_QT_LGPL_FILES:
        fpath = qt_lgpl_dir / fname
        if not fpath.is_file():
            errors.append(f"LGPL-3.0 準拠用ライセンス原文が不足しています: {fname}")
        else:
            body = fpath.read_text(encoding="utf-8", errors="replace")
            if expected_title not in body or expected_ver not in body:
                errors.append(f"ライセンス原文 {fname} の内容検証に失敗しました。")

    # 音声アセット・Kokoro-82M モデルライセンス表記ファイルの同梱を検証
    audio_notice_file = licenses_subdir / "audio-assets" / AUDIO_ASSETS_NOTICE_FILENAME
    if not audio_notice_file.is_file():
        errors.append(f"音声アセットライセンス表記が不足しています: {AUDIO_ASSETS_NOTICE_FILENAME}")
    else:
        audio_notice_body = audio_notice_file.read_text(encoding="utf-8", errors="replace")
        for marker in ("Suno", "NOT covered", "Kokoro-82M", "Apache-2.0", "MIT"):
            if marker not in audio_notice_body:
                errors.append(f"{AUDIO_ASSETS_NOTICE_FILENAME} に {marker} の表記がありません。")

    if require_executables:
        for exe_name in ("Shogi_MCP.exe", "shogi-mcp-bridge.exe", "shogi-mcp-engine.exe"):
            if not (dist_dir / exe_name).is_file():
                errors.append(f"必須実行ファイルが不足しています: {exe_name}")
        branding_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "branding"
        for fname in REQUIRED_BRANDING_FILENAMES:
            if not (branding_dir / fname).is_file():
                errors.append(f"必須ブランドアセットが不足しています: {fname}")
        icons_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "icons"
        for fname in REQUIRED_ICON_FILENAMES:
            if not (icons_dir / fname).is_file():
                errors.append(f"必須 UI アイコンアセットが不足しています: {fname}")

    if require_audio_assets:
        bgm_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "audio" / "bgm"
        for fname in REQUIRED_BGM_FILENAMES:
            if not (bgm_dir / fname).is_file():
                errors.append(f"必須 BGM アセットが不足しています: {fname}")
        se_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "audio" / "se"
        for fname in REQUIRED_SE_FILENAMES:
            if not (se_dir / fname).is_file():
                errors.append(f"必須 SE アセットが不足しています: {fname}")
        if require_executables:
            pyside_dir = dist_dir / "_internal" / "PySide6"
            has_qt_multimedia = pyside_dir.is_dir() and any(
                "qtmultimedia" in p.name.lower() or "qt6multimedia" in p.name.lower()
                for p in pyside_dir.rglob("*")
                if p.is_file()
            )
            if not has_qt_multimedia:
                errors.append("PySide6.QtMultimedia バイナリが配布ディレクトリに見当たりません。")

    if require_tts_models:
        tts_dir = dist_dir / "_internal" / "shogi_mcp" / "assets" / "audio" / "tts"
        for fname in REQUIRED_TTS_MODEL_FILENAMES:
            model_file = tts_dir / fname
            if not model_file.is_file():
                errors.append(f"必須内蔵 TTS モデルが不足しています: {fname}")
            elif model_file.stat().st_size == 0:
                errors.append(f"必須内蔵 TTS モデルが空ファイルです: {fname}")

    for path in dist_dir.rglob("*"):
        if not path.is_file():
            continue
        rel_path = path.relative_to(dist_dir)
        lower_rel = rel_path.as_posix().lower()
        if any(pat in lower_rel for pat in FORBIDDEN_BUNDLE_PATTERNS):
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
        help=(
            "--verify-dir 検証時に Shogi_MCP.exe / shogi-mcp-bridge.exe / "
            "shogi-mcp-engine.exe の存在も必須とする"
        ),
    )
    parser.add_argument(
        "--require-audio-assets",
        action="store_true",
        help=(
            "--verify-dir 検証時に BGM 7 曲・SE 9 音の同梱"
            "（および exe 要求時は QtMultimedia）を必須とする"
        ),
    )
    parser.add_argument(
        "--require-tts-models",
        action="store_true",
        help=(
            "--verify-dir 検証時に内蔵 TTS モデル"
            "（kokoro-v1.0.int8.onnx / voices-v1.0.bin）の非空同梱を必須とする"
        ),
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
            require_audio_assets=args.require_audio_assets,
            require_tts_models=args.require_tts_models,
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
