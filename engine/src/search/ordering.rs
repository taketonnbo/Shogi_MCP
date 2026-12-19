//! Move ordering heuristics: TT/PV move, MVV-LVA, promotions, Killer Moves, and History Heuristic.

use crate::eval::material::board_material;
use crate::search::limits::MAX_PLY;
use crate::types::{Color, Move, PieceType, Square};

const TT_MOVE_SCORE: i32 = 1_000_000;
const CAPTURE_BASE: i32 = 200_000;
const PROMOTE_BASE: i32 = 120_000;
const KILLER_1_SCORE: i32 = 90_000;
const KILLER_2_SCORE: i32 = 80_000;
const HISTORY_MAX: i32 = 60_000;

/// Stateful move ordering tables maintained across a search.
pub struct MoveOrderer {
    killers: [[Move; 2]; MAX_PLY],
    history: [[[i32; Square::COUNT]; PieceType::COUNT]; 2],
}

impl Default for MoveOrderer {
    fn default() -> Self {
        Self::new()
    }
}

impl MoveOrderer {
    /// Creates freshly zeroed killer and history tables.
    #[must_use]
    pub fn new() -> Self {
        Self {
            killers: [[Move::NONE; 2]; MAX_PLY],
            history: [[[0; Square::COUNT]; PieceType::COUNT]; 2],
        }
    }

    /// Clears killer moves and ages history scores at the start of a new search.
    pub fn prepare_new_search(&mut self) {
        self.killers = [[Move::NONE; 2]; MAX_PLY];
        for color_arr in &mut self.history {
            for pt_arr in color_arr {
                for val in pt_arr {
                    *val /= 4;
                }
            }
        }
    }

    /// Records a quiet beta-cutoff move as a killer move at `ply` and boosts its history score.
    pub fn record_cutoff(&mut self, color: Color, mv: Move, ply: usize, depth: u8) {
        if mv.captured().is_some() || mv.is_promote() {
            return;
        }
        if ply < MAX_PLY && self.killers[ply][0] != mv {
            self.killers[ply][1] = self.killers[ply][0];
            self.killers[ply][0] = mv;
        }
        let bonus = i32::from(depth) * i32::from(depth);
        let entry = &mut self.history[color.index()][mv.piece_type().index()][mv.to_sq().index()];
        *entry = (*entry + bonus).min(HISTORY_MAX);
    }

    /// Returns `true` if `mv` is one of the stored killer moves at `ply`.
    #[inline]
    #[must_use]
    pub fn is_killer(&self, mv: Move, ply: usize) -> bool {
        ply < MAX_PLY && (self.killers[ply][0] == mv || self.killers[ply][1] == mv)
    }

    /// Computes a move ordering priority score for `mv`.
    #[inline]
    #[must_use]
    pub fn score_move(&self, color: Color, mv: Move, tt_move: Move, ply: usize) -> i32 {
        if mv == tt_move {
            return TT_MOVE_SCORE;
        }
        if let Some(captured) = mv.captured() {
            let victim_val = board_material(captured).mg;
            let attacker_val = board_material(mv.piece_type()).mg;
            let prom_bonus = if mv.is_promote() { 400 } else { 0 };
            return CAPTURE_BASE + victim_val * 16 - attacker_val + prom_bonus;
        }
        if mv.is_promote() {
            return PROMOTE_BASE + board_material(mv.piece_type()).mg;
        }
        if ply < MAX_PLY {
            if self.killers[ply][0] == mv {
                return KILLER_1_SCORE;
            }
            if self.killers[ply][1] == mv {
                return KILLER_2_SCORE;
            }
        }
        self.history[color.index()][mv.piece_type().index()][mv.to_sq().index()]
    }

    /// Sorts `moves` in descending priority order in place.
    pub fn sort_moves(&self, color: Color, moves: &mut [Move], tt_move: Move, ply: usize) {
        moves.sort_by_cached_key(|&mv| -self.score_move(color, mv, tt_move, ply));
    }

    /// Sorts tactical (capture / promotion) moves for quiescence search by MVV-LVA descending.
    pub fn sort_tactical_moves(moves: &mut [Move]) {
        moves.sort_by_cached_key(|&mv| {
            let cap_score = mv.captured().map_or(0, |c| board_material(c).mg * 16)
                - board_material(mv.piece_type()).mg;
            let prom = if mv.is_promote() { 400 } else { 0 };
            -(cap_score + prom)
        });
    }
}
