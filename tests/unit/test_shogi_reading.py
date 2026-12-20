"""将棋用語読み前処理および URL/Markdown/記号正規化の単体テスト (#104)."""

from __future__ import annotations

import pytest

from shogi_mcp.audio.shogi_reading import normalize_for_tts


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("▲７六歩", "ななろくふ"),
        ("△２二角成", "にーにーかくなり"),
        ("７六歩打", "ななろくふうち"),
        ("▲7六歩(7七)", "ななろくふ"),
        ("△2二角成(8八)", "にーにーかくなり"),
        ("▲2二角不成", "にーにーかくならず"),
        ("▲同　銀", "どうぎん"),
        ("△同銀", "どうぎん"),
        ("▲5八金左", "ごーはちきんひだり"),
        ("▲5八金右", "ごーはちきんみぎ"),
        ("▲4五桂打", "よんごーけいうち"),
        ("▲2八飛", "にーはちひしゃ"),
        ("▲1一龍", "いちいちりゅう"),
    ],
)
def test_shogi_move_notation_reading(raw: str, expected: str) -> None:
    assert normalize_for_tts(raw) == expected


@pytest.mark.parametrize(
    ("term", "reading"),
    [
        ("香車", "きょうしゃ"),
        ("桂馬", "けいま"),
        ("飛車", "ひしゃ"),
        ("角行", "かくぎょう"),
        ("銀", "ぎん"),
        ("王手", "おうて"),
        ("詰み", "つみ"),
        ("詰めろ", "つめろ"),
        ("投了", "とうりょう"),
        ("千日手", "せんにちて"),
        ("連続王手の千日手", "れんぞくおうてのせんにちて"),
        ("持将棋", "じしょうぎ"),
        ("定跡", "じょうせき"),
        ("居飛車", "いびしゃ"),
        ("振り飛車", "ふりびしゃ"),
        ("四間飛車", "しけんびしゃ"),
        ("矢倉", "やぐら"),
        ("美濃囲い", "みのがこい"),
        ("穴熊", "あなぐま"),
        ("必至", "ひっし"),
    ],
)
def test_shogi_terms_reading(term: str, reading: str) -> None:
    assert reading in normalize_for_tts(f"ここは{term}が重要です。")


def test_standalone_gin_does_not_corrupt_ordinary_compounds() -> None:
    assert "銀行" in normalize_for_tts("銀行へ行く")
    assert "銀座" in normalize_for_tts("銀座を歩く")
    assert "水銀" in normalize_for_tts("水銀温度計")
    assert "ぎん" in normalize_for_tts("右の銀を上がります。")


def test_mixed_sentence_with_moves_and_terms() -> None:
    result = normalize_for_tts("▲７六歩から角換わりを狙い、次は△２二角成です。王手にご注意！")
    assert "ななろくふ" in result
    assert "かくがわり" in result
    assert "にーにーかくなり" in result
    assert "おうて" in result
    assert "▲" not in result
    assert "△" not in result


def test_strips_urls_markdown_and_emojis() -> None:
    raw = (
        "### 見出し\n"
        "**重要**な[解説](https://example.com/guide)です！\n"
        "https://example.org/foo?bar=1\n"
        "![画像](https://example.com/pic.png)\n"
        "```python\nprint('ignore me')\n```\n"
        "`7g7f` も確認しましょう。🔥✨🎉"
    )
    cleaned = normalize_for_tts(raw)
    assert "https://" not in cleaned
    assert "print" not in cleaned
    assert "**" not in cleaned
    assert "###" not in cleaned
    assert "画像" not in cleaned
    assert "🔥" not in cleaned
    assert "✨" not in cleaned
    assert "🎉" not in cleaned
    assert "重要" in cleaned
    assert "解説" in cleaned
    assert "7g7f" in cleaned


def test_empty_or_symbol_only_returns_empty_string() -> None:
    assert normalize_for_tts("") == ""
    assert normalize_for_tts("   \n\t  ") == ""
    assert normalize_for_tts("https://example.com/only-url") == ""
    assert normalize_for_tts("🔥🎉✨") == ""
    assert normalize_for_tts("▲△……！？") == ""


def test_ellipsis_and_whitespace_normalization() -> None:
    assert normalize_for_tts("……まだ、\n\n終わらない。") == "、まだ、 終わらない。"


def test_preserve_newlines_keeps_line_breaks_and_strips_multiline_code_block() -> None:
    raw = "一行目です\n\n```python\nprint('ignore')\n```\n二行目です  \t よろしく"
    assert normalize_for_tts(raw, preserve_newlines=True) == "一行目です\n二行目です よろしく"
