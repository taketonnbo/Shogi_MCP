"""本将棋ルールエンジン（合法手生成・反則禁止・適用検証）."""

from __future__ import annotations

from collections.abc import Iterator

from shogi_mcp.domain.board import Board, Position
from shogi_mcp.domain.errors import IllegalMoveError
from shogi_mcp.domain.move import Move
from shogi_mcp.domain.types import Piece, PieceType, Square, Turn

# 金将・成歩・成香・成桂・成銀の動き（先手基準: rank が減る方向が前方）
_GOLD_DELTAS_SENTE: tuple[tuple[int, int], ...] = (
    (-1, -1),
    (0, -1),
    (1, -1),
    (-1, 0),
    (1, 0),
    (0, 1),
)
_SILVER_DELTAS_SENTE: tuple[tuple[int, int], ...] = (
    (-1, -1),
    (0, -1),
    (1, -1),
    (-1, 1),
    (1, 1),
)
_KING_DELTAS: tuple[tuple[int, int], ...] = (
    (-1, -1),
    (0, -1),
    (1, -1),
    (-1, 0),
    (1, 0),
    (-1, 1),
    (0, 1),
    (1, 1),
)
_BISHOP_DIRS: tuple[tuple[int, int], ...] = ((-1, -1), (1, -1), (-1, 1), (1, 1))
_ROOK_DIRS: tuple[tuple[int, int], ...] = ((0, -1), (0, 1), (-1, 0), (1, 0))


def _flip_deltas(deltas: tuple[tuple[int, int], ...], owner: Turn) -> tuple[tuple[int, int], ...]:
    if owner is Turn.SENTE:
        return deltas
    return tuple((df, -dr) for df, dr in deltas)


def _in_bounds(file: int, rank: int) -> bool:
    return 1 <= file <= 9 and 1 <= rank <= 9


def _iter_piece_targets(
    board: Board,
    from_sq: Square,
    piece: Piece,
    *,
    include_friendly_occupied: bool = False,
) -> Iterator[Square]:
    """指定マスにある駒の移動先・利きマスを列挙する."""
    owner = piece.owner
    pt = piece.piece_type
    forward = -1 if owner is Turn.SENTE else 1

    step_deltas: tuple[tuple[int, int], ...] = ()
    slide_dirs: tuple[tuple[int, int], ...] = ()

    if piece.promoted:
        if pt in (PieceType.PAWN, PieceType.LANCE, PieceType.KNIGHT, PieceType.SILVER):
            step_deltas = _flip_deltas(_GOLD_DELTAS_SENTE, owner)
        elif pt is PieceType.BISHOP:
            slide_dirs = _BISHOP_DIRS
            step_deltas = _ROOK_DIRS
        elif pt is PieceType.ROOK:
            slide_dirs = _ROOK_DIRS
            step_deltas = _BISHOP_DIRS
    else:
        if pt is PieceType.PAWN:
            step_deltas = ((0, forward),)
        elif pt is PieceType.LANCE:
            slide_dirs = ((0, forward),)
        elif pt is PieceType.KNIGHT:
            step_deltas = ((-1, 2 * forward), (1, 2 * forward))
        elif pt is PieceType.SILVER:
            step_deltas = _flip_deltas(_SILVER_DELTAS_SENTE, owner)
        elif pt is PieceType.GOLD:
            step_deltas = _flip_deltas(_GOLD_DELTAS_SENTE, owner)
        elif pt is PieceType.BISHOP:
            slide_dirs = _BISHOP_DIRS
        elif pt is PieceType.ROOK:
            slide_dirs = _ROOK_DIRS
        elif pt is PieceType.KING:
            step_deltas = _KING_DELTAS

    for df, dr in step_deltas:
        nf = from_sq.file + df
        nr = from_sq.rank + dr
        if _in_bounds(nf, nr):
            sq = Square(file=nf, rank=nr)
            occupant = board.get(sq)
            if occupant is None or include_friendly_occupied or occupant.owner is not owner:
                yield sq

    for df, dr in slide_dirs:
        nf = from_sq.file + df
        nr = from_sq.rank + dr
        while _in_bounds(nf, nr):
            sq = Square(file=nf, rank=nr)
            occupant = board.get(sq)
            if occupant is None:
                yield sq
            else:
                if include_friendly_occupied or occupant.owner is not owner:
                    yield sq
                break
            nf += df
            nr += dr


def is_square_attacked(board: Board, target: Square, by_turn: Turn) -> bool:
    """指定マスへ `by_turn` 側の駒が利いている場合 True を返す（自駒占有マス含む）."""
    for sq, piece in board.iter_pieces(by_turn):
        for reach in _iter_piece_targets(board, sq, piece, include_friendly_occupied=True):
            if reach == target:
                return True
    return False


def list_piece_attack_squares(
    board: Board,
    from_sq: Square,
    *,
    include_friendly_occupied: bool = True,
) -> tuple[Square, ...]:
    """指定マス `from_sq` にある駒の利きマス一覧を決定論的順序で返す（空きマス時は空タプル）.

    既定では自駒が占有しているマス（紐がついているマス）も含めて返却する。
    """
    piece = board.get(from_sq)
    if piece is None:
        return ()
    targets = list(
        _iter_piece_targets(
            board,
            from_sq,
            piece,
            include_friendly_occupied=include_friendly_occupied,
        )
    )
    targets.sort()
    return tuple(targets)


def list_attackers(board: Board, target: Square, by_turn: Turn) -> tuple[Square, ...]:
    """指定マスへ利いている `by_turn` 側の全駒位置を決定論的順序で返す（自駒占有マス含む）."""
    attackers: list[Square] = []
    for sq, piece in board.iter_pieces(by_turn):
        for reach in _iter_piece_targets(board, sq, piece, include_friendly_occupied=True):
            if reach == target:
                attackers.append(sq)
                break
    attackers.sort()
    return tuple(attackers)


def is_in_check(board: Board, owner: Turn) -> bool:
    """`owner` の玉に王手がかかっている場合 True を返す."""
    king_sq = board.find_king(owner)
    if king_sq is None:
        return False
    return is_square_attacked(board, king_sq, owner.opponent)


def _is_forced_promotion_rank(piece_type: PieceType, owner: Turn, rank: int) -> bool:
    """指定駒種が `rank` 段へ進んだ際に行き所がなくなる（強制成り／打ち禁止）かを判定する."""
    if piece_type in (PieceType.PAWN, PieceType.LANCE):
        return rank == (1 if owner is Turn.SENTE else 9)
    if piece_type is PieceType.KNIGHT:
        return rank <= 2 if owner is Turn.SENTE else rank >= 8
    return False


def _can_promote_move(piece: Piece, from_sq: Square, to_sq: Square) -> bool:
    """盤上移動で成りを選択可能かを判定する (CN-RULE-003)."""
    if piece.promoted or not piece.piece_type.can_promote:
        return False
    return from_sq.is_promotion_zone(piece.owner) or to_sq.is_promotion_zone(piece.owner)


def _has_unpromoted_pawn_on_file(board: Board, owner: Turn, file: int) -> bool:
    """指定筋に `owner` の未成の歩が存在する場合 True を返す (CN-RULE-006 二歩判定)."""
    for rank in range(1, 10):
        piece = board.get(Square(file=file, rank=rank))
        if (
            piece is not None
            and piece.owner is owner
            and piece.piece_type is PieceType.PAWN
            and not piece.promoted
        ):
            return True
    return False


def _apply_unchecked(position: Position, move: Move) -> Position:
    """前提検証済みの指し手を適用した新しい Position を返す（元局面は不変）."""
    turn = position.turn
    sente_hand = position.sente_captured
    gote_hand = position.gote_captured

    if move.drop_piece is not None:
        dropped = Piece(owner=turn, piece_type=move.drop_piece, promoted=False)
        next_board = position.board.with_piece(move.to_square, dropped)
        if turn is Turn.SENTE:
            sente_hand = sente_hand.remove(move.drop_piece)
        else:
            gote_hand = gote_hand.remove(move.drop_piece)
    else:
        assert move.from_square is not None
        moving = position.board.get(move.from_square)
        assert moving is not None
        captured = position.board.get(move.to_square)
        placed = moving.as_promoted() if move.promote else moving
        next_board = position.board.with_updates({move.from_square: None, move.to_square: placed})
        if captured is not None:
            # 捕獲した成駒は元の駒種へ戻して持ち駒へ加える (CN-RULE-002)
            if turn is Turn.SENTE:
                sente_hand = sente_hand.add(captured.piece_type)
            else:
                gote_hand = gote_hand.add(captured.piece_type)

    return Position(
        board=next_board,
        sente_captured=sente_hand,
        gote_captured=gote_hand,
        turn=turn.opponent,
        move_number=position.move_number + 1,
    )


def _is_pawn_drop_mate(position: Position, next_position: Position) -> bool:
    """持ち駒の歩打ち後の局面が打ち歩詰め (CN-RULE-007) に該当するか判定する."""
    defender = position.turn.opponent
    if not is_in_check(next_position.board, defender):
        return False
    return not _has_any_legal_move(next_position)


def _iter_legal_moves_raw(position: Position) -> Iterator[Move]:
    """現在局面における全合法手を列挙する（未ソート）."""
    turn = position.turn
    board = position.board

    # 1. 盤上の駒の移動
    for from_sq, piece in board.iter_pieces(turn):
        for to_sq in _iter_piece_targets(board, from_sq, piece):
            can_prom = _can_promote_move(piece, from_sq, to_sq)
            must_prom = (not piece.promoted) and _is_forced_promotion_rank(
                piece.piece_type, turn, to_sq.rank
            )

            candidates: list[bool] = []
            if not must_prom:
                candidates.append(False)
            if can_prom:
                candidates.append(True)

            # 移動による王手放置・自殺手は成り・不成で盤面上の障害物位置が変わらないため1回判定可能
            sample_move = Move(to_square=to_sq, from_square=from_sq, promote=candidates[0])
            sample_next = _apply_unchecked(position, sample_move)
            if is_in_check(sample_next.board, turn):
                continue

            for promote in candidates:
                yield Move(to_square=to_sq, from_square=from_sq, promote=promote)

    # 2. 持ち駒の打ち
    hand = position.captured_for(turn)
    available_types = tuple(hand.iter_available_types())
    if not available_types:
        return

    for idx in range(81):
        to_sq = Square.from_index(idx)
        if board.get(to_sq) is not None:
            continue
        for pt in available_types:
            if _is_forced_promotion_rank(pt, turn, to_sq.rank):
                continue
            if pt is PieceType.PAWN and _has_unpromoted_pawn_on_file(board, turn, to_sq.file):
                continue

            drop_move = Move(to_square=to_sq, drop_piece=pt)
            next_pos = _apply_unchecked(position, drop_move)
            if is_in_check(next_pos.board, turn):
                continue
            if pt is PieceType.PAWN and _is_pawn_drop_mate(position, next_pos):
                continue
            yield drop_move


def _has_any_legal_move(position: Position) -> bool:
    """合法手が 1 つ以上存在すれば True を返す（早期打ち切り）."""
    return next(_iter_legal_moves_raw(position), None) is not None


def generate_legal_moves(position: Position) -> tuple[Move, ...]:
    """現在局面における全合法手を USI 昇順の決定論的タプルで返す (CN-RULE-INV-003)."""
    moves = list(_iter_legal_moves_raw(position))
    moves.sort(key=lambda m: m.to_usi())
    return tuple(moves)


def validate_move(position: Position, move: Move) -> None:
    """指し手が現在局面で合法であるか検証し、非合法なら理由付き IllegalMoveError を送出する.

    `generate_legal_moves(position)` と 100% 一致する (CN-RULE-INV-001〜003)。
    """
    turn = position.turn
    board = position.board
    usi = move.to_usi()

    if move.drop_piece is not None:
        pt = move.drop_piece
        hand = position.captured_for(turn)
        if hand.count(pt) <= 0:
            raise IllegalMoveError(
                f"持ち駒に {pt.kanji()} ({pt.value}) がありません: {usi}",
                move_usi=usi,
                code="missing_captured_piece",
            )
        if board.get(move.to_square) is not None:
            raise IllegalMoveError(
                f"指定マス {move.to_square.to_usi()} にはすでに駒があるため打てません: {usi}",
                move_usi=usi,
                code="occupied_target",
            )
        if _is_forced_promotion_rank(pt, turn, move.to_square.rank):
            raise IllegalMoveError(
                f"{pt.kanji()} は行き所のない段 ({move.to_square.to_usi()}) へ打てません: {usi}",
                move_usi=usi,
                code="no_future_moves_drop",
            )
        if pt is PieceType.PAWN and _has_unpromoted_pawn_on_file(board, turn, move.to_square.file):
            raise IllegalMoveError(
                f"二歩の反則です（{move.to_square.file} 筋に自分の未成の歩が存在します）: {usi}",
                move_usi=usi,
                code="nifu",
            )
        next_pos = _apply_unchecked(position, move)
        if is_in_check(next_pos.board, turn):
            raise IllegalMoveError(
                f"自玉に王手がかかったままになるため指せません（王手放置）: {usi}",
                move_usi=usi,
                code="leaves_king_in_check",
            )
        if pt is PieceType.PAWN and _is_pawn_drop_mate(position, next_pos):
            raise IllegalMoveError(
                f"打ち歩詰めの反則です: {usi}",
                move_usi=usi,
                code="uchifuzume",
            )
        return

    # 盤上移動の検証
    assert move.from_square is not None
    piece = board.get(move.from_square)
    if piece is None:
        raise IllegalMoveError(
            f"移動元マス {move.from_square.to_usi()} に駒が存在しません: {usi}",
            move_usi=usi,
            code="no_piece",
        )
    if piece.owner is not turn:
        raise IllegalMoveError(
            f"相手の駒は動かせません（現在の手番: {turn.display_ja}）: {usi}",
            move_usi=usi,
            code="not_own_piece",
        )

    reachable = set(_iter_piece_targets(board, move.from_square, piece))
    if move.to_square not in reachable:
        raise IllegalMoveError(
            f"{piece.kanji} は {move.from_square.to_usi()} から "
            f"{move.to_square.to_usi()} へ移動できません: {usi}",
            move_usi=usi,
            code="invalid_piece_movement",
        )

    can_prom = _can_promote_move(piece, move.from_square, move.to_square)
    must_prom = (not piece.promoted) and _is_forced_promotion_rank(
        piece.piece_type, turn, move.to_square.rank
    )
    if move.promote and not can_prom:
        raise IllegalMoveError(
            f"この移動では成りを指定できません: {usi}",
            move_usi=usi,
            code="cannot_promote",
        )
    if (not move.promote) and must_prom:
        raise IllegalMoveError(
            f"行き所のない段へ進むため成りが必須です（強制成り違反）: {usi}",
            move_usi=usi,
            code="must_promote",
        )

    next_pos = _apply_unchecked(position, move)
    if is_in_check(next_pos.board, turn):
        raise IllegalMoveError(
            f"自玉に王手がかかる（または王手放置になる）ため指せません: {usi}",
            move_usi=usi,
            code="leaves_king_in_check",
        )


def apply_move(position: Position, move: Move) -> Position:
    """合法手を検証のうえ適用し、新しい局面を返す (CN-DOM-INV-002, CN-DOM-INV-003).

    非合法手の場合は `IllegalMoveError` を送出し、元局面は一切変更しない。
    """
    validate_move(position, move)
    return _apply_unchecked(position, move)


def is_checkmate(position: Position) -> bool:
    """現在手番側が詰み（合法手が 1 つも存在しない状態）であれば True を返す."""
    return not _has_any_legal_move(position)
