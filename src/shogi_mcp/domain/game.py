"""対局集約 (Game): 対局進行・参加者割当・千日手/詰み/投了の終局判定・巻き戻し・局面復元."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from shogi_mcp.domain.board import Position, RepetitionKey
from shogi_mcp.domain.errors import (
    GameAlreadyFinishedError,
    NotYourTurnError,
    UndoNotAllowedError,
)
from shogi_mcp.domain.move import Move
from shogi_mcp.domain.rules import apply_move, generate_legal_moves, is_checkmate, is_in_check
from shogi_mcp.domain.sfen import create_initial_position
from shogi_mcp.domain.types import GameEndReason, GameMode, GameResult, Participant, Turn


def reconstruct_position_at(
    move_history: Sequence[Move],
    move_index: int,
    *,
    initial_position: Position | None = None,
) -> Position:
    """初期局面から `move_index` 手目時点の局面を読み取り専用で決定論的に復元する.

    - `move_index == 0` のときは初期局面をそのまま返す。
    - `move_index` が範囲外 (`0 <= move_index <= len(move_history)`) なら `ValueError`。
    - 元の履歴や対局状態へ副作用を与えない純粋な読み取り専用操作
      (CN-COACH-009, CN-COACH-INV-007)。
    """
    if move_index < 0 or move_index > len(move_history):
        raise ValueError(
            f"move_index は 0〜{len(move_history)} の範囲である必要があります: {move_index}"
        )
    position = initial_position if initial_position is not None else create_initial_position()
    for move in move_history[:move_index]:
        position = apply_move(position, move)
    return position


@dataclass
class Game:
    """開始から終局までの一連の本将棋対局を表す集約ルート."""

    human_turn: Turn = Turn.SENTE
    position: Position = field(default_factory=create_initial_position)
    move_history: list[Move] = field(default_factory=list)
    result: GameResult | None = None
    mode: GameMode = GameMode.NORMAL
    _initial_position: Position = field(init=False, repr=False)
    _position_history: list[RepetitionKey] = field(default_factory=list, init=False, repr=False)
    _check_history: list[bool] = field(default_factory=list, init=False, repr=False)

    def __post_init__(self) -> None:
        self._initial_position = self.position
        self._position_history = [self.position.repetition_key()]
        self._check_history = [False]

    @classmethod
    def new_game(
        cls,
        human_turn: Turn = Turn.SENTE,
        *,
        mode: GameMode = GameMode.NORMAL,
    ) -> Game:
        """平手初期局面で新規対局を開始する (CN-RULE-001, CN-COACH-001)."""
        return cls(
            human_turn=human_turn,
            position=create_initial_position(),
            mode=mode,
        )

    @property
    def agent_turn(self) -> Turn:
        """AI エージェントに割り当てられた手番を返す."""
        return self.human_turn.opponent

    @property
    def current_participant(self) -> Participant:
        """現在手番を持つ参加者（人間またはエージェント）を返す."""
        return Participant.HUMAN if self.position.turn is self.human_turn else Participant.AGENT

    def turn_of(self, participant: Participant) -> Turn:
        """指定参加者の担当手番を返す."""
        return self.human_turn if participant is Participant.HUMAN else self.agent_turn

    def participant_of(self, turn: Turn) -> Participant:
        """指定手番を担当する参加者を返す."""
        return Participant.HUMAN if turn is self.human_turn else Participant.AGENT

    @property
    def is_finished(self) -> bool:
        """終局済みであれば True を返す."""
        return self.result is not None

    @property
    def last_move(self) -> Move | None:
        """直前の指し手を返す（初手前は None）."""
        return self.move_history[-1] if self.move_history else None

    def legal_moves(self) -> tuple[Move, ...]:
        """現在局面の全合法手を決定論的順序で返す（終局後は空タプル）."""
        if self.is_finished:
            return ()
        return generate_legal_moves(self.position)

    def make_move(self, move: Move, *, participant: Participant | None = None) -> Position:
        """指し手を検証・適用し、終局条件（詰み・千日手・連続王手の千日手）を即時判定する.

        - 終局後は `GameAlreadyFinishedError` で拒否し状態を不変に保つ。
        - 参加者指定時に手番不一致なら `NotYourTurnError` で拒否する。
        - 非合法手なら `IllegalMoveError` で拒否し、局面・手番・手数を一切変更しない。
        """
        if self.is_finished:
            raise GameAlreadyFinishedError()
        if participant is not None and participant is not self.current_participant:
            raise NotYourTurnError(
                f"現在は {self.current_participant.display_ja}"
                f"（{self.position.turn.display_ja}）の手番です。"
            )

        mover_turn = self.position.turn
        next_position = apply_move(self.position, move)

        # 状態更新（apply_move 通過後のため合法手保証済み）
        gave_check = is_in_check(next_position.board, mover_turn.opponent)
        self.position = next_position
        self.move_history.append(move)
        rep_key = next_position.repetition_key()
        self._position_history.append(rep_key)
        self._check_history.append(gave_check)

        # 終局判定 (CN-RULE-008): 1. 詰み（次手番に合法手 0 件）
        if is_checkmate(self.position):
            self.result = GameResult(winner=mover_turn, reason=GameEndReason.CHECKMATE)
            return self.position

        # 終局判定 (CN-RULE-008): 2. 同一局面 4 回出現（千日手 / 連続王手の千日手）
        occurrences = [i for i, k in enumerate(self._position_history) if k == rep_key]
        if len(occurrences) >= 4:
            self.result = self._resolve_repetition_result(
                occurrences[0], len(self._position_history) - 1
            )

        return self.position

    def _resolve_repetition_result(self, first_idx: int, current_idx: int) -> GameResult:
        """同一局面 4 回出現時の千日手／連続王手の千日手を判定する (CN-RULE-008).

        1 回目出現 (`first_idx`) から 4 回目出現 (`current_idx`) までの区間において、
        一方の側の全着手が相手玉への王手であった場合、その側の反則負け（連続王手の千日手）とする。
        """
        # 履歴インデックス i (> 0) は、その直前の手番が指した直後の局面を表す。
        # すなわち、i 時点で position_history[i][3] (次手番) の opponent が手 i を指した側である。
        sente_checks: list[bool] = []
        gote_checks: list[bool] = []
        for idx in range(first_idx + 1, current_idx + 1):
            next_turn = self._position_history[idx][3]
            mover = next_turn.opponent
            if mover is Turn.SENTE:
                sente_checks.append(self._check_history[idx])
            else:
                gote_checks.append(self._check_history[idx])

        sente_perpetual = bool(sente_checks) and all(sente_checks)
        gote_perpetual = bool(gote_checks) and all(gote_checks)
        if sente_perpetual and not gote_perpetual:
            return GameResult(winner=Turn.GOTE, reason=GameEndReason.PERPETUAL_CHECK)
        if gote_perpetual and not sente_perpetual:
            return GameResult(winner=Turn.SENTE, reason=GameEndReason.PERPETUAL_CHECK)
        return GameResult(winner=None, reason=GameEndReason.REPETITION)

    def resign(self, participant: Participant) -> GameResult:
        """指定参加者の投了を受け付け、相手側の勝ちとして終局を確定する (CN-RULE-008).

        終局後は `GameAlreadyFinishedError` で拒否し、既存の結果を改変しない (CN-RULE-INV-004)。
        """
        if self.is_finished:
            raise GameAlreadyFinishedError()
        resigner_turn = self.turn_of(participant)
        self.result = GameResult(
            winner=resigner_turn.opponent,
            reason=GameEndReason.RESIGNATION,
        )
        return self.result

    def reconstruct_position_at(self, move_index: int) -> Position:
        """初期局面から `move_index` 手目時点の局面を読み取り専用で復元する.

        終局後を含めどのタイミングでも利用でき、現在対局の状態を一切変更しない
        (CN-COACH-009, CN-COACH-INV-007)。
        """
        return reconstruct_position_at(
            self.move_history,
            move_index,
            initial_position=self._initial_position,
        )

    def can_undo_to_last_human_turn(self, human_turn: Turn | None = None) -> bool:
        """人間の直前手番へ巻き戻し可能な状態であれば True を返す."""
        if self.mode is not GameMode.COACHING or self.is_finished:
            return False
        target_turn = self.human_turn if human_turn is None else human_turn
        required_count = 2 if self.position.turn is target_turn else 1
        return len(self.move_history) >= required_count

    def undo_moves(self, count: int) -> Position:
        """コーチングモードの未終局対局で直近 `count` 手を巻き戻し、全内部履歴を再構築する.

        - 通常対局モードでは `UndoNotAllowedError` で拒否する (CN-COACH-INV-001)。
        - 終局済み対局では `GameAlreadyFinishedError` で拒否する (CN-DOM-INV-004, CN-COACH-007)。
        - `count <= 0` または履歴不足時は `UndoNotAllowedError` で拒否し状態を不変に保つ。
        - 巻き戻し成功時は初期局面から `move_history[:-count]` を再適用して、
          `position`・`_position_history`・`_check_history`・`result` の整合を 100% 保証する
          (CN-COACH-INV-002)。
        """
        if self.mode is not GameMode.COACHING:
            raise UndoNotAllowedError(
                "待った（巻き戻し）はコーチングモードでのみ利用できます。",
                code="undo_not_allowed_in_mode",
            )
        if self.is_finished:
            raise GameAlreadyFinishedError("終局済みの対局では待った（巻き戻し）を実行できません。")
        if count <= 0:
            raise UndoNotAllowedError(
                f"巻き戻し手数は 1 以上である必要があります: {count}",
                code="invalid_undo_count",
            )
        if count > len(self.move_history):
            raise UndoNotAllowedError(
                f"巻き戻し可能な履歴が不足しています"
                f"（要求: {count} 手, 現在: {len(self.move_history)} 手）。",
                code="insufficient_move_history",
            )

        target_moves = self.move_history[:-count]
        rebuilt_pos = self._initial_position
        rebuilt_pos_history: list[RepetitionKey] = [rebuilt_pos.repetition_key()]
        rebuilt_check_history: list[bool] = [False]

        for move in target_moves:
            mover_turn = rebuilt_pos.turn
            rebuilt_pos = apply_move(rebuilt_pos, move)
            rebuilt_pos_history.append(rebuilt_pos.repetition_key())
            rebuilt_check_history.append(is_in_check(rebuilt_pos.board, mover_turn.opponent))

        self.position = rebuilt_pos
        self.move_history = target_moves
        self._position_history = rebuilt_pos_history
        self._check_history = rebuilt_check_history
        self.result = None
        return self.position

    def undo_to_last_human_turn(self, human_turn: Turn | None = None) -> tuple[Position, int]:
        """人間の直前手番へ巻き戻し、`(復元後 Position, 巻き戻し手数)` を返す (CN-COACH-007).

        - 現在が人間手番のときは直前の相手手＋人間手の 2 手を戻す。
        - 現在が相手手番のときは直前の人間手の 1 手を戻す。
        - 巻き戻し可能な人間の直前手番がない場合は `UndoNotAllowedError` で拒否し状態不変。
        """
        if self.mode is not GameMode.COACHING:
            raise UndoNotAllowedError(
                "待った（巻き戻し）はコーチングモードでのみ利用できます。",
                code="undo_not_allowed_in_mode",
            )
        if self.is_finished:
            raise GameAlreadyFinishedError("終局済みの対局では待った（巻き戻し）を実行できません。")
        target_turn = self.human_turn if human_turn is None else human_turn
        required_count = 2 if self.position.turn is target_turn else 1
        if len(self.move_history) < required_count:
            raise UndoNotAllowedError(
                "巻き戻し可能な人間の直前手番が存在しません。",
                code="no_human_turn_to_undo",
            )
        position = self.undo_moves(required_count)
        return position, required_count
