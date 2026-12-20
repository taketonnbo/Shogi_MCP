"""内蔵 TTS 向け将棋表記・用語読み補正および Markdown/記号正規化フィルタ.

Python 標準ライブラリのみに依存し、外部ネットワークや Qt を一切利用しない。
"""

from __future__ import annotations

import re

# 全角数字 → 半角数字
_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

# 漢数字（段）→ 半角数字（指し手表記内でのみ使用）
_KANJI_RANK_TO_DIGIT: dict[str, str] = {
    "一": "1",
    "二": "2",
    "三": "3",
    "四": "4",
    "五": "5",
    "六": "6",
    "七": "7",
    "八": "8",
    "九": "9",
}

# 筋・段の自然な読み上げ（棋譜読み上げ慣例に合わせる）
_DIGIT_READING: dict[str, str] = {
    "1": "いち",
    "2": "にー",
    "3": "さん",
    "4": "よん",
    "5": "ごー",
    "6": "ろく",
    "7": "なな",
    "8": "はち",
    "9": "きゅう",
}

# 指し手表記内の駒名読み
_MOVE_PIECE_READING: dict[str, str] = {
    "成銀": "なりぎん",
    "成桂": "なりけい",
    "成香": "なりきょう",
    "龍": "りゅう",
    "竜": "りゅう",
    "王": "おう",
    "玉": "ぎょく",
    "飛": "ひしゃ",
    "角": "かく",
    "馬": "うま",
    "金": "きん",
    "銀": "ぎん",
    "桂": "けい",
    "香": "きょう",
    "歩": "ふ",
    "と": "と",
}

# 指し手末尾の修飾語
_MOVE_SUFFIX_READING: dict[str, str] = {
    "不成": "ならず",
    "成": "なり",
    "打": "うち",
    "右": "みぎ",
    "左": "ひだり",
    "上": "あがる",
    "引": "ひく",
    "寄": "よる",
    "直": "すぐ",
}

# URL・Markdown・絵文字正規化パターン
_MD_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MD_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_BLOCKQUOTE_RE = re.compile(r"^\s{0,3}>\s?", re.MULTILINE)
_MD_LIST_MARKER_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+", re.MULTILINE)
_MD_EMPHASIS_RE = re.compile(r"(\*{1,3}|_{1,3}|~~)")

# 一般絵文字・記号・異体字セレクタ・ゼロ幅接合子
_EMOJI_AND_SYMBOL_RE = re.compile(
    "["
    "\u200d"  # ZWJ
    "\ufe0e\ufe0f"  # Variation selectors
    "\u2190-\u21ff"  # Arrows
    "\u2300-\u23ff"  # Misc technical
    "\u25a0-\u25ff"  # Geometric shapes (※▲△は前段で指し手処理後に除去)
    "\u2600-\u26ff"  # Misc symbols (☗☖含む)
    "\u2700-\u27bf"  # Dingbats
    "\u2900-\u297f"  # Supplemental arrows
    "\u2b00-\u2bff"  # Misc symbols and arrows
    "\U0001f000-\U0001ffff"  # Emoji blocks
    "]+"
)

# 指し手表記パターン:
# 例: ▲７六歩, △２二角成, 7六歩打, ▲同　銀, ▲2二角成(8八), △5五歩打, ▲5八金左
_MOVE_PATTERN = re.compile(
    r"(?:[▲△☗☖]\s*)?"
    r"(?P<coord>(?:同[\s　]*)|(?:[1-9１-９][1-9１-９一二三四五六七八九]))"
    r"(?P<piece>成銀|成桂|成香|龍|竜|王|玉|飛|角|馬|金|銀|桂|香|歩|と)"
    r"(?P<mod1>右|左|上|引|寄|直)?"
    r"(?P<mod2>不成|成|打)?"
    r"(?:\s*[（(][1-9１-９][1-9１-９一二三四五六七八九][）)])?"
)

# 文中の将棋専門用語（最長一致で置換）
_SHOGI_TERM_READINGS: tuple[tuple[str, str], ...] = (
    ("連続王手の千日手", "れんぞくおうてのせんにちて"),
    ("一手損角換わり", "いってぞんかくがわり"),
    ("相振り飛車", "あいふりびしゃ"),
    ("向かい飛車", "むかいびしゃ"),
    ("四間飛車", "しけんびしゃ"),
    ("三間飛車", "さんけんびしゃ"),
    ("振り飛車", "ふりびしゃ"),
    ("中飛車", "なかびしゃ"),
    ("居飛車", "いびしゃ"),
    ("角換わり", "かくがわり"),
    ("横歩取り", "よこふどり"),
    ("美濃囲い", "みのがこい"),
    ("千日手", "せんにちて"),
    ("持将棋", "じしょうぎ"),
    ("持ち駒", "もちごま"),
    ("詰めろ", "つめろ"),
    ("香車", "きょうしゃ"),
    ("桂馬", "けいま"),
    ("飛車", "ひしゃ"),
    ("角行", "かくぎょう"),
    ("歩兵", "ふひょう"),
    ("龍王", "りゅうおう"),
    ("竜王", "りゅうおう"),
    ("龍馬", "りゅうま"),
    ("竜馬", "りゅうま"),
    ("玉将", "ぎょくしょう"),
    ("王将", "おうしょう"),
    ("金将", "きんしょう"),
    ("銀将", "ぎんしょう"),
    ("成銀", "なりぎん"),
    ("成桂", "なりけい"),
    ("成香", "なりきょう"),
    ("と金", "ときん"),
    ("王手", "おうて"),
    ("詰み", "つみ"),
    ("必至", "ひっし"),
    ("投了", "とうりょう"),
    ("先手", "せんて"),
    ("後手", "ごて"),
    ("上手", "うわて"),
    ("下手", "したて"),
    ("大駒", "おおごま"),
    ("小駒", "こごま"),
    ("手番", "てばん"),
    ("悪手", "あくしゅ"),
    ("好手", "こうしゅ"),
    ("妙手", "みょうしゅ"),
    ("定跡", "じょうせき"),
    ("序盤", "じょばん"),
    ("中盤", "ちゅうばん"),
    ("終盤", "しゅうばん"),
    ("駒損", "こまぞん"),
    ("駒得", "こまどく"),
    ("合駒", "あいごま"),
    ("筋違い", "すじちがい"),
    ("矢倉", "やぐら"),
    ("穴熊", "あなぐま"),
)

_SHOGI_TERMS_RE = re.compile("|".join(re.escape(term) for term, _ in _SHOGI_TERM_READINGS))
_SHOGI_TERMS_DICT = dict(_SHOGI_TERM_READINGS)

# 単独の「銀」（銀行・銀河・銀貨・銀色・銀座・水銀等の一般語を誤置換しない）
_STANDALONE_GIN_RE = re.compile(r"(?<![水白金黄])銀(?![行貨河色座メ細工箔杏髪])")

# 残った先後手記号・空白正規化
_TURN_SYMBOLS_RE = re.compile(r"[▲△☗☖]+")
_MULTI_SPACE_RE = re.compile(r"[\s　]+")
_INLINE_SPACE_RE = re.compile(r"[^\S\n]+")
_MULTI_NEWLINE_RE = re.compile(r"\n+")
_SPACE_AROUND_NEWLINE_RE = re.compile(r" *\n *")
_ELLIPSIS_RE = re.compile(r"(?:…{2,}|\.{3,})")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([、。！？,.\!\?])")
_INLINE_SPACE_BEFORE_PUNCT_RE = re.compile(r"[^\S\n]+([、。！？,.\!\?])")


def _replace_move_match(match: re.Match[str]) -> str:
    coord_raw = match.group("coord").strip()
    if coord_raw.startswith("同"):
        coord_reading = "どう"
    else:
        normalized = coord_raw.translate(_FULLWIDTH_DIGITS)
        file_ch = normalized[0]
        rank_ch = _KANJI_RANK_TO_DIGIT.get(normalized[1], normalized[1])
        coord_reading = _DIGIT_READING.get(file_ch, file_ch) + _DIGIT_READING.get(rank_ch, rank_ch)

    piece_reading = _MOVE_PIECE_READING.get(match.group("piece"), match.group("piece"))
    mod1 = match.group("mod1") or ""
    mod2 = match.group("mod2") or ""
    suffix_reading = _MOVE_SUFFIX_READING.get(mod1, "") + _MOVE_SUFFIX_READING.get(mod2, "")
    return f"{coord_reading}{piece_reading}{suffix_reading}"


def normalize_for_tts(text: str, *, preserve_newlines: bool = False) -> str:
    """発話テキストを内蔵 TTS 向けに正規化・読み補正する.

    - URL・Markdown 装飾・コードブロック・絵文字・不要記号を除去する
    - 指し手表記（例: `▲７六歩` → `ななろくふ`, `△２二角成` → `にーにーかくなり`）を変換する
    - 将棋専門用語（`香車`, `桂馬`, `銀`, `王手`, `詰み`, `投了`, `千日手` 等）を補正する
    - `preserve_newlines=True` 指定時は行区切り `\\n` を保持し、後段の文境界分割へ引き渡す
    """
    if not text:
        return ""

    s = text.replace("\r\n", "\n").replace("\r", "\n")

    # 1. Markdown コードブロック・画像・リンク・URL を先に除去／展開
    s = _MD_CODE_BLOCK_RE.sub(" ", s)
    s = _MD_IMAGE_RE.sub(" ", s)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _URL_RE.sub(" ", s)
    s = _MD_INLINE_CODE_RE.sub(r"\1", s)
    s = _MD_HEADING_RE.sub("", s)
    s = _MD_BLOCKQUOTE_RE.sub("", s)
    s = _MD_LIST_MARKER_RE.sub("", s)
    s = _MD_EMPHASIS_RE.sub("", s)

    # 2. 指し手表記を先にかな読みへ変換（座標括弧 `(7七)` もここで吸収）
    s = _MOVE_PATTERN.sub(_replace_move_match, s)

    # 3. 将棋専門用語・単独「銀」の読み補正
    s = _SHOGI_TERMS_RE.sub(lambda m: _SHOGI_TERMS_DICT[m.group(0)], s)
    s = _STANDALONE_GIN_RE.sub("ぎん", s)

    # 4. 残った記号・絵文字・空白を正規化
    s = _TURN_SYMBOLS_RE.sub("", s)
    s = _EMOJI_AND_SYMBOL_RE.sub(" ", s)
    s = _ELLIPSIS_RE.sub("、", s)
    if preserve_newlines:
        s = _INLINE_SPACE_RE.sub(" ", s)
        s = _INLINE_SPACE_BEFORE_PUNCT_RE.sub(r"\1", s)
        s = _SPACE_AROUND_NEWLINE_RE.sub("\n", s)
        s = _MULTI_NEWLINE_RE.sub("\n", s)
    else:
        s = _MULTI_SPACE_RE.sub(" ", s)
        s = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", s)
    s = s.strip()

    # 句読点や記号しか残っていない場合は発話なしとして空文字を返す
    if not re.search(r"[0-9A-Za-zぁ-んァ-ヶ一-龯々ー]", s):
        return ""
    return s
