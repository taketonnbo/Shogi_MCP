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
