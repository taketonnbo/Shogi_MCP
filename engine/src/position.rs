//! Game position state with O(1) make/unmake, incremental Zobrist hashing, and repetition detection.

use crate::board::Board;
use crate::eval::IncrementalEval;
use crate::types::{Color, Hand, Move, Piece, PieceType, Square};
use crate::zobrist::zobrist;

/// Entry stored in the position history stack for repetition / perpetual-check detection.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct HistoryEntry {
    /// Position Zobrist hash at this ply.
    pub hash: u64,
    /// Whether the side to move at this ply was in check.
    pub in_check: bool,
}

/// Result of checking fourfold repetition (千日手) at the current position.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RepetitionStatus {
    /// Fewer than 4 occurrences of the current position.
    None,
    /// Fourfold repetition draw (通常の千日手).
    Draw,
    /// Current side to move gave perpetual check and loses (連続王手の千日手：手番側負け).
    PerpetualCheckLose,
    /// Opponent gave perpetual check and loses (連続王手の千日手：相手側負け).
    PerpetualCheckWin,
}

/// Saved state required to undo a single move in O(1) time.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct UndoInfo {
    /// Previous Zobrist hash before `make_move`.
    pub prev_hash: u64,
    /// Previous incremental material+PST evaluation state before `make_move`.
    pub prev_eval: IncrementalEval,
    /// Piece captured on `to_sq`, if any.
    pub captured: Option<Piece>,
}

/// Complete mutable Shogi position for search and move generation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Position {
    /// Board pieces and bitboards.
    pub board: Board,
    /// Captured pieces held in hand (`[Black, White]`).
    pub hands: [Hand; 2],
    /// Side to move.
    pub side_to_move: Color,
    /// Move number (0 for initial position before 1st ply, matching Python domain `move_number`).
    pub ply: u32,
    /// Current 64-bit Zobrist hash maintained incrementally.
    pub hash: u64,
    /// Incrementally maintained Black-perspective material + PST score and phase progress.
    pub eval_state: IncrementalEval,
    /// History of `(hash, in_check)` including the current position as the last element.
    pub history: Vec<HistoryEntry>,
}

impl Position {
    /// Constructs a `Position` from its raw components and computes the initial Zobrist hash.
    #[must_use]
    pub fn from_parts(board: Board, hands: [Hand; 2], side_to_move: Color, ply: u32) -> Self {
        let eval_state = IncrementalEval::from_position(&board, hands);
        let mut pos = Self {
            board,
            hands,
            side_to_move,
            ply,
            hash: 0,
            eval_state,
            history: Vec::with_capacity(256),
        };
        pos.hash = pos.compute_hash();
        let in_check = pos.board.is_in_check(pos.side_to_move);
        pos.history.push(HistoryEntry {
            hash: pos.hash,
            in_check,
        });
        pos
    }

    /// Returns the hand of `color`.
    #[inline]
    #[must_use]
    pub const fn hand(&self, color: Color) -> Hand {
        self.hands[color.index()]
    }

    /// Returns `true` if the side to move is currently in check.
    #[inline]
    #[must_use]
    pub fn in_check(&self) -> bool {
        self.board.is_in_check(self.side_to_move)
    }

    /// Computes the Zobrist hash from scratch (used at initialization and in consistency tests).
    #[must_use]
    pub fn compute_hash(&self) -> u64 {
        let z = zobrist();
        let mut h = 0u64;
        for idx in 0..Square::COUNT {
            let sq = Square::from_index_unchecked(idx);
            if let Some(piece) = self.board.piece_at(sq) {
                h ^= z.piece_key(piece.color, piece.piece_type, sq);
            }
        }
        for color in Color::ALL {
            let hand = self.hands[color.index()];
            for pt in PieceType::HAND_TYPES {
                let cnt = hand.count(pt);
                if cnt > 0 {
                    h ^= z.hand_key(color, pt, cnt);
                }
            }
        }
        if self.side_to_move == Color::White {
            h ^= z.side_to_move;
        }
        h
    }

    /// Applies `mv` in place with O(1) incremental Zobrist hash and eval update and returns `UndoInfo`.
    pub fn make_move(&mut self, mv: Move) -> UndoInfo {
        debug_assert!(!mv.is_none(), "cannot make Move::NONE");
        let z = zobrist();
        let us = self.side_to_move;
        let prev_hash = self.hash;
        let prev_eval = self.eval_state;
        let mut h = prev_hash;
        let to = mv.to_sq();
        let mut captured_piece = None;

        if mv.is_drop() {
            let pt = mv.piece_type();
            let old_cnt = self.hands[us.index()].count(pt);
            let new_cnt = self.hands[us.index()].remove(pt);
            h ^= z.hand_key(us, pt, old_cnt);
            h ^= z.hand_key(us, pt, new_cnt);
            self.eval_state.on_remove_hand(us, pt);

            let piece = Piece::new(us, pt);
            self.board.put_piece(to, piece);
            h ^= z.piece_key(us, pt, to);
            self.eval_state.on_put_piece(us, pt, to);
        } else {
            let from = mv.from_sq().expect("normal move must have from_sq");
            let moving = self
                .board
                .remove_piece(from)
                .expect("origin square must contain moving piece");
            debug_assert_eq!(moving.color, us);
            h ^= z.piece_key(us, moving.piece_type, from);
            self.eval_state.on_remove_piece(us, moving.piece_type, from);

            if let Some(cap) = self.board.remove_piece(to) {
                debug_assert_eq!(cap.color, us.opponent());
                h ^= z.piece_key(cap.color, cap.piece_type, to);
                self.eval_state
                    .on_remove_piece(cap.color, cap.piece_type, to);
                captured_piece = Some(cap);

                let cap_hand_pt = cap.piece_type.unpromote();
                if cap_hand_pt.is_hand_piece() {
                    let old_cnt = self.hands[us.index()].count(cap_hand_pt);
                    let new_cnt = self.hands[us.index()].add(cap_hand_pt);
                    h ^= z.hand_key(us, cap_hand_pt, old_cnt);
                    h ^= z.hand_key(us, cap_hand_pt, new_cnt);
                    self.eval_state.on_add_hand(us, cap_hand_pt);
                }
            }

            let placed_pt = if mv.is_promote() {
                moving
                    .piece_type
                    .promote()
                    .expect("promoted move must be promotable")
            } else {
                moving.piece_type
            };
            self.board.put_piece(to, Piece::new(us, placed_pt));
            h ^= z.piece_key(us, placed_pt, to);
            self.eval_state.on_put_piece(us, placed_pt, to);
        }

        self.side_to_move = us.opponent();
        h ^= z.side_to_move;
        self.ply += 1;
        self.hash = h;

        let next_in_check = self.board.is_in_check(self.side_to_move);
        self.history.push(HistoryEntry {
            hash: h,
            in_check: next_in_check,
        });

        UndoInfo {
            prev_hash,
            prev_eval,
            captured: captured_piece,
        }
    }

    /// Reverts `mv` in place using the `UndoInfo` returned by the matching `make_move`.
    pub fn unmake_move(&mut self, mv: Move, undo: UndoInfo) {
        self.history.pop();
        self.ply -= 1;
        self.side_to_move = self.side_to_move.opponent();
        let us = self.side_to_move;
        let to = mv.to_sq();

        if mv.is_drop() {
            let pt = mv.piece_type();
            let removed = self
                .board
                .remove_piece(to)
                .expect("dropped piece must exist on to_sq");
            debug_assert_eq!(removed, Piece::new(us, pt));
            self.hands[us.index()].add(pt);
        } else {
            let from = mv.from_sq().expect("normal move must have from_sq");
            let placed = self
                .board
                .remove_piece(to)
                .expect("moved piece must exist on to_sq");
            let orig_pt = if mv.is_promote() {
                placed.piece_type.unpromote()
            } else {
                placed.piece_type
            };
            self.board.put_piece(from, Piece::new(us, orig_pt));

            if let Some(cap) = undo.captured {
                self.board.put_piece(to, cap);
                let cap_hand_pt = cap.piece_type.unpromote();
                if cap_hand_pt.is_hand_piece() {
                    self.hands[us.index()].remove(cap_hand_pt);
                }
            }
        }

        self.hash = undo.prev_hash;
        self.eval_state = undo.prev_eval;
    }

    /// Passes the turn without moving any piece (used for Null Move Pruning).
    /// Must only be called when the side to move is not in check.
    pub fn make_null_move(&mut self) -> u64 {
        debug_assert!(!self.in_check(), "cannot make null move while in check");
        let prev_hash = self.hash;
        self.side_to_move = self.side_to_move.opponent();
        self.hash ^= zobrist().side_to_move;
        self.ply += 1;
        let next_in_check = self.board.is_in_check(self.side_to_move);
        self.history.push(HistoryEntry {
            hash: self.hash,
            in_check: next_in_check,
        });
        prev_hash
    }

    /// Reverts a preceding `make_null_move`.
    pub fn unmake_null_move(&mut self, prev_hash: u64) {
        self.history.pop();
        self.ply -= 1;
        self.side_to_move = self.side_to_move.opponent();
        self.hash = prev_hash;
    }

    /// Checks whether the current position has occurred 4 times (fourfold repetition)
    /// and classifies perpetual check according to standard Shogi rules.
    #[must_use]
    pub fn repetition_status(&self) -> RepetitionStatus {
        let len = self.history.len();
        if len < 7 {
            return RepetitionStatus::None;
        }
        let current_hash = self.hash;
        let mut count = 1usize;
        let mut first_idx = len - 1;

        // Same side to move recurs every 2 plies
        let mut idx = len - 1;
        while idx >= 2 {
            idx -= 2;
            if self.history[idx].hash == current_hash {
                count += 1;
                first_idx = idx;
                if count >= 4 {
                    break;
                }
            }
        }

        if count < 4 {
            return RepetitionStatus::None;
        }

        // Check perpetual check over the repetition cycle `first_idx..=len-1`.
        // Indices with same parity as `len - 1` have `side_to_move == self.side_to_move`:
        // if all of them (after `first_idx`) have `in_check == true`, opponent was checking continuously.
        let mut opp_perpetual_check = true;
        let mut self_perpetual_check = true;

        for (i, entry) in self.history.iter().enumerate().skip(first_idx + 1) {
            let same_turn_as_now = (len - 1 - i).is_multiple_of(2);
            if same_turn_as_now {
                if !entry.in_check {
                    opp_perpetual_check = false;
                }
            } else if !entry.in_check {
                self_perpetual_check = false;
            }
        }

        match (opp_perpetual_check, self_perpetual_check) {
            (true, false) => RepetitionStatus::PerpetualCheckWin,
            (false, true) => RepetitionStatus::PerpetualCheckLose,
            _ => RepetitionStatus::Draw,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mutual_perpetual_check_is_classified_as_draw() {
        let mut pos = Position::startpos();
        let h_a = pos.hash;
        let h_b = h_a ^ 0x1234_5678_9ABC_DEF0;
        pos.history.clear();
        // 4 occurrences of h_a where both sides are continuously in check at every ply.
        for round in 0..4 {
            pos.history.push(HistoryEntry {
                hash: h_a,
                in_check: true,
            });
            if round < 3 {
                pos.history.push(HistoryEntry {
                    hash: h_b,
                    in_check: true,
                });
            }
        }
        assert_eq!(pos.repetition_status(), RepetitionStatus::Draw);
    }
}
