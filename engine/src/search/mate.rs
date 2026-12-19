//! Fast tactical mate-in-1 and mate-in-3 solver for endgame precision.

use crate::movegen::{generate_legal_moves, generate_legal_moves_into, has_any_legal_move};
use crate::position::{Position, RepetitionStatus};
use crate::search::limits::SearchControl;
use crate::types::Move;

/// Searches for an immediate checkmate in 1 ply (1 手詰み).
///
/// Returns `Some(mating_move)` if a legal checking move leaves the opponent with zero legal moves
/// without triggering a repetition / perpetual-check violation.
#[must_use]
pub fn find_mate_in_1(pos: &mut Position) -> Option<Move> {
    let moves = generate_legal_moves(pos);
    for mv in moves {
        let undo = pos.make_move(mv);
        let is_mate = pos.repetition_status() == RepetitionStatus::None
            && pos.in_check()
            && !has_any_legal_move(pos);
        pos.unmake_move(mv, undo);
        if is_mate {
            return Some(mv);
        }
    }
    None
}

/// Searches for a forced checkmate in 1 or 3 plies (1 手詰み・3 手詰み) while respecting `control`.
///
/// Returns the mating PV (`[m1]` for mate-in-1, `[m1, defense, m3]` for mate-in-3).
pub fn find_mate_in_3(pos: &mut Position, control: &mut SearchControl) -> Option<Vec<Move>> {
    if control.poll_stop() {
        return None;
    }

    let mut attack_moves = Vec::with_capacity(96);
    generate_legal_moves_into(pos, &mut attack_moves);

    // Collect checking moves first; detect mate-in-1 immediately along the way.
    let mut checking_moves = Vec::with_capacity(32);
    for mv in attack_moves {
        if control.tick_node() {
            return None;
        }
        let undo = pos.make_move(mv);
        if pos.repetition_status() != RepetitionStatus::None {
            pos.unmake_move(mv, undo);
            continue;
        }
        let gives_check = pos.in_check();
        if gives_check {
            if !has_any_legal_move(pos) {
                pos.unmake_move(mv, undo);
                return Some(vec![mv]);
            }
            checking_moves.push(mv);
        }
        pos.unmake_move(mv, undo);
    }

    // Try each checking move as move 1 of a mate-in-3 sequence.
    let mut defenses = Vec::with_capacity(64);
    for m1 in checking_moves {
        if control.tick_node() {
            return None;
        }
        let undo1 = pos.make_move(m1);
        defenses.clear();
        generate_legal_moves_into(pos, &mut defenses);

        // Guard: empty defenses already handled above, but keep defensive check
        if defenses.is_empty() {
            pos.unmake_move(m1, undo1);
            return Some(vec![m1]);
        }

        let mut all_defenses_mated = true;
        let mut sample_line: Option<(Move, Move)> = None;

        for &def in &defenses {
            if control.tick_node() {
                pos.unmake_move(m1, undo1);
                return None;
            }
            let undo2 = pos.make_move(def);
            let rep = pos.repetition_status();
            let mate1 = if matches!(
                rep,
                RepetitionStatus::Draw | RepetitionStatus::PerpetualCheckLose
            ) {
                // Defender escaped via repetition draw or attacker's perpetual-check foul
                None
            } else {
                find_mate_in_1_checked(pos, control)
            };
            pos.unmake_move(def, undo2);

            if control.is_aborted() {
                pos.unmake_move(m1, undo1);
                return None;
            }

            if let Some(m3) = mate1 {
                if sample_line.is_none() {
                    sample_line = Some((def, m3));
                }
            } else {
                all_defenses_mated = false;
                break;
            }
        }

        pos.unmake_move(m1, undo1);

        if all_defenses_mated && let Some((def, m3)) = sample_line {
            return Some(vec![m1, def, m3]);
        }
    }

    None
}

fn find_mate_in_1_checked(pos: &mut Position, control: &mut SearchControl) -> Option<Move> {
    let mut moves = Vec::with_capacity(96);
    generate_legal_moves_into(pos, &mut moves);
    for mv in moves {
        if control.tick_node() {
            return None;
        }
        let undo = pos.make_move(mv);
        let is_mate = pos.repetition_status() == RepetitionStatus::None
            && pos.in_check()
            && !has_any_legal_move(pos);
        pos.unmake_move(mv, undo);
        if is_mate {
            return Some(mv);
        }
    }
    None
}
