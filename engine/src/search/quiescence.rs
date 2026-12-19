//! Quiescence search to eliminate horizon effect on tactical captures, promotions, and checks.

use crate::eval::evaluate;
use crate::eval::material::board_material;
use crate::movegen::generate_legal_moves_into;
use crate::position::Position;
use crate::search::limits::{INF_SCORE, MATE_SCORE, MAX_PLY, SearchControl};
use crate::search::ordering::MoveOrderer;
use crate::types::Move;

/// Maximum quiescence ply extension beyond main search horizon.
const MAX_QDEPTH: u8 = 8;

/// Safety margin for delta pruning in quiescence search (centipawns).
const DELTA_MARGIN: i32 = 1_500;

/// Runs quiescence search from `pos` within `(alpha, beta)`.
pub fn qsearch(
    pos: &mut Position,
    mut alpha: i32,
    beta: i32,
    ply: usize,
    qdepth: u8,
    control: &mut SearchControl,
) -> i32 {
    if control.tick_node() {
        return 0;
    }

    if ply >= MAX_PLY {
        return evaluate(pos);
    }

    let in_check = pos.in_check();
    let mut stand_pat = -INF_SCORE;

    if !in_check {
        stand_pat = evaluate(pos);
        if stand_pat >= beta {
            return beta;
        }
        if stand_pat > alpha {
            alpha = stand_pat;
        }
        if qdepth >= MAX_QDEPTH {
            return stand_pat;
        }
    } else if qdepth >= MAX_QDEPTH + 4 {
        // Hard cap even under prolonged checks to avoid runaway extensions
        return evaluate(pos);
    }

    let mut moves: Vec<Move> = Vec::with_capacity(64);
    generate_legal_moves_into(pos, &mut moves);

    if moves.is_empty() {
        // Checkmate (in Shogi, having no legal moves is always a loss)
        return -(MATE_SCORE - ply as i32);
    }

    if !in_check {
        // Keep only captures and promotions
        moves.retain(|m| m.captured().is_some() || m.is_promote());
        if moves.is_empty() {
            return alpha;
        }
    }

    MoveOrderer::sort_tactical_moves(&mut moves);

    for mv in moves {
        // Conservative delta pruning for non-check captures/promotions
        if !in_check && !mv.is_promote() {
            let cap_gain = mv.captured().map_or(0, |pt| board_material(pt).eg);
            if stand_pat + cap_gain + DELTA_MARGIN < alpha {
                continue;
            }
        }

        let undo = pos.make_move(mv);
        let score = -qsearch(pos, -beta, -alpha, ply + 1, qdepth + 1, control);
        pos.unmake_move(mv, undo);

        if control.is_aborted() {
            return 0;
        }

        if score >= beta {
            return beta;
        }
        if score > alpha {
            alpha = score;
        }
    }

    alpha
}
