//! Shogi position evaluation: material, tapered Piece-Square Tables, king safety,
//! piece activity, and O(1) incremental material+PST tracking.

pub mod king_safety;
pub mod material;
pub mod pst;

use crate::board::Board;
use crate::eval::king_safety::evaluate_king_safety_and_activity;
use crate::eval::material::{
    EvalScore, board_material, board_phase_weight, hand_material, hand_phase_weight,
};
use crate::eval::pst::{flip_square, pst_value};
use crate::position::Position;
use crate::types::{Color, Hand, Piece, PieceType, Square};

/// Incrementally maintained Black-perspective material + PST score and game phase progress.
///
/// Updated in O(1) during `Position::make_move` and restored in O(1) during `Position::unmake_move`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct IncrementalEval {
    /// Sum of `(Black - White)` material and Piece-Square Table values (`mg`, `eg`).
    pub score: EvalScore,
    /// Accumulated game phase progression (sum of promoted board piece weights and hand piece weights).
    pub phase_progress: i32,
}

impl IncrementalEval {
    /// Computes the full `IncrementalEval` from scratch over all 81 squares and both hands.
    #[must_use]
    pub fn from_position(board: &Board, hands: [Hand; 2]) -> Self {
        let mut state = Self::default();
        for idx in 0..Square::COUNT {
            let sq = Square::from_index_unchecked(idx);
            if let Some(piece) = board.piece_at(sq) {
                state.on_put_piece(piece.color, piece.piece_type, sq);
            }
        }
        for color in Color::ALL {
            let hand = hands[color.index()];
            for pt in PieceType::HAND_TYPES {
                let cnt = hand.count(pt);
                for _ in 0..cnt {
                    state.on_add_hand(color, pt);
                }
            }
        }
        state
    }

    /// Updates state in O(1) when placing `(color, pt)` onto `sq`.
    #[inline]
    pub fn on_put_piece(&mut self, color: Color, pt: PieceType, sq: Square) {
        let delta = board_material(pt) + pst_value(color, pt, sq);
        match color {
            Color::Black => self.score += delta,
            Color::White => self.score -= delta,
        }
        self.phase_progress += board_phase_weight(pt);
    }

    /// Updates state in O(1) when removing `(color, pt)` from `sq`.
    #[inline]
    pub fn on_remove_piece(&mut self, color: Color, pt: PieceType, sq: Square) {
        let delta = board_material(pt) + pst_value(color, pt, sq);
        match color {
            Color::Black => self.score -= delta,
            Color::White => self.score += delta,
        }
        self.phase_progress -= board_phase_weight(pt);
    }

    /// Updates state in O(1) when adding one `pt` to `color`'s hand.
    #[inline]
    pub fn on_add_hand(&mut self, color: Color, pt: PieceType) {
        let delta = hand_material(pt);
        match color {
            Color::Black => self.score += delta,
            Color::White => self.score -= delta,
        }
        self.phase_progress += hand_phase_weight(pt);
    }

    /// Updates state in O(1) when removing one `pt` from `color`'s hand.
    #[inline]
    pub fn on_remove_hand(&mut self, color: Color, pt: PieceType) {
        let delta = hand_material(pt);
        match color {
            Color::Black => self.score -= delta,
            Color::White => self.score += delta,
        }
        self.phase_progress -= hand_phase_weight(pt);
    }
}

/// Evaluates `pos` from Black's perspective in centipawns (positive = Black advantage).
#[must_use]
pub fn evaluate_black(pos: &Position) -> i32 {
    debug_assert_eq!(
        pos.eval_state,
        IncrementalEval::from_position(&pos.board, pos.hands),
        "IncrementalEval diverged from full recomputation at SFEN {}",
        pos.to_sfen()
    );

    let dynamic = evaluate_king_safety_and_activity(&pos.board, pos.hands);
    let total = pos.eval_state.score + dynamic;
    total.taper(pos.eval_state.phase_progress)
}

/// Evaluates `pos` from the perspective of `pos.side_to_move` in centipawns
/// (positive = current side to move is better).
#[inline]
#[must_use]
pub fn evaluate(pos: &Position) -> i32 {
    let black_score = evaluate_black(pos);
    match pos.side_to_move {
        Color::Black => black_score,
        Color::White => -black_score,
    }
}

/// Returns a 180-degree rotated, color-swapped copy of `pos` with flipped side to move.
///
/// Useful for verifying strict Black/White evaluation symmetry:
/// `evaluate_black(&pos) == -evaluate_black(&flip_position(&pos))`
/// and `evaluate(&pos) == evaluate(&flip_position(&pos))`.
#[must_use]
pub fn flip_position(pos: &Position) -> Position {
    let mut board = Board::empty();
    for idx in 0..Square::COUNT {
        let sq = Square::from_index_unchecked(idx);
        if let Some(piece) = pos.board.piece_at(sq) {
            board.put_piece(
                flip_square(sq),
                Piece::new(piece.color.opponent(), piece.piece_type),
            );
        }
    }
    let hands = [
        pos.hands[Color::White.index()],
        pos.hands[Color::Black.index()],
    ];
    Position::from_parts(board, hands, pos.side_to_move.opponent(), pos.ply)
}
