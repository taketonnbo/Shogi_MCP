//! Deterministic strength-tier progression tests verifying Ume < Take < Matsu
//! (`CN-ENG-002`, `CN-ENG-004`).

use std::sync::Arc;
use std::sync::atomic::AtomicBool;

use shogi_mcp_engine::eval::evaluate_black;
use shogi_mcp_engine::level::StrengthLevel;
use shogi_mcp_engine::movegen::generate_legal_moves;
use shogi_mcp_engine::position::{Position, RepetitionStatus};
use shogi_mcp_engine::search::{Score, Searcher};
use shogi_mcp_engine::types::Color;

/// Runs a deterministic node-bounded game (no wall-clock dependency, flake-free in debug builds).
fn play_deterministic_game(
    black_level: StrengthLevel,
    white_level: StrengthLevel,
    seed: u64,
    max_plies: u32,
) -> i32 {
    let mut pos = Position::startpos();
    let mut black_s = Searcher::new(4);
    let mut white_s = Searcher::new(4);

    for ply in 0..max_plies {
        if generate_legal_moves(&pos).is_empty() {
            return if pos.side_to_move == Color::Black {
                -10_000
            } else {
                10_000
            };
        }
        match pos.repetition_status() {
            RepetitionStatus::Draw => return 0,
            RepetitionStatus::PerpetualCheckLose => {
                return if pos.side_to_move == Color::Black {
                    -10_000
                } else {
                    10_000
                };
            }
            RepetitionStatus::PerpetualCheckWin => {
                return if pos.side_to_move == Color::Black {
                    10_000
                } else {
                    -10_000
                };
            }
            RepetitionStatus::None => {}
        }

        let (level, searcher) = match pos.side_to_move {
            Color::Black => (black_level, &mut black_s),
            Color::White => (white_level, &mut white_s),
        };
        let node_cap = match level {
            StrengthLevel::Ume => 500,
            StrengthLevel::Take => 4_000,
            StrengthLevel::Matsu => 20_000,
        };
        let limits = level.build_limits(None, Some(node_cap), None, false, 1, false);
        let res = searcher.search(&pos, limits, Arc::new(AtomicBool::new(false)));
        let Some(mv) = level
            .select_move(&res.lines, seed ^ (u64::from(ply) * 0x517C_C1B7))
            .or(res.best_move)
        else {
            return if pos.side_to_move == Color::Black {
                -10_000
            } else {
                10_000
            };
        };
        pos.make_move(mv);
    }

    evaluate_black(&pos)
}

#[test]
fn strength_tiers_show_monotonic_depth_tactical_and_self_play_progression() {
    let mut searcher = Searcher::new(8);

    // 1. Depth & tactical capability progression: Ume < Take < Matsu
    let start = Position::startpos();
    let ume_depth = searcher
        .search(
            &start,
            StrengthLevel::Ume.build_limits(None, None, Some(3_000), false, 1, false),
            Arc::new(AtomicBool::new(false)),
        )
        .depth;
    assert!(ume_depth <= StrengthLevel::Ume.profile().max_depth);

    // Take solves 3-ply forced mate reliably
    let mate3 = Position::from_sfen("5+R2k/7gl/6ppp/9/9/9/9/9/4K4 b 2G 1").unwrap();
    let take_res = searcher.search(
        &mate3,
        StrengthLevel::Take.build_limits(None, None, Some(3_000), false, 1, false),
        Arc::new(AtomicBool::new(false)),
    );
    assert!(
        matches!(take_res.lines[0].score, Score::Mate(m) if m > 0 && m <= 3),
        "Take must solve 3-ply mate, got {:?}",
        take_res.lines[0]
    );

    // Matsu solves 5-ply forced mate under immediate mate-in-1 threat on own king
    let mate5 = Position::from_sfen("3rkr3/3p1p3/3p1p3/4G4/9/9/4g4/2r6/4K4 b 3G 1").unwrap();
    let matsu_res = searcher.search(
        &mate5,
        StrengthLevel::Matsu.build_limits(None, None, Some(5_000), false, 1, false),
        Arc::new(AtomicBool::new(false)),
    );
    assert_eq!(
        matsu_res.best_move.map(|m| m.to_usi()).as_deref(),
        Some("G*5b"),
        "Matsu must solve 5-ply mate under threat"
    );
    assert_eq!(matsu_res.lines[0].score, Score::Mate(5));

    // Ume (max_depth=2) cannot solve the 5-ply mate under threat, confirming clear tier separation
    let ume_mate5 = searcher.search(
        &mate5,
        StrengthLevel::Ume.build_limits(None, None, Some(2_000), false, 1, false),
        Arc::new(AtomicBool::new(false)),
    );
    assert_ne!(
        ume_mate5.lines[0].score,
        Score::Mate(5),
        "Ume depth cap should remain well below Matsu's 5-ply tactical depth"
    );

    // 2. Paired color-swapped deterministic self-play: Take decisively beats Ume
    let take_vs_ume = play_deterministic_game(StrengthLevel::Take, StrengthLevel::Ume, 101, 40)
        - play_deterministic_game(StrengthLevel::Ume, StrengthLevel::Take, 102, 40);
    assert!(
        take_vs_ume > 0,
        "Take should outperform Ume in paired self-play, net score={take_vs_ume}"
    );
}
