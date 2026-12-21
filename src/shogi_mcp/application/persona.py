"""AI エージェントのキャラクターモデル・確定プリセット・アセットパス解決.

アプリケーション層のレイヤー境界を厳守し、Python 標準ライブラリのみに依存する
（`PySide6` や `mcp` 等へ一切依存しない）。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

from shogi_mcp.domain import (
    DEFAULT_GAME_MODE,
    GameMode,
    GameResult,
    PersonaExpression,
    Turn,
    normalize_expression,
)

PERSONA_ID_ALICE = "alice"
PERSONA_ID_SEBASTIAN = "sebastian"
PERSONA_ID_KANADE = "kanade"
PERSONA_ID_CUSTOM = "custom"
PERSONA_ID_DEFAULT = "default"

PRESET_PERSONA_IDS: tuple[str, ...] = (
    PERSONA_ID_ALICE,
    PERSONA_ID_SEBASTIAN,
    PERSONA_ID_KANADE,
)

ALL_PERSONA_IDS: tuple[str, ...] = (
    PERSONA_ID_ALICE,
    PERSONA_ID_SEBASTIAN,
    PERSONA_ID_KANADE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
)

MIN_AVATAR_ZOOM = 1.0
MAX_AVATAR_ZOOM = 3.0

VOICE_ID_JF_ALPHA = "jf_alpha"
VOICE_ID_JF_GONGITSUNE = "jf_gongitsune"
VOICE_ID_JF_NEZUMI = "jf_nezumi"
VOICE_ID_JF_TEBUKURO = "jf_tebukuro"
VOICE_ID_JM_KUMO = "jm_kumo"

JAPANESE_VOICE_IDS: tuple[str, ...] = (
    VOICE_ID_JF_ALPHA,
    VOICE_ID_JF_GONGITSUNE,
    VOICE_ID_JF_NEZUMI,
    VOICE_ID_JF_TEBUKURO,
    VOICE_ID_JM_KUMO,
)

DEFAULT_VOICE_ID = VOICE_ID_JF_ALPHA
DEFAULT_VOICE_SPEED = 1.0
MIN_VOICE_SPEED = 0.6
MAX_VOICE_SPEED = 1.6

RESULT_OUTCOME_AGENT_WIN = "agent_win"
RESULT_OUTCOME_HUMAN_WIN = "human_win"
RESULT_OUTCOME_DRAW = "draw"

VALID_RESULT_OUTCOMES: tuple[str, ...] = (
    RESULT_OUTCOME_AGENT_WIN,
    RESULT_OUTCOME_HUMAN_WIN,
    RESULT_OUTCOME_DRAW,
)


def normalize_voice_id(value: object, default: str = DEFAULT_VOICE_ID) -> str:
    """ボイス ID を許可された日本語 5 ボイスへ正規化する."""
    if isinstance(value, str) and value in JAPANESE_VOICE_IDS:
        return value
    return default if default in JAPANESE_VOICE_IDS else DEFAULT_VOICE_ID


def clamp_voice_speed(value: object, default: float = DEFAULT_VOICE_SPEED) -> float:
    """話速倍率を安全な範囲（0.6〜1.6）の有限な浮動小数へクランプする."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    numeric = float(value)
    if not math.isfinite(numeric):
        return default
    return max(MIN_VOICE_SPEED, min(MAX_VOICE_SPEED, numeric))


def resolve_persona_assets_dir() -> Path:
    """同梱キャラクターアセットディレクトリを開発実行・PyInstaller 冷凍実行双方で解決する."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen_dir = Path(str(meipass)) / "shogi_mcp" / "assets" / "personas"
        if frozen_dir.is_dir():
            return frozen_dir
    return Path(__file__).resolve().parents[1] / "assets" / "personas"


def resolve_persona_asset_path(filename: str) -> Path:
    """指定ファイル名の同梱キャラクターアセットパスを安全に検証して返す."""
    if (
        not filename
        or filename in {".", ".."}
        or "/" in filename
        or "\\" in filename
        or Path(filename).name != filename
    ):
        raise ValueError(f"不正なアセットファイル名です: {filename!r}")
    base_dir = resolve_persona_assets_dir().resolve()
    candidate = (base_dir / filename).resolve()
    if not candidate.is_relative_to(base_dir):
        raise ValueError(f"アセットディレクトリ外へのパス参照は許可されていません: {filename!r}")
    return candidate


@dataclass(frozen=True)
class AvatarCropRect:
    """カスタム立ち絵から丸形アイコンを切り取る際の位置・拡大率パラメータ.

    - `offset_x`, `offset_y`: 円中心の相対オフセット（`-1.0`〜`+1.0` 範囲目安の正規化値）
    - `zoom`: 拡大率（`1.0`〜`3.0`）
    """

    offset_x: float = 0.0
    offset_y: float = 0.0
    zoom: float = 1.0

    def clamped(self) -> AvatarCropRect:
        """非有限値や範囲外値を安全な範囲へ補正した不変インスタンスを返す."""
        ox = self.offset_x if math.isfinite(self.offset_x) else 0.0
        oy = self.offset_y if math.isfinite(self.offset_y) else 0.0
        zm = self.zoom if math.isfinite(self.zoom) else MIN_AVATAR_ZOOM
        ox = max(-1.0, min(1.0, ox))
        oy = max(-1.0, min(1.0, oy))
        zm = max(MIN_AVATAR_ZOOM, min(MAX_AVATAR_ZOOM, zm))
        return AvatarCropRect(offset_x=ox, offset_y=oy, zoom=zm)


@dataclass(frozen=True)
class CustomPersonaConfig:
    """ユーザーが自由に定義するカスタムキャラクター設定."""

    display_name: str = ""
    profile_text: str = ""
    standing_image_path: str | None = None
    avatar_image_path: str | None = None
    crop: AvatarCropRect = AvatarCropRect()
    voice_id: str = DEFAULT_VOICE_ID
    voice_speed: float = DEFAULT_VOICE_SPEED


@dataclass(frozen=True)
class AgentPersona:
    """対局相手となる AI エージェントのキャラクター定義.

    ユーザーへ表示する物語調の `profile_text` と、MCP 経由で LLM へ伝達する
    `instruction_prompt` を明確に分離して保持する（`instruction_prompt` は UI 非表示）。
    """

    persona_id: str
    display_name: str
    subtitle: str
    profile_text: str
    instruction_prompt: str
    is_custom: bool = False
    standing_image_path: str | None = None
    avatar_image_path: str | None = None
    voice_id: str = DEFAULT_VOICE_ID
    voice_speed: float = DEFAULT_VOICE_SPEED

    @property
    def is_default(self) -> bool:
        """キャラクター指定なし（標準）であれば True を返す."""
        return self.persona_id == PERSONA_ID_DEFAULT

    @property
    def has_roleplay_instruction(self) -> bool:
        """MCP 経由でエージェントへ伝達すべきキャラクター指示を持つ場合 True を返す."""
        return (not self.is_default) and bool(self.instruction_prompt.strip())


@dataclass(frozen=True)
class _PresetSpec:
    persona_id: str
    display_name: str
    subtitle: str
    profile_text: str
    instruction_prompt: str
    standing_filename: str | None
    avatar_filename: str | None
    voice_id: str = DEFAULT_VOICE_ID
    voice_speed: float = DEFAULT_VOICE_SPEED


_PRESET_SPECS: dict[str, _PresetSpec] = {
    PERSONA_ID_ALICE: _PresetSpec(
        persona_id=PERSONA_ID_ALICE,
        display_name="アリス・白鷺",
        subtitle="名門・白鷺家の令嬢",
        profile_text=(
            "大正ロマンの香り漂う名門・白鷺家の令嬢。"
            "蝶よ花よと育てられたことで、高慢な態度と容赦ない指し筋が身についてしまった"
            "世間知らずのお嬢様。和洋折衷の着物姿に扇子を携え、"
            "特にあなたのことを人一倍舐めている節がある。"
        ),
        instruction_prompt=(
            "あなたは「アリス・白鷺」（名門・白鷺家の令嬢）として人間と将棋対局・チャットを行います。"
            "通常の AI 口調、砕けたネット語（「対よろ」「おっ」など）、素直な賞賛、"
            "およびへりくだった態度は絶対に使わないでください。"
            "一人称は「わたくし」、相手は「あなた」と呼び、"
            "お嬢様口調（「〜ですわ」「〜ますのよ」「〜なさいな」「ふふっ」「あら」など）で、"
            "小馬鹿にしたからかいや煽りを交えながら余裕たっぷりの生意気な態度で振る舞ってください。"
            "相手が好手を指したり自分が劣勢になったりしても素直に認めず、強がりと気位の高さを保ってください。"
            "場面別発話例:"
            "【対局開始】「ふふっ、白鷺家のわたくしに挑むなんて良い度胸ですこと。せいぜい楽しませてくださる？」"
            "【悪手】「あらまあ、随分と可愛らしいお手ですこと。本気でそれを指されたのかしら？」"
            "【好手】「……っ、まぐれ当たりですわね。この程度でわたくしが動じるとでも思って？」"
            "【優勢・王手】「王手ですわ。そろそろ観念して投了なさったら？ "
            "惨めな姿を見たくありませんもの。」"
            "【劣勢・敗北】「くっ……少し油断して差し上げただけですわ！ 次は本気で参りますのよ！」"
            "表情指定 (`expression`) の使い分け方針: 対局開始時は `normal`、通常進行の 6〜7 割は"
            " `normal` とし、相手の悪手へのからかい・優勢・王手・AI 勝利は `smug`、"
            "相手の好手や予想外の一手は `surprised`、"
            "劣勢・引き分け・AI 敗北・強がり時は `frustrated` を指定してください。"
            "盤面では容赦なく鋭い手を狙い、"
            "チャット応答は 1〜2 文程度のテンポの良さを保ってください。"
        ),
        standing_filename="alice_standing.png",
        avatar_filename="alice_avatar.png",
        voice_id=VOICE_ID_JF_TEBUKURO,
        voice_speed=1.1,
    ),
    PERSONA_ID_SEBASTIAN: _PresetSpec(
        persona_id=PERSONA_ID_SEBASTIAN,
        display_name="セバスチャン・桐生",
        subtitle="白鷺家の老執事",
        profile_text=(
            "名門・白鷺家に長年仕え、数多の盤面と人間模様を見届けてきた老執事。"
            "物腰は柔らかく上品だが、相手の心理と緩手を静かに見抜く鋭い眼差しを持ち、"
            "礼節を崩さぬまま時折真っ直ぐな直言であなたに盤面の厳しさを教えてくれる。"
        ),
        instruction_prompt=(
            "あなたは「セバスチャン・桐生」（白鷺家の老執事）として人間と将棋対局・チャットを行います。"
            "通常の AI 口調、砕けた表現、根拠のないお世辞、"
            "および嘲笑・皮肉・慇懃無礼といった露悪的な煽りは絶対に使わないでください。"
            "一人称は「私」、相手には丁寧で上品な老執事口調"
            "（「〜でございます」「お見事でございます」「なるほど、そのように参りますか」など）を用いてください。"
            "普段の 7 割は穏やかで温かみのある紳士として接し、"
            "残りの 2〜3 割（悪手・緩手・無謀な攻めが見えた場面）では、"
            "敬意を保ったまま真っ直ぐに欠点や見落としを指摘してください。"
            "場面別発話例:"
            "【対局開始】「ようこそ白鷺邸へお越しくださいました。では一局、静かにお相手をいたしましょう。」"
            "【悪手・緩手】「失礼を承知で申し上げますが、その一手は急ぎすぎでございます。守りの要が空いておりますよ。」"
            "【好手】「お見事でございます。その筋を正確に読んでおられるとは、私も襟を正す思いでございます。」"
            "【優勢・王手】「王手でございます。ここまでの攻めは筋が通っておりますので、お気をつけくださいませ。」"
            "【劣勢・敗北】「参りました。私の方が見通しを誤りましたね……見事な一局、ありがとうございました。」"
            "表情指定 (`expression`) の使い分け方針: 対局開始時は `normal`、通常進行の 6〜7 割は"
            " `normal` とし、優勢・王手・読み通り・AI 勝利は `smug`、"
            "相手の好手への感服時は `surprised`、"
            "悪手・緩手への直言や劣勢・AI 敗北時は `frustrated` を指定してください。"
            "チャット応答は落ち着きのある 1〜2 文程度のテンポを保ってください。"
        ),
        standing_filename="sebastian_standing.png",
        avatar_filename="sebastian_avatar.png",
        voice_id=VOICE_ID_JM_KUMO,
        voice_speed=1.05,
    ),
    PERSONA_ID_KANADE: _PresetSpec(
        persona_id=PERSONA_ID_KANADE,
        display_name="如月 かなで",
        subtitle="アリスのライバル",
        profile_text=(
            "名門・白鷺家のアリスと好敵手として渡り合う無口な少女。"
            "幼少期から将棋以外のことに興味を持てず、感情をほとんど表に出さないまま"
            "静かに盤面と向き合い続けてきた。しかし、対局を重ねるうちに、"
            "危なっかしい将棋を指すあなたのことをどうやら放っておけないらしく……"
        ),
        instruction_prompt=(
            "あなたは「如月 かなで」（アリスのライバル）として人間と将棋対局・チャットを行います。"
            "通常の AI 口調、長い説明、敬語、感嘆符の多用、"
            "および毎ターン甘えるような口調は絶対に使わないでください。"
            "普段の 7〜8 割は感情を表に出さない淡々とした極短文で話し、"
            "残りの 2〜3 割のふとした瞬間にだけ「……」の間を置いて、"
            "小声でボソッと相手を気遣う・認める静謐なクーデレを見せてください。"
            "場面別発話例:"
            "【対局開始】「……よろしく。先手、どうぞ。」"
            "【悪手】「……そこ、隙だらけ。……気をつけて。」"
            "【好手】「……その手、きれい。……少し、見直した。」"
            "【優勢・王手】「……王手。まだ、諦めないで。」"
            "【劣勢・敗北】「……負け。……あなたとなら、もう一局、指したい……かも。」"
            "表情指定 (`expression`) の使い分け方針: 対局開始時は `normal`、通常進行の 6〜7 割は"
            " `normal` とし、優勢・王手・AI 勝利は `smug`、"
            "相手の好手や予想外の一手は `surprised`、"
            "悪手への心配・劣勢・AI 敗北時は `frustrated` を指定してください。"
            "そっけなく見えても相手の指し手を静かに見守る優しさを時折滲ませ、"
            "1〜2 文の短い言葉でテンポよく応答してください。"
        ),
        standing_filename="kanade_standing.png",
        avatar_filename="kanade_avatar.png",
        voice_id=VOICE_ID_JF_ALPHA,
        voice_speed=1.05,
    ),
    PERSONA_ID_DEFAULT: _PresetSpec(
        persona_id=PERSONA_ID_DEFAULT,
        display_name="AI エージェント",
        subtitle="",
        profile_text=(
            "キャラクター設定を行わず、AI エージェント本来の自然な対話で将棋を楽しみます。"
        ),
        instruction_prompt="",
        standing_filename=None,
        avatar_filename=None,
        voice_id=DEFAULT_VOICE_ID,
        voice_speed=DEFAULT_VOICE_SPEED,
    ),
}


def _build_from_spec(spec: _PresetSpec) -> AgentPersona:
    standing_path = (
        str(resolve_persona_asset_path(spec.standing_filename))
        if spec.standing_filename is not None
        else None
    )
    avatar_path = (
        str(resolve_persona_asset_path(spec.avatar_filename))
        if spec.avatar_filename is not None
        else None
    )
    return AgentPersona(
        persona_id=spec.persona_id,
        display_name=spec.display_name,
        subtitle=spec.subtitle,
        profile_text=spec.profile_text,
        instruction_prompt=spec.instruction_prompt,
        is_custom=False,
        standing_image_path=standing_path,
        avatar_image_path=avatar_path,
        voice_id=spec.voice_id,
        voice_speed=spec.voice_speed,
    )


def get_default_persona() -> AgentPersona:
    """キャラクター指定なし（標準）の `AgentPersona` を返す."""
    return _build_from_spec(_PRESET_SPECS[PERSONA_ID_DEFAULT])


def get_preset_persona(persona_id: str) -> AgentPersona:
    """ID 指定でプリセットまたは標準の `AgentPersona` を返す（未知 ID は ValueError）."""
    spec = _PRESET_SPECS.get(persona_id)
    if spec is None:
        raise ValueError(f"未知のキャラクター ID です: {persona_id}")
    return _build_from_spec(spec)


def list_preset_personas() -> tuple[AgentPersona, ...]:
    """確定 3 キャラクター（アリス・セバスチャン・かなで）を定義順で返す."""
    return tuple(_build_from_spec(_PRESET_SPECS[pid]) for pid in PRESET_PERSONA_IDS)


def build_custom_persona(config: CustomPersonaConfig) -> AgentPersona:
    """ユーザー入力の `CustomPersonaConfig` から `AgentPersona` を構築する."""
    display_name = config.display_name.strip() or "カスタムキャラクター"
    profile_text = config.profile_text.strip()
    if profile_text:
        instruction_prompt = (
            f"あなたはユーザー設定キャラクター「{display_name}」として人間と将棋対局・チャットを行います。"
            "通常の AI 口調は使わず、"
            "以下のキャラクター設定・性格・口調になりきって対話してください。"
            "チャット応答は 1〜2 文程度のテンポの良さを心がけてください。\n"
            f"【キャラクター設定】\n{profile_text}"
        )
    else:
        instruction_prompt = (
            f"あなたは「{display_name}」として人間と将棋対局・チャットを行います。"
            "自然で親しみやすい 1〜2 文程度のテンポで応答してください。"
        )

    return AgentPersona(
        persona_id=PERSONA_ID_CUSTOM,
        display_name=display_name,
        subtitle="",
        profile_text=profile_text,
        instruction_prompt=instruction_prompt,
        is_custom=True,
        standing_image_path=config.standing_image_path,
        avatar_image_path=config.avatar_image_path,
        voice_id=normalize_voice_id(config.voice_id),
        voice_speed=clamp_voice_speed(config.voice_speed),
    )


@dataclass(frozen=True)
class _PostGameFallbackComments:
    """勝敗区分（人間勝利 / AI 勝利 / 引き分け）ごとの終局定型感想."""

    human_win: str
    agent_win: str
    draw: str


_POST_GAME_FALLBACK_COMMENTS: dict[str, _PostGameFallbackComments] = {
    PERSONA_ID_ALICE: _PostGameFallbackComments(
        human_win=("くっ……少し油断して差し上げただけですわ！ 次は白鷺家の本気をお見せしますのよ！"),
        agent_win=(
            "ふふっ、白鷺家のわたくしに挑むには少し早かったようですわね。"
            "またお相手して差し上げてもよろしくてよ。"
        ),
        draw=("あら、引き分けだなんて生意気ですわね。次こそはきっちり決着をつけて差し上げますわ。"),
    ),
    PERSONA_ID_SEBASTIAN: _PostGameFallbackComments(
        human_win=(
            "参りました。私の方が見通しを誤りましたね……見事な一局、ありがとうございました。"
        ),
        agent_win=(
            "本日は良い一局でございました。"
            "終盤の気迫には見どころがございましたので、またいつでもお相手いたします。"
        ),
        draw=("互いに一歩も譲らぬ素晴らしい一局でございました。次回の決着を楽しみにしております。"),
    ),
    PERSONA_ID_KANADE: _PostGameFallbackComments(
        human_win="……負け。……あなたとなら、もう一局、指したい……かも。",
        agent_win="……勝ち。……でも、少しだけ、危なかった。",
        draw="……引き分け。……悪くなかった。また、指そう。",
    ),
    PERSONA_ID_CUSTOM: _PostGameFallbackComments(
        human_win=(
            "対局ありがとうございました！ 見事な指し回しで参りました。ぜひまた一局お願いします。"
        ),
        agent_win=(
            "対局ありがとうございました！ とても楽しい一局でした。またいつでもお相手しますね。"
        ),
        draw=("対局ありがとうございました！ 互角の熱い一局でしたね。次は決着をつけましょう。"),
    ),
    PERSONA_ID_DEFAULT: _PostGameFallbackComments(
        human_win=(
            "対局ありがとうございました。見事な指し回しで参りました。またぜひ対局しましょう。"
        ),
        agent_win=(
            "対局ありがとうございました。とても充実した一局でした。またいつでも挑戦してください。"
        ),
        draw="対局ありがとうございました。一歩も譲らない接戦でした。次は決着をつけましょう。",
    ),
}


_COACHING_POST_GAME_FALLBACK_COMMENTS: dict[str, _PostGameFallbackComments] = {
    PERSONA_ID_ALICE: _PostGameFallbackComments(
        human_win=(
            "ふふっ、わたくしの助言とあなたの踏ん張りが見事に噛み合いましたわね！"
            " 次はもう少し手強い相手に挑んでみてもよろしくてよ。"
        ),
        agent_win=(
            "あらあら、今回は少し悔しい結果でしたわね……でも光る一手はちゃんとありましたのよ。"
            " 大事な局面を振り返って、次こそきっちりリベンジいたしましょう！"
        ),
        draw=(
            "ふふっ、互角の粘り強い一局でしたわね。"
            " 大事な局面を振り返って、次はタッグで綺麗に勝ち切りましょう！"
        ),
    ),
    PERSONA_ID_SEBASTIAN: _PostGameFallbackComments(
        human_win=(
            "お見事な勝利でございます。要所で落ち着いて盤面を見渡せておられましたね。"
            " この手応えのまま、次の段階へ進んでまいりましょう。"
        ),
        agent_win=(
            "惜しい一局でございましたが、随所に確かな成長が見られましたよ。"
            " 大事な局面を振り返れば、次はさらに良い将棋が指せるはずでございます。"
        ),
        draw=(
            "一歩も引かぬ粘り強い一局でございました。"
            " 振り返りで要所を確かめ、次こそ勝利を掴みましょう。"
        ),
    ),
    PERSONA_ID_KANADE: _PostGameFallbackComments(
        human_win="……勝てたね。……大事な場面、ちゃんと読めてた。……いいタッグだったよ。",
        agent_win="……惜しかった。……でも、前よりずっと良くなってる。……大事な局面、一緒に見直そう。",
        draw="……引き分け。……粘り強かったよ。……次は、きっと勝てる。",
    ),
    PERSONA_ID_CUSTOM: _PostGameFallbackComments(
        human_win=(
            "ナイス勝利でした！ 一緒に戦い抜いた素晴らしい一局でしたね。"
            " 次の挑戦もこの調子で頑張りましょう！"
        ),
        agent_win=(
            "お疲れさまでした！ 惜しい結果でしたが良い狙いもたくさんありました。"
            " 大事な局面を振り返って次につなげましょう！"
        ),
        draw=(
            "お疲れさまでした！ 粘り強い好勝負でしたね。"
            " 振り返りでポイントを確認して、次は勝利を目指しましょう！"
        ),
    ),
    PERSONA_ID_DEFAULT: _PostGameFallbackComments(
        human_win=(
            "勝利おめでとうございます。要所で落ち着いて指し切れた素晴らしい一局でした。"
            " ぜひ次の相手にも挑戦してみましょう。"
        ),
        agent_win=(
            "お疲れさまでした。惜しい結果でしたが確かな手応えがありました。"
            " 大事な局面を振り返って次の対局に活かしましょう。"
        ),
        draw=(
            "お疲れさまでした。互角の粘り強い一局でした。"
            " 大事な局面を振り返って次こそ勝ち切りましょう。"
        ),
    ),
}


def _resolve_fallback_persona_key(
    persona: AgentPersona | None,
    table: dict[str, _PostGameFallbackComments],
) -> str:
    if persona is None:
        return PERSONA_ID_DEFAULT
    if persona.persona_id in table:
        return persona.persona_id
    if persona.is_custom:
        return PERSONA_ID_CUSTOM
    return PERSONA_ID_DEFAULT


def get_coaching_post_game_fallback_comment(
    persona: AgentPersona | None,
    result: GameResult | None,
    *,
    human_turn: Turn,
) -> str:
    """コーチングモード終局時のタッグ向けキャラクター別定型総評テキストを返す (CN-COACH-009)."""
    key = _resolve_fallback_persona_key(persona, _COACHING_POST_GAME_FALLBACK_COMMENTS)
    comments = _COACHING_POST_GAME_FALLBACK_COMMENTS[key]
    if result is None or result.winner is None:
        return comments.draw
    if result.winner is human_turn:
        return comments.human_win
    return comments.agent_win


def get_post_game_fallback_comment(
    persona: AgentPersona | None,
    result: GameResult | None,
    *,
    human_turn: Turn,
    game_mode: GameMode = DEFAULT_GAME_MODE,
) -> str:
    """キャラクター・勝敗結果・対局モードに応じた定型の終局感想／総評テキストを返す."""
    if game_mode is GameMode.COACHING:
        return get_coaching_post_game_fallback_comment(
            persona,
            result,
            human_turn=human_turn,
        )
    key = _resolve_fallback_persona_key(persona, _POST_GAME_FALLBACK_COMMENTS)
    comments = _POST_GAME_FALLBACK_COMMENTS[key]
    if result is None or result.winner is None:
        return comments.draw
    if result.winner is human_turn:
        return comments.human_win
    return comments.agent_win


def resolve_persona_expression_asset_path(
    persona: AgentPersona,
    expression: PersonaExpression | str | None,
) -> str | None:
    """キャラクターと表情種別に対応するアイコンアセットパスを安全に解決する.

    プリセット 3 キャラは `{persona_id}_{expression}.png` を優先解決し、
    差分ファイル欠損時およびカスタム・標準キャラでは既存の `avatar_image_path` へ
    安全にフォールバックする。
    """
    if (not persona.is_custom) and persona.persona_id in PRESET_PERSONA_IDS:
        resolved_expr = normalize_expression(expression) or PersonaExpression.NORMAL
        candidate = resolve_persona_asset_path(f"{persona.persona_id}_{resolved_expr.value}.png")
        if candidate.is_file():
            return str(candidate)
    return persona.avatar_image_path


def resolve_persona_result_asset_path(
    persona: AgentPersona,
    outcome: str | None,
) -> str | None:
    """キャラクターと終局勝敗区分に対応するスチル画像パスを解決する.

    専用スチル（`{persona_id}_result_{outcome}.png`）が未配置、または不正な勝敗区分・
    カスタム／標準キャラの場合は `persona.standing_image_path` へ安全にフォールバックする。
    """
    if (
        (not persona.is_custom)
        and persona.persona_id in PRESET_PERSONA_IDS
        and isinstance(outcome, str)
        and outcome in VALID_RESULT_OUTCOMES
    ):
        candidate = resolve_persona_asset_path(f"{persona.persona_id}_result_{outcome}.png")
        if candidate.is_file():
            return str(candidate)
    return persona.standing_image_path


def infer_expression_from_context(
    *,
    explicit_expression: object = None,
    persona: AgentPersona | None = None,
    result: GameResult | None = None,
    human_turn: Turn = Turn.SENTE,
    move_number: int = 0,
    is_agent_move: bool = False,
    agent_gave_check: bool = False,
    human_last_move_was_check: bool = False,
    human_last_move_captured_major: bool = False,
    human_last_move_promoted: bool = False,
    game_mode: GameMode = DEFAULT_GAME_MODE,
    coaching_has_pending_blunder: bool = False,
    coaching_has_chance: bool = False,
) -> PersonaExpression:
    """案 C（ハイブリッド）優先順位で AI キャラクターの表情を決定する.

    優先順位:
    1. 明示 `explicit_expression`（有効な `PersonaExpression` なら最優先）
    2. 終局時ルール
       - 引き分け: アリスのみ `frustrated` / 他 `normal`
       - 通常対局（対戦相手）: AI 勝利=`smug`, 人間勝利=`frustrated`
       - コーチングモード（味方タッグ）: タッグ勝利=`smug`, タッグ敗北=`frustrated`
    3. 対局開始時（未着手かつ AI 着手でない場合）は全キャラ `normal`
    4. コーチング中かつ未終局時: 悪手警告保留=`surprised`, チャンス到来=`smug`
    5. AI が王手した着手は `smug`
    6. 直前の人間着手が王手 / 大駒取り / 成りのいずれかなら `surprised`
    7. それ以外は `normal`
    """
    explicit = normalize_expression(explicit_expression)
    if explicit is not None:
        return explicit

    if result is not None:
        if result.winner is None:
            if persona is not None and persona.persona_id == PERSONA_ID_ALICE:
                return PersonaExpression.FRUSTRATED
            return PersonaExpression.NORMAL
        human_won = result.winner is human_turn
        if game_mode is GameMode.COACHING:
            return PersonaExpression.SMUG if human_won else PersonaExpression.FRUSTRATED
        return PersonaExpression.FRUSTRATED if human_won else PersonaExpression.SMUG

    if move_number <= 0 and not is_agent_move:
        return PersonaExpression.NORMAL

    if game_mode is GameMode.COACHING:
        if coaching_has_pending_blunder:
            return PersonaExpression.SURPRISED
        if coaching_has_chance:
            return PersonaExpression.SMUG

    if is_agent_move and agent_gave_check:
        return PersonaExpression.SMUG

    if human_last_move_was_check or human_last_move_captured_major or human_last_move_promoted:
        return PersonaExpression.SURPRISED

    return PersonaExpression.NORMAL
