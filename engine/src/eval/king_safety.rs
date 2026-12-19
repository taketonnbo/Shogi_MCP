//! King safety (castle shelter, defender coordination, enemy attack danger)
//! and piece activity (major-piece mobility, pawn-in-hand / hand synergy).

use crate::bitboard::{Bitboard, tables};
use crate::board::Board;
use crate::eval::material::EvalScore;
use crate::types::{Color, Hand, PieceType, Square};

/// Evaluates king safety and piece activity from Black's perspective (`Black - White`).
#[must_use]
pub fn evaluate_king_safety_and_activity(board: &Board, hands: [Hand; 2]) -> EvalScore {
    let black = evaluate_side(board, hands, Color::Black);
    let white = evaluate_side(board, hands, Color::White);
    black - white
}

fn evaluate_side(board: &Board, hands: [Hand; 2], color: Color) -> EvalScore {
    let mut score = EvalScore::ZERO;
    score += evaluate_king_safety_for(board, hands, color);
    score += evaluate_piece_activity_for(board, hands[color.index()], color);
    score
}

/// Evaluates castle shelter, defender linkage, and enemy attack pressure around `color`'s king.
fn evaluate_king_safety_for(board: &Board, hands: [Hand; 2], color: Color) -> EvalScore {
    let Some(ksq) = board.king_sq(color) else {
        return EvalScore::ZERO;
    };

    let t = tables();
    let enemy = color.opponent();
    let own_bb = board.color_bb(color);
    let occ = board.occupied();

    // 1. King shelter & castle defenders (adjacent 8 squares + front shield)
    let ring1 = t.king_attacks[ksq.index()];

    let golds = board.piece_bb(color, PieceType::Gold)
        | board.piece_bb(color, PieceType::ProPawn)
        | board.piece_bb(color, PieceType::ProLance)
        | board.piece_bb(color, PieceType::ProKnight)
        | board.piece_bb(color, PieceType::ProSilver);
    let silvers = board.piece_bb(color, PieceType::Silver);
    let defensive_majors =
        board.piece_bb(color, PieceType::Horse) | board.piece_bb(color, PieceType::Dragon);
    let pawns = board.piece_bb(color, PieceType::Pawn);

    let adj_golds = (ring1 & golds).count() as i32;
    let adj_silvers = (ring1 & silvers).count() as i32;
    let adj_majors = (ring1 & defensive_majors).count() as i32;
    let adj_defenders = adj_golds + adj_silvers;

    let mut mg = adj_golds * 34 + adj_silvers * 28 + adj_majors * 26;
    let mut eg = adj_golds * 26 + adj_silvers * 22 + adj_majors * 22;

    // Bonus for solid gold/silver castle cluster (>= 2 adjacent generals, >= 3 full castle)
    if adj_defenders >= 2 {
        mg += 30;
        eg += 20;
    }
    if adj_defenders >= 3 {
        mg += 32;
        eg += 18;
    }

    // Bonus for shield directly in front of king (and front-diagonals with pawns/generals)
    let front_squares = front_shield_mask(color, ksq);
    let front_pawns = (front_squares & pawns).count() as i32;
    let front_generals = (front_squares & (golds | silvers)).count() as i32;
    mg += front_pawns * 14 + front_generals * 12;
    eg += front_pawns * 6 + front_generals * 8;

    // 2. Enemy attack danger on king square and its 8-neighbor zone
    let zone = ring1 | Bitboard::from_square(ksq);
    let mut danger_units = 0i32;
    let mut attacked_zone_squares = 0i32;

    for sq in zone {
        let attackers = board.attackers_to(sq, enemy, occ);
        if attackers.is_non_empty() {
            attacked_zone_squares += 1;
            let count = attackers.count() as i32;
            let sq_weight = if sq == ksq { 3 } else { 2 };
            // Undefended attacked square next to king is much more dangerous
            let own_def = board.attackers_to(sq, color, occ) & !Bitboard::from_square(ksq);
            let undefended_bonus = if own_def.is_empty() && !own_bb.contains(sq) {
                2
            } else {
                0
            };
            danger_units += count * sq_weight + undefended_bonus;
        }
    }

    // Enemy pieces in hand amplify king danger when the king zone is already under pressure
    if attacked_zone_squares > 0 {
        let enemy_hand = hands[enemy.index()];
        let hand_threat = i32::from(enemy_hand.count(PieceType::Gold)) * 2
            + i32::from(enemy_hand.count(PieceType::Silver)) * 2
            + i32::from(enemy_hand.count(PieceType::Rook)) * 3
            + i32::from(enemy_hand.count(PieceType::Bishop)) * 2
            + i32::from(enemy_hand.count(PieceType::Knight));
        danger_units += hand_threat.min(8);
    }

    // Quadratic king danger scaling (capped to avoid absurd blow-up)
    let capped_danger = danger_units.min(28);
    let danger_penalty_mg = (capped_danger * capped_danger * 3) / 4;
    let danger_penalty_eg = (capped_danger * capped_danger) / 2;

    mg -= danger_penalty_mg;
    eg -= danger_penalty_eg;

    EvalScore::new(mg, eg)
}

/// Evaluates major-piece mobility, pawn-in-hand availability, and hand piece synergy.
fn evaluate_piece_activity_for(board: &Board, hand: Hand, color: Color) -> EvalScore {
    let t = tables();
    let own_bb = board.color_bb(color);
    let occ = board.occupied();

    let mut mg = 0i32;
    let mut eg = 0i32;

    // 1. Major piece mobility (squares reachable excluding friendly-occupied squares)
    for sq in board.piece_bb(color, PieceType::Rook) {
        let mob = (t.rook_attacks(sq, occ) & !own_bb).count() as i32;
        mg += mob * 5;
        eg += mob * 7;
    }
    for sq in board.piece_bb(color, PieceType::Dragon) {
        let mob = ((t.rook_attacks(sq, occ) | t.king_attacks[sq.index()]) & !own_bb).count() as i32;
        mg += mob * 6;
        eg += mob * 8;
    }
    for sq in board.piece_bb(color, PieceType::Bishop) {
        let mob = (t.bishop_attacks(sq, occ) & !own_bb).count() as i32;
        mg += mob * 5;
        eg += mob * 6;
    }
    for sq in board.piece_bb(color, PieceType::Horse) {
        let mob =
            ((t.bishop_attacks(sq, occ) | t.king_attacks[sq.index()]) & !own_bb).count() as i32;
        mg += mob * 6;
        eg += mob * 7;
    }

    // 2. Pawn-in-hand (歩切れ vs 手筋の歩): having at least 1 pawn in hand gives tactical flexibility
    if hand.has(PieceType::Pawn) {
        mg += 18;
        eg += 22;
    } else if board.piece_bb(color, PieceType::Pawn).count() <= 5 {
        // Running out of pawns (歩切れ) when few board pawns remain
        mg -= 16;
        eg -= 14;
    }

    // 3. Hand piece diversity (combination of attacking pieces in hand)
    let non_pawn_hand_types = [
        PieceType::Lance,
        PieceType::Knight,
        PieceType::Silver,
        PieceType::Gold,
        PieceType::Bishop,
        PieceType::Rook,
    ]
    .iter()
    .filter(|&&pt| hand.has(pt))
    .count() as i32;

    if non_pawn_hand_types >= 2 {
        let synergy = (non_pawn_hand_types - 1) * 8;
        mg += synergy;
        eg += synergy + 4;
    }

    EvalScore::new(mg, eg)
}

/// Returns the 3 squares in front of `ksq` (from `color`'s viewpoint) within board bounds.
fn front_shield_mask(color: Color, ksq: Square) -> Bitboard {
    let f = ksq.file_idx() as i8;
    let r = ksq.rank_idx() as i8;
    let fwd: i8 = match color {
        Color::Black => -1,
        Color::White => 1,
    };
    let nr = r + fwd;
    let mut bb = Bitboard::EMPTY;
    if (0..9).contains(&nr) {
        for df in [-1i8, 0, 1] {
            let nf = f + df;
            if (0..9).contains(&nf)
                && let Some(sq) = Square::from_coords(nf as u8, nr as u8)
            {
                bb.set(sq);
            }
        }
    }
    bb
}
