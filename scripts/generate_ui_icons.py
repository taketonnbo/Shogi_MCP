"""Shogi_MCP 単色 SVG アイコン・非キャラ丸アバターアセット生成スクリプト (Issue 269)."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "src" / "shogi_mcp" / "assets" / "icons"

UI_ICON_BODIES: dict[str, str] = {
    "history": (
        '<path d="M5 4h11a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4z"/>\n'
        '  <path d="M18 7h1.5a1.5 1.5 0 0 1 0 3H18"/>\n'
        '  <path d="M8.5 9h6"/>\n'
        '  <path d="M8.5 12.5h6"/>\n'
        '  <path d="M8.5 16h3.5"/>'
    ),
    "volume_on": (
        '<path d="M4 9.5h3.8L12.5 5.5v13L7.8 14.5H4a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1z"/>\n'
        '  <path d="M15.8 9a4.2 4.2 0 0 1 0 6"/>\n'
        '  <path d="M18.4 6.5a7.8 7.8 0 0 1 0 11"/>'
    ),
    "volume_off": (
        '<path d="M4 9.5h3.8L12.5 5.5v13L7.8 14.5H4a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1z"/>\n'
        '  <path d="M16 9.5l5 5"/>\n'
        '  <path d="M21 9.5l-5 5"/>'
    ),
    "match_normal": (
        '<path d="M5 19l6.5-6.5"/>\n'
        '  <path d="M7.5 14l2.5 2.5"/>\n'
        '  <path d="M19 5l-7 7"/>\n'
        '  <path d="M14.5 5H19v4.5"/>\n'
        '  <path d="M19 19l-6.5-6.5"/>\n'
        '  <path d="M16.5 14L14 16.5"/>\n'
        '  <path d="M5 5l7 7"/>\n'
        '  <path d="M9.5 5H5v4.5"/>'
    ),
    "coaching": (
        '<path d="M2.5 9.5L12 5l9.5 4.5L12 14 2.5 9.5z"/>\n'
        '  <path d="M6.5 11.4v4.3c0 1.4 2.5 2.8 5.5 2.8s5.5-1.4 5.5-2.8v-4.3"/>\n'
        '  <path d="M21 10v5"/>'
    ),
    "hint": (
        '<path d="M9 17.5h6"/>\n'
        '  <path d="M10 20.5h4"/>\n'
        '  <path d="M12 3.5a5.8 5.8 0 0 0-3.6 10.3'
        "c.7.6 1.1 1.4 1.1 2.2v.5h5v-.5"
        'c0-.8.4-1.6 1.1-2.2A5.8 5.8 0 0 0 12 3.5z"/>'
    ),
    "clipboard": (
        '<rect x="5" y="5" width="14" height="16" rx="2"/>\n'
        '  <path d="M9 5a1.5 1.5 0 0 1 1.5-1.5h3A1.5 1.5 0 0 1 15 5v1H9V5z"/>\n'
        '  <path d="M8.5 11h7"/>\n'
        '  <path d="M8.5 14.5h7"/>\n'
        '  <path d="M8.5 18h4"/>'
    ),
    "import_kif": (
        '<path d="M12 4v10"/>\n'
        '  <path d="M8.5 10.5L12 14l3.5-3.5"/>\n'
        '  <path d="M4.5 15.5V18a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-2.5"/>'
    ),
    "export_kif": (
        '<path d="M12 14V4"/>\n'
        '  <path d="M8.5 7.5L12 4l3.5 3.5"/>\n'
        '  <path d="M4.5 15.5V18a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-2.5"/>'
    ),
    "warning": (
        '<path d="M10.4 4.4L3 17.5a1.8 1.8 0 0 0 1.6 2.7h14.8'
        'a1.8 1.8 0 0 0 1.6-2.7L13.6 4.4a1.8 1.8 0 0 0-3.2 0z"/>\n'
        '  <path d="M12 9.5v4.2"/>\n'
        '  <path d="M12 16.8h.01"/>'
    ),
    "sparkle": (
        '<path d="M12 3.5l1.9 5.3 5.3 1.9-5.3 1.9L12 18'
        'l-1.9-5.4-5.3-1.9 5.3-1.9L12 3.5z"/>\n'
        '  <path d="M18.5 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8'
        '-.7-1.8-1.8-.7 1.8-.7.7-1.8z"/>'
    ),
    "home": (
        '<path d="M3.5 11L12 4l8.5 7"/>\n'
        '  <path d="M6 9.5V19a1.5 1.5 0 0 0 1.5 1.5h9'
        'A1.5 1.5 0 0 0 18 19V9.5"/>\n'
        '  <path d="M10 20.5v-5.5h4v5.5"/>'
    ),
    "pin": ('<path d="M9.5 4.5h5l-1 5 3 3v1.5H7.5v-1.5l3-3-1-5z"/>\n  <path d="M12 14v6.5"/>'),
    "settings_note": (
        '<circle cx="12" cy="12" r="3"/>\n'
        '  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06'
        "a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33"
        " 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09"
        "a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06"
        "a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82"
        " 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09"
        "a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06"
        "a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9"
        "a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09"
        "a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06"
        "a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9"
        "c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09"
        'a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "undo": ('<path d="M8.5 6.5L4.5 10.5l4 4"/>\n  <path d="M4.5 10.5h9a5 5 0 0 1 0 10h-2"/>'),
    "play": '<path d="M7.5 5.2l11 6.8-11 6.8V5.2z"/>',
    "pause": (
        '<rect x="6.5" y="5" width="4" height="14" rx="1"/>\n'
        '  <rect x="13.5" y="5" width="4" height="14" rx="1"/>'
    ),
    "flip": (
        '<path d="M8.5 5v13.5"/>\n'
        '  <path d="M5.5 8l3-3 3 3"/>\n'
        '  <path d="M15.5 19V5.5"/>\n'
        '  <path d="M12.5 16l3 3 3-3"/>'
    ),
    "check": '<path d="M5 12.5l4.6 4.6L19 7"/>',
    "close": '<path d="M6.5 6.5l11 11"/>\n  <path d="M17.5 6.5l-11 11"/>',
    "arrow_left": '<path d="M19 12H5.5"/>\n  <path d="M11 6.5L5.5 12l5.5 5.5"/>',
    "arrow_right": '<path d="M5 12h13.5"/>\n  <path d="M13 6.5L18.5 12 13 17.5"/>',
    "send": (
        '<path d="M20.5 4L3.8 10.7l6.6 2.6 2.6 6.6L20.5 4z"/>\n  <path d="M10.4 13.3l10.1-9.3"/>'
    ),
}

# 標準 AI / カスタム丸アバター用の単色・2 色エンブレム（theme.py の色を注入）
EMBLEM_SVGS: dict[str, str] = {
    "emblem_default_ai": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <g stroke="{{PRIMARY}}" stroke-width="2.2" stroke-linecap="round" fill="none">
    <path d="M20 26 H12"/>
    <path d="M20 34 H10"/>
    <path d="M20 42 H13"/>
    <path d="M44 26 H52"/>
    <path d="M44 34 H54"/>
    <path d="M44 42 H51"/>
    <path d="M26 46 V53"/>
    <path d="M38 46 V53"/>
  </g>
  <g fill="{{BG}}" stroke="{{PRIMARY}}" stroke-width="2">
    <circle cx="10" cy="26" r="2.6"/>
    <circle cx="8" cy="34" r="2.6"/>
    <circle cx="11" cy="42" r="2.6"/>
    <circle cx="54" cy="26" r="2.6"/>
    <circle cx="56" cy="34" r="2.6"/>
    <circle cx="53" cy="42" r="2.6"/>
    <circle cx="26" cy="55" r="2.6"/>
    <circle cx="38" cy="55" r="2.6"/>
  </g>
  <path d="M32 12 L44 19 L47 45 Q47.2 47 45 47 H19 Q16.8 47 17 45 L20 19 Z"
        fill="{{PRIMARY}}" stroke="{{ACCENT}}" stroke-width="2" stroke-linejoin="round"/>
  <path d="M32 21 C33.5 28 36 30.5 41.5 32 C36 33.5 33.5 36 32 42
           C30.5 36 28 33.5 22.5 32 C28 30.5 30.5 28 32 21 Z"
        fill="{{BG}}"/>
</svg>
""",
    "emblem_custom": """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <circle cx="28" cy="23" r="8.5" fill="none" stroke="{{PRIMARY}}" stroke-width="2.6"/>
  <path d="M13 48 C13 38.5 19.5 34.5 28 34.5 C34 34.5 38.5 36.8 41 40.5"
        fill="none" stroke="{{PRIMARY}}" stroke-width="2.6" stroke-linecap="round"/>
  <path d="M47 16 L48.8 20.5 L53.2 22.2 L48.8 24 L47 28.5 L45.2 24 L40.8 22.2 L45.2 20.5 Z"
        fill="{{ACCENT}}"/>
  <path d="M38 45 L51 32 L54 35 L41 48 L36 50 Z"
        fill="{{PRIMARY}}" stroke="{{ACCENT}}" stroke-width="1.6" stroke-linejoin="round"/>
  <path d="M49 44 H55 M52 41 V47"
        stroke="{{ACCENT}}" stroke-width="2.2" stroke-linecap="round"/>
</svg>
""",
}


def generate_all(output_dir: Path = OUTPUT_DIR) -> list[Path]:
    """全 SVG アイコン・エンブレムファイルを生成してパス一覧を返す."""
    output_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []
    for name, body in UI_ICON_BODIES.items():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
            'fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round">\n'
            f"  {body}\n"
            "</svg>\n"
        )
        out = output_dir / f"{name}.svg"
        out.write_text(svg, encoding="utf-8", newline="\n")
        generated.append(out)

    for name, svg in EMBLEM_SVGS.items():
        out = output_dir / f"{name}.svg"
        out.write_text(svg, encoding="utf-8", newline="\n")
        generated.append(out)

    return generated


def main() -> int:
    paths = generate_all()
    print(f"GENERATED {len(paths)} SVG files in {OUTPUT_DIR.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
