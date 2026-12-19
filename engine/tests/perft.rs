//! Perft, make/unmake roundtrip, Zobrist incremental consistency, and rule edge-case tests.

use shogi_mcp_engine::movegen::generate_legal_moves;
use shogi_mcp_engine::perft;
use shogi_mcp_engine::position::{Position, RepetitionStatus};
use shogi_mcp_engine::types::PieceType;

#[test]
fn perft_startpos_depths_1_to_3() {
    let mut pos = Position::startpos();
    assert_eq!(perft(&mut pos, 0), 1);
    assert_eq!(perft(&mut pos, 1), 30);
    assert_eq!(perft(&mut pos, 2), 900);
    assert_eq!(perft(&mut pos, 3), 25_470);
    assert_eq!(pos, Position::startpos());
}

#[test]
fn perft_max_legal_moves_position_has_593_moves() {
    // Well-known maximum legal moves position in Shogi (593 legal moves).
    let sfen = "R8/2K1S1SSk/4B4/9/9/9/9/9/1L1L1L3 b RBGSNLP3g3n17p 1";
    let mut pos = Position::from_sfen(sfen).expect("max moves SFEN must parse");
    assert_eq!(perft(&mut pos, 1), 593);
}

#[test]
fn make_unmake_and_zobrist_consistency_recursively() {
    fn verify_tree(pos: &mut Position, depth: u32) {
        assert_eq!(
            pos.hash,
            pos.compute_hash(),
            "incremental Zobrist hash diverged at SFEN {}",
            pos.to_sfen()
        );
        if depth == 0 {
            return;
        }
        let snapshot = pos.clone();
        let moves = generate_legal_moves(pos);
        for mv in moves {
            let undo = pos.make_move(mv);
            assert_eq!(
                pos.hash,
                pos.compute_hash(),
                "Zobrist hash mismatch after move {mv} from {}",
                snapshot.to_sfen()
            );
            verify_tree(pos, depth - 1);
            pos.unmake_move(mv, undo);
            assert_eq!(
                *pos, snapshot,
                "position not restored after unmake_move({mv})"
            );
        }
    }

    // Complex tactical position with captures, promotions, drops, and checks.
    let sfens = [
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",
        "lnsgk2nl/1r4gs1/p1pppp1pp/1p4p2/7P1/2P6/PP1PPPP1P/1B5R1/LNSGKGSNL b P 10",
        "4k4/4P4/9/9/9/9/9/9/4K4 b PLNSGBR 1",
        "4k4/9/4R4/9/2b6/9/9/9/4K4 w GSp 1",
    ];
    for sfen in sfens {
        let mut pos = Position::from_sfen(sfen).expect("valid test SFEN");
        verify_tree(&mut pos, 2);
    }
}

#[test]
fn forced_promotion_and_double_check_evasion() {
    // Black pawn on 5b must promote when moving to 5a (dead rank).
    let pos_pawn = Position::from_sfen("8k/4P4/9/9/9/9/9/9/4K4 b - 1").unwrap();
    let pawn_moves: Vec<String> = generate_legal_moves(&pos_pawn)
        .into_iter()
        .filter(|m| m.piece_type() == PieceType::Pawn)
        .map(|m| m.to_usi())
        .collect();
    assert_eq!(pawn_moves, vec!["5b5a+"]);

    // Black knight on 5c must promote when moving to 6a or 4a.
    let pos_knight = Position::from_sfen("8k/9/4N4/9/9/9/9/9/4K4 b - 1").unwrap();
    let mut knight_moves: Vec<String> = generate_legal_moves(&pos_knight)
        .into_iter()
        .filter(|m| m.piece_type() == PieceType::Knight)
        .map(|m| m.to_usi())
        .collect();
    knight_moves.sort();
    assert_eq!(knight_moves, vec!["5c4a+", "5c6a+"]);

    // Double check on Black king at 5e by White rook at 5a and White bishop at 2b:
    // only king moves are legal (even though Black has pieces in hand and on board).
    let pos_double = Position::from_sfen("4r4/7b1/9/9/4K4/9/9/9/4k4 b G 1").unwrap();
    let double_moves = generate_legal_moves(&pos_double);
    assert!(!double_moves.is_empty());
    assert!(
        double_moves
            .iter()
            .all(|m| !m.is_drop() && m.piece_type() == PieceType::King),
        "only king moves allowed under double check, got {double_moves:?}"
    );
}

#[test]
fn perpetual_check_repetition_is_distinguished_from_normal_draw() {
    // White king trapped on 5a/6a between pawns at 7a and 4a; Black golds guard 5b/6b; Black rook at 4b.
    let mut pos = Position::from_sfen("2p1kp3/5R3/3GG4/9/9/9/9/9/4K4 b - 1").unwrap();
    // First move into the cycle: 4b5b (check!)
    let first = pos.parse_usi_move("4b5b").unwrap();
    pos.make_move(first);
    // Cycle of 4 plies where Black checks every single turn: 5a6a, 5b6b (check), 6a5a, 6b5b (check)
    let cycle = ["5a6a", "5b6b", "6a5a", "6b5b"];
    for _ in 0..3 {
        for usi in cycle {
            let mv = pos.parse_usi_move(usi).unwrap();
            pos.make_move(mv);
        }
    }
    // Now it is White's turn, and Black (the opponent of side_to_move) gave continuous check!
    // So White wins (PerpetualCheckWin from White's perspective).
    assert_eq!(pos.repetition_status(), RepetitionStatus::PerpetualCheckWin);

    // One more evasion (5a6a) brings back the 4th occurrence on Black's turn:
    // Black (side_to_move) is the perpetual checker and loses.
    let evade = pos.parse_usi_move("5a6a").unwrap();
    pos.make_move(evade);
    assert_eq!(
        pos.repetition_status(),
        RepetitionStatus::PerpetualCheckLose
    );
}
