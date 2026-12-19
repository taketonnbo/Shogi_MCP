//! Search core tests: mate-in-1/3/5 puzzles, tactical captures, MultiPV,
//! resource limits (nodes / movetime / stop flag / TT memory), and opening book.

use std::collections::HashSet;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use shogi_mcp_engine::movegen::generate_legal_moves;
use shogi_mcp_engine::position::Position;
use shogi_mcp_engine::search::{Score, SearchLimits, Searcher, find_mate_in_1};

#[test]
fn finds_mate_in_1_immediately() {
    // Classic head-gold mate: White king at 5a blocked by 4a/6a rooks, Black gold at 5c + G in hand.
    // G*5b is immediate mate in 1.
    let mut pos = Position::from_sfen("3rkr3/9/4G4/9/9/9/9/9/4K4 b G 1").unwrap();
    let mate1 = find_mate_in_1(&mut pos).expect("mate in 1 should be found");
    assert_eq!(mate1.to_usi(), "G*5b");

    let mut searcher = Searcher::new(4);
    let res = searcher.search(
        &pos,
        SearchLimits {
            max_depth: 4,
            max_nodes: None,
            max_time_ms: Some(2_000),
            multi_pv: 1,
            use_book: false,
        },
        Arc::new(AtomicBool::new(false)),
    );
    assert_eq!(res.best_move.map(|m| m.to_usi()).as_deref(), Some("G*5b"));
    assert_eq!(res.lines[0].score, Score::Mate(1));
}

#[test]
fn finds_mate_in_3_and_returns_legal_pv() {
    // Strict 3-ply mate (no mate-in-1):
    // White king at 1a, gold at 2b, lance at 1b, pawns at 1c/2c/3c; Black dragon at 4a + 2 Golds.
    // Line: 1. 4a3a  2. 2b2a  3. G*2b#
    let pos = Position::from_sfen("5+R2k/7gl/6ppp/9/9/9/9/9/4K4 b 2G 1").unwrap();
    let mut searcher = Searcher::new(4);
    let res = searcher.search(
        &pos,
        SearchLimits {
            max_depth: 5,
            max_nodes: None,
            max_time_ms: Some(3_000),
            multi_pv: 1,
            use_book: false,
        },
        Arc::new(AtomicBool::new(false)),
    );

    assert_eq!(res.lines[0].score, Score::Mate(3));
    assert_eq!(res.lines[0].pv.len(), 3);
    assert_eq!(res.best_move.map(|m| m.to_usi()).as_deref(), Some("4a3a"));
}

#[test]
fn finds_mate_in_5_via_pvs_and_check_extension() {
    // Strict 5-ply mate under mate-in-1 threat on Black's own king (forbidding quiet hisshi):
    // White king at 5a boxed in by rooks at 4a/6a and pawns at 4b/6b/4c/6c; Black gold at 5d;
    // White threatens immediate mate on Black king (5i) via 7h5h+ (backed by 5g gold) if Black fails to check.
    // Unique winning line: 1. G*5b  2. 5a5b  3. G*5c  4. 5b5a  5. G*5b#
    let pos = Position::from_sfen("3rkr3/3p1p3/3p1p3/4G4/9/9/4g4/2r6/4K4 b 3G 1").unwrap();
    let mut searcher = Searcher::new(8);
    let res = searcher.search(
        &pos,
        SearchLimits {
            max_depth: 6,
            max_nodes: None,
            max_time_ms: Some(5_000),
            multi_pv: 1,
            use_book: false,
        },
        Arc::new(AtomicBool::new(false)),
    );

    assert_eq!(
        res.best_move.map(|m| m.to_usi()).as_deref(),
        Some("G*5b"),
        "expected G*5b as mate-in-5 first move, got {:?}",
        res.lines
    );
    assert_eq!(
        res.lines[0].score,
        Score::Mate(5),
        "expected exact Mate(5), got {:?}",
        res.lines[0]
    );
}

#[test]
fn captures_undefended_major_piece_and_avoids_blunder() {
    // White rook hanging on 5e; Black rook on 5h can capture it cleanly (5h5e).
    let pos = Position::from_sfen("4k4/9/9/9/4r4/9/9/4R4/4K4 b - 1").unwrap();
    let mut searcher = Searcher::new(4);
    let res = searcher.search(
        &pos,
        SearchLimits::with_depth(3),
        Arc::new(AtomicBool::new(false)),
    );
    assert_eq!(res.best_move.map(|m| m.to_usi()).as_deref(), Some("5h5e"));
    assert!(
        matches!(res.lines[0].score, Score::Cp(cp) if cp > 800),
        "capturing free rook should evaluate strongly positive, got {:?}",
        res.lines[0].score
    );

    // Black rook on 5e is attacked by White pawn on 5d (defended by White gold on 5c):
    // Black must save the rook rather than playing a passive move or trading rook for pawn.
    let pos_escape = Position::from_sfen("4k4/9/4g4/4p4/4R4/9/9/9/4K4 b - 1").unwrap();
    let res_escape = searcher.search(
        &pos_escape,
        SearchLimits::with_depth(3),
        Arc::new(AtomicBool::new(false)),
    );
    let best = res_escape.best_move.expect("must return a legal move");
    assert_eq!(
        best.from_sq().map(|s| s.to_usi()).as_deref(),
        Some("5e"),
        "Black should move the attacked rook on 5e to safety, got {best}"
    );
    assert_ne!(
        best.to_sq().to_usi(),
        "5d",
        "Black must not blunder the rook into the defended 5d pawn"
    );
}

#[test]
fn multipv_returns_distinct_sorted_legal_candidates() {
    let pos = Position::startpos();
    let legal = generate_legal_moves(&pos);
    let mut searcher = Searcher::new(4);
    let res = searcher.search(
        &pos,
        SearchLimits {
            max_depth: 2,
            max_nodes: None,
            max_time_ms: Some(3_000),
            multi_pv: 3,
            use_book: false,
        },
        Arc::new(AtomicBool::new(false)),
    );

    assert_eq!(res.lines.len(), 3);
    let mut seen = HashSet::new();
    for (idx, line) in res.lines.iter().enumerate() {
        assert_eq!(line.rank, idx + 1);
        assert!(
            !line.pv.is_empty(),
            "PV must contain at least the root move"
        );
        let root_mv = line.pv[0];
        assert!(legal.contains(&root_mv), "PV root move must be legal");
        assert!(seen.insert(root_mv), "MultiPV candidates must be distinct");
        if idx > 0 {
            assert!(
                res.lines[idx - 1].raw_score >= line.raw_score,
                "MultiPV lines must be sorted descending by score"
            );
        }
    }

    // Position with only 1 legal move (forced king escape): requesting MultiPV=5 must return 1 line.
    let forced = Position::from_sfen("4k4/9/9/9/9/9/9/3g5/r3K4 b - 1").unwrap();
    let forced_legal = generate_legal_moves(&forced);
    let res_forced = searcher.search(
        &forced,
        SearchLimits {
            max_depth: 2,
            max_nodes: None,
            max_time_ms: Some(2_000),
            multi_pv: 5,
            use_book: false,
        },
        Arc::new(AtomicBool::new(false)),
    );
    assert_eq!(res_forced.lines.len(), forced_legal.len().min(5));
    for line in &res_forced.lines {
        assert!(forced_legal.contains(&line.pv[0]));
    }
}

#[test]
fn respects_node_time_stop_flag_and_memory_limits_without_hanging() {
    let pos = Position::startpos();
    let legal = generate_legal_moves(&pos);
    let mut searcher = Searcher::new(4);
    assert!(searcher.tt_memory_bytes() <= 4 * 1024 * 1024);

    // 1. Node limit
    let res_nodes = searcher.search(
        &pos,
        SearchLimits::with_nodes(400),
        Arc::new(AtomicBool::new(false)),
    );
    assert!(res_nodes.best_move.is_some_and(|m| legal.contains(&m)));
    assert!(res_nodes.nodes <= 2_000);

    // 2. Time limit
    let start = Instant::now();
    let res_time = searcher.search(
        &pos,
        SearchLimits {
            max_depth: 30,
            max_nodes: None,
            max_time_ms: Some(60),
            multi_pv: 1,
            use_book: false,
        },
        Arc::new(AtomicBool::new(false)),
    );
    assert!(res_time.best_move.is_some_and(|m| legal.contains(&m)));
    assert!(
        start.elapsed() < Duration::from_secs(2),
        "search must honor movetime without hanging"
    );

    // 3. External AtomicBool stop signal from another thread
    let stop = Arc::new(AtomicBool::new(false));
    let stop_trigger = Arc::clone(&stop);
    let handle = thread::spawn(move || {
        thread::sleep(Duration::from_millis(40));
        stop_trigger.store(true, Ordering::Relaxed);
    });

    let start_stop = Instant::now();
    let res_stop = searcher.search(
        &pos,
        SearchLimits {
            max_depth: 30,
            max_nodes: None,
            max_time_ms: Some(10_000),
            multi_pv: 1,
            use_book: false,
        },
        stop,
    );
    handle.join().expect("stopper thread should join cleanly");
    assert!(res_stop.best_move.is_some_and(|m| legal.contains(&m)));
    assert!(
        start_stop.elapsed() < Duration::from_secs(2),
        "search must abort promptly on AtomicBool stop flag"
    );

    // 4. Opening book hit on startpos when use_book=true and multi_pv=1
    let res_book = searcher.search(
        &pos,
        SearchLimits {
            max_depth: 4,
            max_nodes: None,
            max_time_ms: Some(1_000),
            multi_pv: 1,
            use_book: true,
        },
        Arc::new(AtomicBool::new(false)),
    );
    assert!(res_book.from_book);
    assert!(res_book.best_move.is_some_and(|m| legal.contains(&m)));
}

#[test]
fn checkmate_position_returns_none_best_move() {
    let pos = Position::from_sfen("4k4/4G4/4K4/9/9/9/9/9/9 w - 2").unwrap();
    let mut searcher = Searcher::new(1);
    let res = searcher.search(
        &pos,
        SearchLimits::with_depth(2),
        Arc::new(AtomicBool::new(false)),
    );
    assert_eq!(res.best_move, None);
    assert!(res.lines.is_empty());
}

#[test]
fn regression_pre_stopped_small_node_budget_pv_legality_and_repetition_mate_guard() {
    use shogi_mcp_engine::search::limits::{MAX_EVAL_SCORE, SearchControl, clamp_eval};
    use shogi_mcp_engine::search::{MAX_TT_MB, TranspositionTable, find_mate_in_3};

    // 1. Pre-set stop_flag returns legal fallback immediately with 0 nodes
    let start = Position::startpos();
    let start_legal = generate_legal_moves(&start);
    let mut searcher = Searcher::new(2);
    let res_pre_stop = searcher.search(
        &start,
        SearchLimits {
            max_depth: 6,
            max_nodes: None,
            max_time_ms: Some(5_000),
            multi_pv: 2,
            use_book: false,
        },
        Arc::new(AtomicBool::new(true)),
    );
    assert_eq!(res_pre_stop.nodes, 0);
    assert_eq!(res_pre_stop.lines.len(), 2);
    assert!(
        res_pre_stop
            .best_move
            .is_some_and(|m| start_legal.contains(&m))
    );

    // 2. Bounded node budget on a midgame position with many checking drops (no mate-in-3)
    // must still complete depth >= 1 (mate solver's sub-budget must not starve main search)
    let midgame = Position::from_sfen(
        "lnsg3nl/1r3kg2/p1pppp1pp/1p4p2/9/2P3P2/PP1PPP2P/1B3S1R1/LNSGK1GNL b GS 20",
    )
    .unwrap();
    let res_small_nodes = searcher.search(
        &midgame,
        SearchLimits::with_nodes(2_500),
        Arc::new(AtomicBool::new(false)),
    );
    assert!(
        res_small_nodes.depth >= 1,
        "depth-1 should complete under bounded node budget"
    );
    assert!(res_small_nodes.best_move.is_some());
    // Verify entire PV is legally playable step by step
    let mut trace_pos = midgame.clone();
    for &mv in &res_small_nodes.lines[0].pv {
        let step_legal = generate_legal_moves(&trace_pos);
        assert!(step_legal.contains(&mv), "PV contains illegal move {mv}");
        trace_pos.make_move(mv);
    }

    // 3. Static eval clamp and TT memory clamping bounds
    assert_eq!(clamp_eval(100_000), MAX_EVAL_SCORE);
    assert_eq!(clamp_eval(-100_000), -MAX_EVAL_SCORE);
    let tt_min = TranspositionTable::new(0);
    assert!(tt_min.memory_bytes() <= 1024 * 1024);
    assert!(tt_min.capacity() >= 1);
    const { assert!(MAX_TT_MB == 256) };

    // 4. Mate-in-3 solver must not treat a perpetual-check repetition line as forced mate
    let mut rep_pos = Position::from_sfen("2p1kp3/5R3/3GG4/9/9/9/9/9/4K4 b - 1").unwrap();
    let first = rep_pos.parse_usi_move("4b5b").unwrap();
    rep_pos.make_move(first);
    let cycle = ["5a6a", "5b6b", "6a5a", "6b5b"];
    for _ in 0..2 {
        for usi in cycle {
            let mv = rep_pos.parse_usi_move(usi).unwrap();
            rep_pos.make_move(mv);
        }
    }
    // Advance White's 3rd escape so Black's next 6b5b would trigger 4th perpetual check (foul!)
    for usi in ["5a6a", "5b6b", "6a5a"] {
        let mv = rep_pos.parse_usi_move(usi).unwrap();
        rep_pos.make_move(mv);
    }
    let limits = SearchLimits::with_nodes(5_000);
    let mut ctrl = SearchControl::new(&limits, Arc::new(AtomicBool::new(false)));
    let found = find_mate_in_3(&mut rep_pos, &mut ctrl);
    let foul_move = rep_pos.parse_usi_move("6b5b").unwrap();
    assert_ne!(
        found.as_ref().and_then(|pv| pv.first()).copied(),
        Some(foul_move),
        "mate solver must reject the perpetual-check repetition move 6b5b"
    );
    assert_eq!(
        found
            .as_ref()
            .and_then(|pv| pv.first())
            .map(|m| m.to_usi())
            .as_deref(),
        Some("5c5b"),
        "mate solver should still find the non-repeating genuine mate 5c5b"
    );
}
