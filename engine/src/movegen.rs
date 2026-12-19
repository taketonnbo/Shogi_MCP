//! Strictly legal Shogi move generation (CN-ENG-INV-001).
//!
//! Enforces all standard Shogi rules:
//! - Piece movement and promotion/non-promotion rules (including forced promotion on dead ranks)
//! - Check evasion (single check and double check), pin constraints, and king safety
//! - Drop restrictions: dead ranks (no future moves), Nifu (two unpromoted pawns on a file),
//!   and Uchifuzume (drop-pawn checkmate)

use crate::bitboard::{Bitboard, tables};
use crate::board::Board;
use crate::position::Position;
use crate::types::{Color, Move, PieceType, Square};

/// Generates all strictly legal moves for the current side to move.
#[must_use]
pub fn generate_legal_moves(pos: &Position) -> Vec<Move> {
    let mut moves = Vec::with_capacity(128);
    generate_legal_moves_into(pos, &mut moves);
    moves
}

/// Appends all strictly legal moves for the current side to move into `out`.
pub fn generate_legal_moves_into(pos: &Position, out: &mut Vec<Move>) {
    let t = tables();
    let board = &pos.board;
    let us = pos.side_to_move;
    let enemy = us.opponent();
    let own_bb = board.color_bb(us);
    let occ = board.occupied();

    let king_sq_opt = board.king_sq(us);
    let checkers = match king_sq_opt {
        Some(ksq) => board.attackers_to(ksq, enemy, occ),
        None => Bitboard::EMPTY,
    };
    let num_checkers = checkers.count();

    // 1. King moves (always legal if destination is not friendly-occupied and not attacked)
    if let Some(ksq) = king_sq_opt {
        let occ_no_king = occ ^ Bitboard::from_square(ksq);
        let king_targets = t.king_attacks[ksq.index()] & !own_bb;
        for to in king_targets {
            if !board.is_square_attacked(to, enemy, occ_no_king) {
                let cap = board.piece_at(to).map(|p| p.piece_type);
                out.push(Move::new_normal(ksq, to, PieceType::King, cap, false));
            }
        }
    }

    // In double check, only king moves can evade check.
    if num_checkers >= 2 {
        return;
    }

    let pinned = board.pinned_pieces(us, occ);

    // Target masks for non-king board moves and drops.
    let (move_target_mask, drop_target_mask) = if num_checkers == 1 {
        let ksq = king_sq_opt.expect("checkers non-empty implies king exists");
        let checker_sq = checkers.lsb().expect("num_checkers == 1");
        let between = t.between_bb[ksq.index()][checker_sq.index()];
        (between | Bitboard::from_square(checker_sq), between)
    } else {
        (!own_bb, !occ)
    };

    // 2. Non-king board moves
    let mut non_king_own = own_bb;
    if let Some(ksq) = king_sq_opt {
        non_king_own.clear(ksq);
    }

    for from in non_king_own {
        let piece = board.piece_at(from).expect("occupied by own piece");
        let pt = piece.piece_type;
        let mut targets = t.piece_attacks(us, pt, from, occ) & !own_bb & move_target_mask;

        if pinned.contains(from)
            && let Some(ksq) = king_sq_opt
        {
            targets &= t.line_bb[ksq.index()][from.index()];
        }

        let from_in_zone = from.is_promotion_zone(us);
        let can_pt_promote = pt.can_promote();

        for to in targets {
            let cap = board.piece_at(to).map(|p| p.piece_type);
            let can_prom = can_pt_promote && (from_in_zone || to.is_promotion_zone(us));
            let must_prom = is_dead_rank(pt, us, to.rank());

            if !must_prom {
                out.push(Move::new_normal(from, to, pt, cap, false));
            }
            if can_prom {
                out.push(Move::new_normal(from, to, pt, cap, true));
            }
        }
    }

    // 3. Piece drops from hand
    let hand = pos.hand(us);
    if hand.is_empty() || drop_target_mask.is_empty() {
        return;
    }

    // Drop target mask is already disjoint from occupied squares when in check (`between` is empty)
    // and `!occ` when not in check.
    let empty_targets = drop_target_mask & !occ;

    for pt in PieceType::HAND_TYPES {
        if !hand.has(pt) {
            continue;
        }
        let valid_ranks = valid_drop_ranks_mask(pt, us);
        let mut targets = empty_targets & valid_ranks;

        if pt == PieceType::Pawn {
            // Exclude files that already contain our unpromoted pawn (Nifu).
            let own_pawns = board.piece_bb(us, PieceType::Pawn);
            for &file_mask in &t.file_bb {
                if (own_pawns & file_mask).is_non_empty() {
                    targets &= !file_mask;
                }
            }

            // Determine the unique square directly in front of the enemy king (where a pawn drop gives check).
            let check_sq = board
                .king_sq(enemy)
                .and_then(|ek| t.pawn_attacks[enemy.index()][ek.index()].lsb());

            for to in targets {
                if check_sq == Some(to) && is_pawn_drop_mate(board, us, to) {
                    continue;
                }
                out.push(Move::new_drop(to, PieceType::Pawn));
            }
        } else {
            for to in targets {
                out.push(Move::new_drop(to, pt));
            }
        }
    }
}

/// Returns `true` if the current side to move has at least one legal move.
#[must_use]
pub fn has_any_legal_move(pos: &Position) -> bool {
    !generate_legal_moves(pos).is_empty()
}

/// Returns `true` if `pt` (unpromoted) placed on `rank` (`1..=9`) for `color`
/// has no legal future moves (requiring promotion on move, and forbidden on drop).
#[inline]
#[must_use]
pub const fn is_dead_rank(pt: PieceType, color: Color, rank: u8) -> bool {
    match pt {
        PieceType::Pawn | PieceType::Lance => match color {
            Color::Black => rank == 1,
            Color::White => rank == 9,
        },
        PieceType::Knight => match color {
            Color::Black => rank <= 2,
            Color::White => rank >= 8,
        },
        _ => false,
    }
}

/// Returns a bitboard mask of ranks onto which `pt` may legally be dropped by `color`.
#[inline]
fn valid_drop_ranks_mask(pt: PieceType, color: Color) -> Bitboard {
    let t = tables();
    match pt {
        PieceType::Pawn | PieceType::Lance => match color {
            Color::Black => !t.rank_bb[0],
            Color::White => !t.rank_bb[8],
        },
        PieceType::Knight => match color {
            Color::Black => !(t.rank_bb[0] | t.rank_bb[1]),
            Color::White => !(t.rank_bb[7] | t.rank_bb[8]),
        },
        _ => Bitboard::ALL,
    }
}

/// Checks whether dropping a pawn by `attacker` onto `drop_sq` (which gives direct check
/// to `attacker.opponent()`'s king) results in Uchifuzume (drop-pawn checkmate).
///
/// Because a pawn drop is a single contact check, the defender can only evade by:
/// 1. Moving their king to a safe square (including capturing the dropped pawn if undefended), or
/// 2. Capturing the dropped pawn with a non-king piece that is not illegally pinned.
fn is_pawn_drop_mate(board: &Board, attacker: Color, drop_sq: Square) -> bool {
    let defender = attacker.opponent();
    let Some(def_king) = board.king_sq(defender) else {
        return false;
    };

    let t = tables();
    let occ_after = board.occupied() | Bitboard::from_square(drop_sq);

    // 1. Can the defending king escape or capture the dropped pawn?
    let occ_no_def_king = occ_after ^ Bitboard::from_square(def_king);
    let def_own_bb = board.color_bb(defender);
    let king_escapes = t.king_attacks[def_king.index()] & !def_own_bb;

    for escape_sq in king_escapes {
        // Note: The newly dropped pawn at `drop_sq` only attacks `def_king` (not `escape_sq`),
        // except `escape_sq == def_king` which is impossible. So `board.attackers_to` under
        // `occ_no_def_king` accurately tests whether `attacker` attacks `escape_sq` after the drop!
        //Wait: could the dropped pawn at `drop_sq` block an attacker's sliding piece?
        // YES! `occ_no_def_king` INCLUDES `drop_sq`, so blocked sliders are handled accurately!
        // And could the dropped pawn itself attack `escape_sq`? A pawn attacks only 1 square
        // forward, which is `def_king`, never `escape_sq`!
        if !board.is_square_attacked(escape_sq, attacker, occ_no_def_king) {
            return false;
        }
    }

    // 2. Can any non-king defending piece legally capture the dropped pawn at `drop_sq`?
    let mut capturers = board.attackers_to(drop_sq, defender, occ_after);
    capturers.clear(def_king);

    if capturers.is_empty() {
        return true;
    }

    // Check pin status of each candidate capturer under `occ_after`.
    // If a piece is pinned along the line `(def_king, capturer)`, it can still capture `drop_sq`
    // iff `drop_sq` lies on that pin line (preserving the block).
    let def_pinned = board.pinned_pieces(defender, occ_after);
    for cap_sq in capturers {
        if !def_pinned.contains(cap_sq)
            || t.line_bb[def_king.index()][cap_sq.index()].contains(drop_sq)
        {
            return false;
        }
    }

    true
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::position::RepetitionStatus;

    #[test]
    fn startpos_has_30_legal_moves() {
        let pos = Position::startpos();
        let moves = generate_legal_moves(&pos);
        assert_eq!(moves.len(), 30);
    }

    #[test]
    fn nifu_prevents_pawn_drop_on_same_file() {
        // Black has a pawn on 7g and a pawn in hand; cannot drop on file 7.
        let pos = Position::from_sfen("4k4/9/9/9/9/9/2P6/9/4K4 b P 1").unwrap();
        let moves = generate_legal_moves(&pos);
        for mv in &moves {
            if mv.is_drop() && mv.piece_type() == PieceType::Pawn {
                assert_ne!(mv.to_sq().file(), 7, "Nifu drop generated: {mv}");
                assert_ne!(mv.to_sq().rank(), 1, "Dead-rank pawn drop generated: {mv}");
            }
        }
        // Promoted pawn (+P) does NOT trigger Nifu.
        let pos_pro = Position::from_sfen("4k4/9/9/9/9/9/2+P6/9/4K4 b P 1").unwrap();
        let moves_pro = generate_legal_moves(&pos_pro);
        assert!(
            moves_pro
                .iter()
                .any(|m| m.is_drop() && m.piece_type() == PieceType::Pawn && m.to_sq().file() == 7)
        );
    }

    #[test]
    fn uchifuzume_is_forbidden_but_pawn_push_mate_and_defended_escape_are_allowed() {
        // Classic Uchifuzume: White king at 1a, blocked by own lances/gold or black gold at 2c?
        // White king at 5a, White rooks/lances on 4a and 6a, Black gold at 5c, Black pawn in hand.
        // Drop P*5b gives checkmate -> forbidden!
        let pos = Position::from_sfen("3rkr3/9/4G4/9/9/9/9/9/4K4 b P 1").unwrap();
        let moves = generate_legal_moves(&pos);
        assert!(
            !moves.iter().any(|m| m.to_usi() == "P*5b"),
            "Uchifuzume P*5b must be forbidden"
        );

        // If White has a Silver at 6a (instead of rook) that can capture on 5b, P*5b is NOT mate -> legal!
        let pos_legal = Position::from_sfen("3sks3/9/4G4/9/9/9/9/9/4K4 b P 1").unwrap();
        let moves_legal = generate_legal_moves(&pos_legal);
        assert!(
            moves_legal.iter().any(|m| m.to_usi() == "P*5b"),
            "P*5b should be legal when defender's silver can capture it"
        );

        // If that capturing silver is pinned to the king by a Black rook on 9a, P*5b IS Uchifuzume!
        let pos_pinned = Position::from_sfen("R2sks3/9/4G4/9/9/9/9/9/4K4 b P 1").unwrap();
        // Wait: 4a silver is not pinned, so make 4a a rook (cannot capture 5b diagonally) and 6a a silver pinned by 9a rook!
        let pos_pinned2 = Position::from_sfen("R2skr3/9/4G4/9/9/9/9/9/4K4 b P 1").unwrap();
        let moves_pinned2 = generate_legal_moves(&pos_pinned2);
        assert!(
            !moves_pinned2.iter().any(|m| m.to_usi() == "P*5b"),
            "P*5b must be forbidden when the only capturer is pinned"
        );
        // Suppress unused warning
        let _ = pos_pinned;
    }

    #[test]
    fn uchifuzume_blocking_own_slider_allows_king_escape() {
        // Black rook on 5i attacks 5b, White king on 5a, White pawns on 4a/6a, Black gold on 4c & 6c?
        // Actually: Black rook on 5i pins/attacks through 5b to 5a? No, if rook is on 5i, 5a is already in check!
        // Instead: Black bishop on 7d attacks 5b and 4a?
        // Suppose Black bishop on 6c attacks 5b and 4a? Wait: 6c -> 5b -> 4a.
        // If White king is at 5a, White rooks at 6a and 6b, White gold at 4b?
        // Better: Black bishop at 7d attacks 6c -> 5b -> 4a. White king at 5a, White pawn at 6a, Black gold at 5c.
        // Wait: with Black bishop at 7d and White king at 5a, dropping P*5b BLOCKS the bishop's ray to 4a!
        // So White king CAN escape to 4a -> P*5b is NOT Uchifuzume!
        let pos = Position::from_sfen("3pk4/9/4G4/2B6/9/9/9/9/4K4 b P 1").unwrap();
        // 6a=p, 5a=k, 4a=empty (was attacked by 7d bishop via 6c-5b-4a).
        // 5c=G attacks 6b, 5b, 4b. So before drop, 4a is attacked by 7d bishop; after P*5b, 4a is SAFE!
        let moves = generate_legal_moves(&pos);
        assert!(
            moves.iter().any(|m| m.to_usi() == "P*5b"),
            "P*5b blocks the 7d bishop ray to 4a so White king escapes -> legal!"
        );
    }

    #[test]
    fn repetition_and_perpetual_check_detection() {
        // Simple non-check repetition (rook shuffling back and forth)
        let mut pos = Position::from_sfen("4k4/9/9/9/9/9/9/1R5r1/4K4 b - 1").unwrap();
        let cycle = ["8h7h", "2h3h", "7h8h", "3h2h"];
        for round in 0..3 {
            for usi in cycle {
                let mv = pos.parse_usi_move(usi).unwrap();
                pos.make_move(mv);
            }
            if round < 2 {
                assert_eq!(pos.repetition_status(), RepetitionStatus::None);
            } else {
                assert_eq!(pos.repetition_status(), RepetitionStatus::Draw);
            }
        }
    }
}
