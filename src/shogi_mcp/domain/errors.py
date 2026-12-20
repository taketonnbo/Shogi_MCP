"""将棋ドメイン層の例外定義."""

from __future__ import annotations


class ShogiError(Exception):
    """Shogi_MCP ドメイン層の基底例外."""

    def __init__(self, message: str, *, code: str = "shogi_error") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class IllegalMoveError(ShogiError):
    """非合法手が指定されたときに送出される例外 (CN-RULE-INV-001, CN-RULE-INV-002)."""

    def __init__(
        self,
        message: str,
        *,
        move_usi: str | None = None,
        code: str = "illegal_move",
    ) -> None:
        super().__init__(message, code=code)
        self.move_usi = move_usi


class NotYourTurnError(ShogiError):
    """手番でない参加者が着手を試みたときの例外 (CN-MCP-INV-002)."""

    def __init__(self, message: str = "現在の手番ではありません。") -> None:
        super().__init__(message, code="not_your_turn")


class GameAlreadyFinishedError(ShogiError):
    """終局済み対局へ着手・投了を試みたときの例外 (CN-DOM-INV-004, CN-RULE-INV-004)."""

    def __init__(self, message: str = "対局はすでに終局しています。") -> None:
        super().__init__(message, code="game_already_finished")


class GameInProgressError(ShogiError):
    """進行中の対局を明示確認なしでリセットしようとしたときの例外 (CN-APP-INV-003)."""

    def __init__(
        self,
        message: str = "進行中の対局があります。明示的な確認なしに対局をリセットできません。",
    ) -> None:
        super().__init__(message, code="game_in_progress")


class InvalidSfenError(ShogiError):
    """SFEN 文字列の書式または内容が不正なときの例外 (CN-RULE-009)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="invalid_sfen")


class InvalidUsiError(IllegalMoveError):
    """USI 指し手文字列の書式が不正なときの例外 (CN-RULE-009)."""

    def __init__(self, message: str, *, move_usi: str | None = None) -> None:
        super().__init__(message, move_usi=move_usi, code="invalid_usi")


class PieceConservationError(ShogiError):
    """本将棋 40 枚保存不変条件に違反したときの例外 (CN-DOM-INV-001)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="piece_conservation_violation")


class UndoNotAllowedError(ShogiError):
    """待った（局面巻き戻し）が許可されない状態・条件で要求されたときの例外.

    (CN-COACH-007, CN-COACH-INV-001)
    """

    def __init__(
        self,
        message: str = "現在の状態では待った（巻き戻し）を実行できません。",
        *,
        code: str = "undo_not_allowed",
    ) -> None:
        super().__init__(message, code=code)
