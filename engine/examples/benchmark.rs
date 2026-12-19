//! Self-play benchmark comparing Ume (beginner) < Take (intermediate) < Matsu (advanced).
//!
//! Run with: `cargo run --release --example benchmark`

use std::sync::Arc;
use std::sync::atomic::AtomicBool;
use std::time::Instant;

use shogi_mcp_engine::eval::evaluate_black;
use shogi_mcp_engine::level::StrengthLevel;
use shogi_mcp_engine::movegen::generate_legal_moves;
use shogi_mcp_engine::position::{Position, RepetitionStatus};
use shogi_mcp_engine::search::Searcher;
use shogi_mcp_engine::types::Color;

#[derive(Debug, Default)]
struct MatchStats {
    a_wins: u32,
    b_wins: u32,
    draws: u32,
    total_moves: u64,
    total_time_ms: u128,
}

fn play_game(
    black_level: StrengthLevel,
    white_level: StrengthLevel,
    seed: u64,
    max_plies: u32,
) -> (Option<Color>, u32, u128) {
    let mut pos = Position::startpos();
    let mut black_searcher = Searcher::new(16);
    let mut white_searcher = Searcher::new(16);
    let start = Instant::now();

    for ply in 0..max_plies {
        if generate_legal_moves(&pos).is_empty() {
            return (
                Some(pos.side_to_move.opponent()),
                ply,
                start.elapsed().as_millis(),
            );
        }
        match pos.repetition_status() {
            RepetitionStatus::Draw => return (None, ply, start.elapsed().as_millis()),
            RepetitionStatus::PerpetualCheckLose => {
                return (
                    Some(pos.side_to_move.opponent()),
                    ply,
                    start.elapsed().as_millis(),
                );
            }
            RepetitionStatus::PerpetualCheckWin => {
                return (Some(pos.side_to_move), ply, start.elapsed().as_millis());
            }
            RepetitionStatus::None => {}
        }

        let (level, searcher) = match pos.side_to_move {
            Color::Black => (black_level, &mut black_searcher),
            Color::White => (white_level, &mut white_searcher),
        };
        let limits = level.build_limits(None, None, None, false, 1, true);
        let res = searcher.search(&pos, limits, Arc::new(AtomicBool::new(false)));
        let Some(mv) = level
            .select_move(&res.lines, seed ^ (u64::from(ply) * 0x9E37_79B9))
            .or(res.best_move)
        else {
            return (
                Some(pos.side_to_move.opponent()),
                ply,
                start.elapsed().as_millis(),
            );
        };
        pos.make_move(mv);
    }

    // Adjudicate long games by clear material+positional advantage (> 600 cp)
    let eval = evaluate_black(&pos);
    let winner = if eval > 600 {
        Some(Color::Black)
    } else if eval < -600 {
        Some(Color::White)
    } else {
        None
    };
    (winner, max_plies, start.elapsed().as_millis())
}

fn run_match(level_a: StrengthLevel, level_b: StrengthLevel, games: u32) -> MatchStats {
    let mut stats = MatchStats::default();
    for g in 0..games {
        let a_is_black = g % 2 == 0;
        let (black, white) = if a_is_black {
            (level_a, level_b)
        } else {
            (level_b, level_a)
        };
        let (winner, plies, elapsed_ms) = play_game(black, white, 2026_0000 + u64::from(g), 140);
        stats.total_moves += u64::from(plies);
        stats.total_time_ms += elapsed_ms;
        match winner {
            Some(c) if (c == Color::Black) == a_is_black => stats.a_wins += 1,
            Some(_) => stats.b_wins += 1,
            None => stats.draws += 1,
        }
    }
    stats
}

fn main() {
    let games = 6;
    println!("=== Shogi_MCP Engine Self-Play Benchmark ({games} games per match) ===");

    let take_vs_ume = run_match(StrengthLevel::Take, StrengthLevel::Ume, games);
    println!(
        "Take vs Ume  : Take={} Ume={} Draw={} (avg {} ms/move)",
        take_vs_ume.a_wins,
        take_vs_ume.b_wins,
        take_vs_ume.draws,
        take_vs_ume.total_time_ms / u128::from(take_vs_ume.total_moves.max(1))
    );

    let matsu_vs_take = run_match(StrengthLevel::Matsu, StrengthLevel::Take, games);
    println!(
        "Matsu vs Take: Matsu={} Take={} Draw={} (avg {} ms/move)",
        matsu_vs_take.a_wins,
        matsu_vs_take.b_wins,
        matsu_vs_take.draws,
        matsu_vs_take.total_time_ms / u128::from(matsu_vs_take.total_moves.max(1))
    );
}
