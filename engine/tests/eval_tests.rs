//! Unit and property tests for Shogi position evaluation and O(1) incremental updates.

use shogi_mcp_engine::eval::{IncrementalEval, evaluate, evaluate_black, flip_position};
use shogi_mcp_engine::movegen::generate_legal_moves;
use shogi_mcp_engine::position::Position;

#[test]
fn startpos_evaluation_is_exactly_zero() {
    let pos = Position::startpos();
    assert_eq!(evaluate_black(&pos), 0);
    assert_eq!(evaluate(&pos), 0);
}

#[test]
fn evaluation_is_strictly_antisymmetric_under_180_degree_color_flip() {
    let valid_sfens = [
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",
        "lnsgk2nl/1r4gs1/p1pppp1pp/1p4p2/7P1/2P6/PP1PPPP1P/1B5R1/LNSGKGSNL w P 10",
        "ln1gk2nl/1r1s2gs1/p2ppp1pp/1pp3p2/7P1/2P2P3/PP1PP1P1P/1B3S1R1/LNSGK1GNL w Bp 16",
        "4k4/1+R5+B1/2+P+L+N+S3/9/9/9/3+s+n+l+p2/1+b5+r1/4K4 b PGS 25",
        "3rkr3/9/4G4/9/9/9/9/9/4K4 b P 1",
        "4k4/9/2b1S4/9/4K4/9/9/2R6/9 b Gp 1",
        "lnsg3nl/1r3kg2/p1pppp1pp/1p4p2/9/2P3P2/PP1PPP2P/1B3S1R1/LNSGK1GNL b P 18",
        "6knl/5gs2/6ppp/9/4+R4/9/PPP6/2SG5/LNK6 b B2p 45",
    ];

    for sfen in valid_sfens {
        let pos = Position::from_sfen(sfen).expect("valid test SFEN");
        let flipped = flip_position(&pos);

        // Black-perspective score negates strictly under 180-degree color swap:
        assert_eq!(
            evaluate_black(&pos),
            -evaluate_black(&flipped),
            "Black-perspective symmetry failed for SFEN {sfen}"
        );
        // Side-to-move perspective score is identical when side_to_move also flips:
        assert_eq!(
            evaluate(&pos),
            evaluate(&flipped),
            "Side-to-move symmetry failed for SFEN {sfen}"
        );

        // With side_to_move kept unchanged while swapping board/hands, side-to-move eval negates:
        let mut flipped_same_turn = flipped.clone();
        flipped_same_turn.side_to_move = pos.side_to_move;
        assert_eq!(
            evaluate(&pos),
            -evaluate(&flipped_same_turn),
            "Same-turn color-flip antisymmetry failed for SFEN {sfen}"
        );
    }
}

#[test]
fn material_advantage_and_promotion_produce_expected_score_differences() {
    // 1. Rook advantage: Black has an extra rook in hand
    let equal = Position::from_sfen("4k4/9/9/9/9/9/9/9/4K4 b - 1").unwrap();
    let extra_rook = Position::from_sfen("4k4/9/9/9/9/9/9/9/4K4 b R 1").unwrap();
    let rook_diff = evaluate_black(&extra_rook) - evaluate_black(&equal);
    assert!(
        rook_diff >= 900,
        "extra rook should yield >= 900 cp advantage, got {rook_diff}"
    );

    // 2. Promotion value: Pawn -> ProPawn (と), Rook -> Dragon (龍)
    let unpromoted_pawn = Position::from_sfen("4k4/9/4P4/9/9/9/9/9/4K4 b - 1").unwrap();
    let promoted_pawn = Position::from_sfen("4k4/9/4+P4/9/9/9/9/9/4K4 b - 1").unwrap();
    let tokin_diff = evaluate_black(&promoted_pawn) - evaluate_black(&unpromoted_pawn);
    assert!(
        tokin_diff >= 400,
        "promoting pawn to tokin should add >= 400 cp, got {tokin_diff}"
    );

    let rook_pos = Position::from_sfen("8k/9/4R4/9/9/9/9/9/4K4 b - 1").unwrap();
    let dragon_pos = Position::from_sfen("8k/9/4+R4/9/9/9/9/9/4K4 b - 1").unwrap();
    let dragon_diff = evaluate_black(&dragon_pos) - evaluate_black(&rook_pos);
    assert!(
        dragon_diff >= 200,
        "promoting rook to dragon should add >= 200 cp, got {dragon_diff}"
    );
}

#[test]
fn king_castle_shelter_and_major_piece_capture_affect_evaluation_sensibly() {
    // 1. Castled king with adjacent gold+silver shelter (Mino-like) vs bare exposed king in center
    let sheltered = Position::from_sfen("4k4/9/9/9/9/9/6PPP/6SK1/6G1L b - 1").unwrap();
    let exposed = Position::from_sfen("4k4/9/9/9/4K4/9/6PPP/6S2/6G1L b - 1").unwrap();
    let safety_diff = evaluate_black(&sheltered) - evaluate_black(&exposed);
    assert!(
        safety_diff >= 120,
        "sheltered castled king should outscore exposed center king by >= 120 cp, got {safety_diff}"
    );

    // Enemy major pieces aiming directly at the king zone should penalize king safety
    let threatened_king = Position::from_sfen("4k4/9/9/9/9/5b1r1/6PPP/6SK1/6G1L b - 1").unwrap();
    let safe_material_eq = Position::from_sfen("4k4/1b1r5/9/9/9/9/6PPP/6SK1/6G1L b - 1").unwrap();
    assert!(
        evaluate_black(&safe_material_eq) > evaluate_black(&threatened_king),
        "enemy major pieces attacking king zone should penalize king safety"
    );

    // 2. Capturing a free enemy rook swings Black-perspective score massively upward
    let mut pos = Position::from_sfen("4k4/9/9/9/4r4/9/9/4R4/4K4 b - 1").unwrap();
    let before = evaluate_black(&pos);
    let capture = pos.parse_usi_move("5h5e").unwrap();
    let undo = pos.make_move(capture);
    let after = evaluate_black(&pos);
    assert!(
        after - before >= 1800,
        "capturing free rook should swing evaluation by >= 1800 cp, before={before}, after={after}"
    );
    pos.unmake_move(capture, undo);
    assert_eq!(evaluate_black(&pos), before);

    // 3. Active open rook vs blocked rook (identical material and rank, differing only in open file)
    let blocked_rook = Position::from_sfen("4k4/9/9/9/9/9/P8/R1G6/G3K4 b - 1").unwrap();
    let open_rook = Position::from_sfen("4k4/9/9/9/9/9/1P7/R1G6/G3K4 b - 1").unwrap();
    let mob_diff = evaluate_black(&open_rook) - evaluate_black(&blocked_rook);
    assert!(
        mob_diff > 20,
        "open-file rook should score higher than blocked rook, diff={mob_diff}"
    );
}

#[test]
fn incremental_eval_matches_full_recomputation_across_move_trees() {
    fn verify_tree(pos: &mut Position, depth: u32) {
        let full = IncrementalEval::from_position(&pos.board, pos.hands);
        assert_eq!(
            pos.eval_state,
            full,
            "IncrementalEval mismatch at SFEN {}",
            pos.to_sfen()
        );
        // Also exercise evaluate() to ensure no debug_assert failure or panic
        let _ = evaluate(pos);

        if depth == 0 {
            return;
        }
        let moves = generate_legal_moves(pos);
        for mv in moves {
            let undo = pos.make_move(mv);
            verify_tree(pos, depth - 1);
            pos.unmake_move(mv, undo);
        }
    }

    let sfens = [
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",
        "lnsgk2nl/1r4gs1/p1pppp1pp/1p4p2/7P1/2P6/PP1PPPP1P/1B5R1/LNSGKGSNL b P 10",
        "4k4/4P4/9/9/9/9/9/9/4K4 b PLNSGBR 1",
        "4k4/1+R5+B1/9/9/4p4/9/9/1+b5+r1/4K4 w GSp 20",
    ];
    for sfen in sfens {
        let mut pos = Position::from_sfen(sfen).expect("valid test SFEN");
        verify_tree(&mut pos, 2);
    }
}
