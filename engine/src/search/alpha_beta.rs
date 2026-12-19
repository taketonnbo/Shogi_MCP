//! Principal Variation Search (PVS) with Iterative Deepening, Transposition Table,
//! Null Move Pruning, Late Move Reductions, Check Extension, and MultiPV support.

use std::sync::Arc;
use std::sync::atomic::AtomicBool;

use crate::book;
use crate::eval::evaluate;
use crate::movegen::generate_legal_moves_into;
use crate::position::{Position, RepetitionStatus};
use crate::search::limits::{
    INF_SCORE, MATE_SCORE, MATE_THRESHOLD, MAX_PLY, SearchControl, SearchLimits, clamp_eval,
};
use crate::search::mate::find_mate_in_3;
use crate::search::multipv::{PvLine, Score, SearchResult};
use crate::search::ordering::MoveOrderer;
use crate::search::quiescence::qsearch;
use crate::search::tt::{Bound, DEFAULT_TT_MB, TranspositionTable};
use crate::types::{Move, PieceType};

/// Stateful Shogi search engine owning a fixed-size Transposition Table and move ordering tables.
pub struct Searcher {
    tt: TranspositionTable,
    orderer: MoveOrderer,
    pv_table: Vec<Vec<Move>>,
}

impl Default for Searcher {
    fn default() -> Self {
        Self::new(DEFAULT_TT_MB)
    }
}

impl Searcher {
    /// Creates a new `Searcher` with a transposition table bounded by `tt_mb` MiB.
    #[must_use]
    pub fn new(tt_mb: usize) -> Self {
        Self {
            tt: TranspositionTable::new(tt_mb),
            orderer: MoveOrderer::new(),
            pv_table: (0..=MAX_PLY).map(|_| Vec::with_capacity(MAX_PLY)).collect(),
        }
    }

    /// Resizes and clears the transposition table to fit within `tt_mb` MiB.
    pub fn resize_tt(&mut self, tt_mb: usize) {
        self.tt = TranspositionTable::new(tt_mb);
    }

    /// Clears transposition table and ordering history (called on `usinewgame`).
    pub fn clear(&mut self) {
        self.tt.clear();
        self.orderer = MoveOrderer::new();
    }

    /// Returns the exact heap memory usage of the transposition table in bytes.
    #[inline]
    #[must_use]
    pub fn tt_memory_bytes(&self) -> usize {
        self.tt.memory_bytes()
    }

    /// Runs a search on `pos` respecting `limits` and external `stop_flag`.
    pub fn search(
        &mut self,
        pos: &Position,
        limits: SearchLimits,
        stop_flag: Arc<AtomicBool>,
    ) -> SearchResult {
        self.search_with_callback(pos, limits, stop_flag, |_| {})
    }

    /// Runs a search on `pos`, invoking `on_iteration` after each completed iterative deepening depth.
    pub fn search_with_callback<F>(
        &mut self,
        pos: &Position,
        limits: SearchLimits,
        stop_flag: Arc<AtomicBool>,
        mut on_iteration: F,
    ) -> SearchResult
    where
        F: FnMut(&SearchResult),
    {
        let mut control = SearchControl::new(&limits, stop_flag);
        let mut work_pos = pos.clone();
        let multi_pv_req = limits.multi_pv.max(1);
        let max_depth = limits.max_depth.clamp(1, (MAX_PLY - 4) as u8);

        let mut root_moves = Vec::with_capacity(128);
        generate_legal_moves_into(&work_pos, &mut root_moves);

        // No legal moves => checkmate
        if root_moves.is_empty() {
            return SearchResult {
                best_move: None,
                lines: Vec::new(),
                depth: 0,
                nodes: 0,
                elapsed_ms: control.elapsed_ms(),
                from_book: false,
            };
        }

        // 1. Opening book lookup (returns up to `multi_pv_req` book candidates when `use_book` is enabled)
        if limits.use_book {
            let book_entries = book::lookup(&work_pos);
            if !book_entries.is_empty() {
                let lines: Vec<PvLine> = book_entries
                    .iter()
                    .take(multi_pv_req)
                    .enumerate()
                    .map(|(idx, entry)| PvLine {
                        rank: idx + 1,
                        score: Score::Cp(0),
                        raw_score: 0,
                        pv: vec![entry.mv],
                        depth: 0,
                        nodes: 0,
                    })
                    .collect();
                let result = SearchResult {
                    best_move: lines.first().and_then(|l| l.pv.first().copied()),
                    lines,
                    depth: 0,
                    nodes: 0,
                    elapsed_ms: control.elapsed_ms(),
                    from_book: true,
                };
                on_iteration(&result);
                return result;
            }
        }

        // 2. Fast forced mate-in-1 / mate-in-3 solver for single-PV play
        // Only run when depth budget >= 3 and node budget is ample, using an isolated sub-budget
        // so that mate-solver misses never starve depth-1 iterative deepening.
        let run_mate_solver = multi_pv_req == 1
            && max_depth >= 3
            && limits.max_nodes.is_none_or(|n| n >= 2_000)
            && !control.poll_stop();
        if run_mate_solver {
            let mate_node_cap = limits
                .max_nodes
                .map_or(20_000, |n| (n / 4).clamp(500, 20_000));
            let mut mate_control = control.sub_budget(mate_node_cap);
            let found = find_mate_in_3(&mut work_pos, &mut mate_control);
            control.add_nodes(mate_control.nodes());
            if let Some(mate_pv) = found {
                let plies = mate_pv.len() as i32;
                let raw_score = MATE_SCORE - plies;
                let best = mate_pv[0];
                let line = PvLine {
                    rank: 1,
                    score: Score::Mate(plies),
                    raw_score,
                    pv: sanitize_pv(&work_pos, &mate_pv),
                    depth: plies as u8,
                    nodes: control.nodes(),
                };
                let result = SearchResult {
                    best_move: Some(best),
                    lines: vec![line],
                    depth: plies as u8,
                    nodes: control.nodes(),
                    elapsed_ms: control.elapsed_ms(),
                    from_book: false,
                };
                on_iteration(&result);
                return result;
            }
        }

        self.tt.new_search();
        self.orderer.prepare_new_search();

        let effective_multi_pv = multi_pv_req.min(root_moves.len());

        // Safe fallback in case stop_flag or 0ms limit aborts before depth 1 finishes
        let mut best_lines: Vec<PvLine> = root_moves
            .iter()
            .take(effective_multi_pv)
            .enumerate()
            .map(|(idx, &mv)| PvLine {
                rank: idx + 1,
                score: Score::Cp(0),
                raw_score: 0,
                pv: vec![mv],
                depth: 0,
                nodes: 0,
            })
            .collect();
        let mut completed_depth = 0u8;

        // 3. Iterative deepening loop
        for depth in 1..=max_depth {
            if control.poll_stop() {
                break;
            }

            let mut iter_lines: Vec<PvLine> = Vec::with_capacity(effective_multi_pv);
            let mut excluded: Vec<Move> = Vec::with_capacity(effective_multi_pv);
            let mut depth_completed = true;

            for pv_idx in 0..effective_multi_pv {
                let hint_move = best_lines
                    .get(pv_idx)
                    .and_then(|l| l.pv.first().copied())
                    .unwrap_or(Move::NONE);

                let root_result = self.search_root_single(
                    &mut work_pos,
                    &root_moves,
                    &excluded,
                    hint_move,
                    depth,
                    &mut control,
                );

                if control.is_aborted() {
                    depth_completed = false;
                    // On depth 1, salvage any partial lines already completed
                    if depth == 1
                        && let Some((best_mv, raw_score, pv)) = root_result
                        && !excluded.contains(&best_mv)
                    {
                        excluded.push(best_mv);
                        iter_lines.push(PvLine {
                            rank: pv_idx + 1,
                            score: Score::from_raw(raw_score),
                            raw_score,
                            pv,
                            depth,
                            nodes: control.nodes(),
                        });
                    }
                    break;
                }

                if let Some((best_mv, raw_score, pv)) = root_result {
                    excluded.push(best_mv);
                    iter_lines.push(PvLine {
                        rank: pv_idx + 1,
                        score: Score::from_raw(raw_score),
                        raw_score,
                        pv,
                        depth,
                        nodes: control.nodes(),
                    });
                } else {
                    break;
                }
            }

            if !iter_lines.is_empty() && (depth_completed || depth == 1) {
                iter_lines.sort_by_key(|a| std::cmp::Reverse(a.raw_score));
                for (i, line) in iter_lines.iter_mut().enumerate() {
                    line.rank = i + 1;
                }
                // Fill up to effective_multi_pv if depth 1 aborted partway through MultiPV
                if iter_lines.len() < effective_multi_pv {
                    for &mv in &root_moves {
                        if iter_lines.len() >= effective_multi_pv {
                            break;
                        }
                        if !iter_lines.iter().any(|l| l.pv.first() == Some(&mv)) {
                            let rank = iter_lines.len() + 1;
                            iter_lines.push(PvLine {
                                rank,
                                score: Score::Cp(0),
                                raw_score: -INF_SCORE + 1,
                                pv: vec![mv],
                                depth: 0,
                                nodes: control.nodes(),
                            });
                        }
                    }
                }
                for line in &mut iter_lines {
                    line.pv = sanitize_pv(&work_pos, &line.pv);
                }
                best_lines = iter_lines;
                if depth_completed {
                    completed_depth = depth;
                    let snapshot = SearchResult {
                        best_move: best_lines.first().and_then(|l| l.pv.first().copied()),
                        lines: best_lines.clone(),
                        depth: completed_depth,
                        nodes: control.nodes(),
                        elapsed_ms: control.elapsed_ms(),
                        from_book: false,
                    };
                    on_iteration(&snapshot);

                    // Early exit if a winning forced mate is proven for single-PV
                    // (Never stop early on a negative mate score: deeper search may find a counter-mate.)
                    if effective_multi_pv == 1
                        && let Some(top) = best_lines.first()
                        && matches!(top.score, Score::Mate(m) if m > 0)
                    {
                        break;
                    }
                }
            }

            if !depth_completed {
                break;
            }
        }

        // Sanitize all PV move sequences to guarantee 100% legality (CN-ENG-INV-001)
        for line in &mut best_lines {
            line.pv = sanitize_pv(&work_pos, &line.pv);
        }

        SearchResult {
            best_move: best_lines.first().and_then(|l| l.pv.first().copied()),
            lines: best_lines,
            depth: completed_depth,
            nodes: control.nodes(),
            elapsed_ms: control.elapsed_ms(),
            from_book: false,
        }
    }

    /// Searches all root moves not in `excluded` at `depth`, returning `(best_move, score, pv)`.
    fn search_root_single(
        &mut self,
        pos: &mut Position,
        root_moves: &[Move],
        excluded: &[Move],
        hint_move: Move,
        depth: u8,
        control: &mut SearchControl,
    ) -> Option<(Move, i32, Vec<Move>)> {
        let mut candidates: Vec<Move> = root_moves
            .iter()
            .copied()
            .filter(|mv| !excluded.contains(mv))
            .collect();
        if candidates.is_empty() {
            return None;
        }

        let tt_hint = if !hint_move.is_none() && candidates.contains(&hint_move) {
            hint_move
        } else {
            self.tt
                .probe(pos.hash, 0)
                .map_or(Move::NONE, |hit| hit.best_move)
        };
        self.orderer
            .sort_moves(pos.side_to_move, &mut candidates, tt_hint, 0);

        let mut alpha = -INF_SCORE;
        let beta = INF_SCORE;
        let mut best_move = candidates[0];
        let mut best_score = -INF_SCORE;
        let mut best_pv = vec![best_move];

        for (idx, mv) in candidates.into_iter().enumerate() {
            self.pv_table[1].clear();
            let undo = pos.make_move(mv);

            let score = if idx == 0 {
                -self.negamax(pos, depth - 1, -beta, -alpha, 1, true, control)
            } else {
                let s = -self.negamax(pos, depth - 1, -alpha - 1, -alpha, 1, true, control);
                if s > alpha && !control.is_aborted() {
                    self.pv_table[1].clear();
                    -self.negamax(pos, depth - 1, -beta, -alpha, 1, true, control)
                } else {
                    s
                }
            };

            pos.unmake_move(mv, undo);

            if control.is_aborted() {
                return if idx > 0 {
                    Some((best_move, best_score, best_pv))
                } else {
                    None
                };
            }

            if score > best_score {
                best_score = score;
                best_move = mv;
                best_pv.clear();
                best_pv.push(mv);
                best_pv.extend_from_slice(&self.pv_table[1]);
                if score > alpha {
                    alpha = score;
                }
            }
        }

        if excluded.is_empty() {
            self.tt.store(
                pos.hash,
                depth as i8,
                Bound::Exact,
                best_score,
                best_move,
                0,
            );
        }

        Some((best_move, best_score, best_pv))
    }

    #[allow(clippy::too_many_arguments)]
    fn negamax(
        &mut self,
        pos: &mut Position,
        mut depth: u8,
        mut alpha: i32,
        beta: i32,
        ply: usize,
        allow_null: bool,
        control: &mut SearchControl,
    ) -> i32 {
        self.pv_table[ply].clear();

        if control.tick_node() {
            return 0;
        }

        // Repetition / perpetual check detection
        match pos.repetition_status() {
            RepetitionStatus::Draw => return 0,
            RepetitionStatus::PerpetualCheckLose => return -(MATE_SCORE - ply as i32),
            RepetitionStatus::PerpetualCheckWin => return MATE_SCORE - ply as i32,
            RepetitionStatus::None => {}
        }

        if ply >= MAX_PLY - 1 {
            return clamp_eval(evaluate(pos));
        }

        let in_check = pos.in_check();
        // Check extension: extend depth by 1 when in check (bounded by MAX_PLY)
        if in_check && ply < MAX_PLY - 6 {
            depth = depth.saturating_add(1);
        }

        if depth == 0 {
            return qsearch(pos, alpha, beta, ply, 0, control);
        }

        let is_pv = beta - alpha > 1;
        let orig_alpha = alpha;

        // Transposition Table probe
        let mut tt_move = Move::NONE;
        if let Some(hit) = self.tt.probe(pos.hash, ply) {
            tt_move = hit.best_move;
            if !is_pv && hit.depth >= depth as i8 {
                match hit.bound {
                    Bound::Exact => return hit.score,
                    Bound::Lower if hit.score >= beta => return hit.score,
                    Bound::Upper if hit.score <= alpha => return hit.score,
                    _ => {}
                }
            }
        }

        // Null Move Pruning (only on non-PV, non-check, non-mate-window nodes with sufficient material)
        if allow_null
            && !is_pv
            && !in_check
            && depth >= 3
            && beta.abs() < MATE_THRESHOLD
            && has_non_king_material(pos)
            && evaluate(pos) >= beta
        {
            let r = if depth >= 6 { 3 } else { 2 };
            let next_depth = depth.saturating_sub(1 + r);
            let prev_hash = pos.make_null_move();
            let null_score =
                -self.negamax(pos, next_depth, -beta, -beta + 1, ply + 1, false, control);
            pos.unmake_null_move(prev_hash);

            if control.is_aborted() {
                return 0;
            }
            if null_score >= beta && null_score < MATE_THRESHOLD {
                return beta;
            }
        }

        let mut moves = Vec::with_capacity(96);
        generate_legal_moves_into(pos, &mut moves);

        if moves.is_empty() {
            return -(MATE_SCORE - ply as i32);
        }

        self.orderer
            .sort_moves(pos.side_to_move, &mut moves, tt_move, ply);

        let mut best_move = moves[0];
        let mut best_score = -INF_SCORE;
        let us = pos.side_to_move;

        for (move_idx, mv) in moves.into_iter().enumerate() {
            self.pv_table[ply + 1].clear();
            let undo = pos.make_move(mv);
            let gives_check = pos.in_check();

            let score = if move_idx == 0 {
                -self.negamax(pos, depth - 1, -beta, -alpha, ply + 1, true, control)
            } else {
                // Late Move Reductions (LMR) for quiet late moves
                let can_reduce = depth >= 3
                    && move_idx >= 3
                    && !in_check
                    && !gives_check
                    && mv.captured().is_none()
                    && !mv.is_promote()
                    && !self.orderer.is_killer(mv, ply);

                let reduction = if can_reduce {
                    if move_idx >= 8 && depth >= 5 { 2 } else { 1 }
                } else {
                    0
                };

                let reduced_depth = (depth - 1).saturating_sub(reduction);
                let mut s = -self.negamax(
                    pos,
                    reduced_depth,
                    -alpha - 1,
                    -alpha,
                    ply + 1,
                    true,
                    control,
                );

                // Re-search at full depth with zero window if reduced search beat alpha
                if reduction > 0 && s > alpha && !control.is_aborted() {
                    self.pv_table[ply + 1].clear();
                    s = -self.negamax(pos, depth - 1, -alpha - 1, -alpha, ply + 1, true, control);
                }

                // Re-search with full window if PVS zero-window failed high inside (alpha, beta)
                if s > alpha && s < beta && !control.is_aborted() {
                    self.pv_table[ply + 1].clear();
                    s = -self.negamax(pos, depth - 1, -beta, -alpha, ply + 1, true, control);
                }
                s
            };

            pos.unmake_move(mv, undo);

            if control.is_aborted() {
                return 0;
            }

            if score > best_score {
                best_score = score;
                best_move = mv;

                if score > alpha {
                    alpha = score;

                    // Update triangular PV table safely without borrow conflicts
                    let child_pv = self.pv_table[ply + 1].clone();
                    self.pv_table[ply].clear();
                    self.pv_table[ply].push(mv);
                    self.pv_table[ply].extend_from_slice(&child_pv);

                    if alpha >= beta {
                        self.orderer.record_cutoff(us, mv, ply, depth);
                        break;
                    }
                }
            }
        }

        let bound = if best_score <= orig_alpha {
            Bound::Upper
        } else if best_score >= beta {
            Bound::Lower
        } else {
            Bound::Exact
        };
        self.tt
            .store(pos.hash, depth as i8, bound, best_score, best_move, ply);

        best_score
    }
}

/// Returns `true` if the side to move has non-king pieces on the board or in hand
/// (guard against zugzwang in Null Move Pruning).
#[inline]
fn has_non_king_material(pos: &Position) -> bool {
    let us = pos.side_to_move;
    if !pos.hand(us).is_empty() {
        return true;
    }
    let own = pos.board.color_bb(us);
    let kings = pos.board.piece_bb(us, PieceType::King);
    (own ^ kings).count() >= 2
}

/// Verifies every move in `pv` against legal moves from `root_pos`, truncating at any mismatch.
fn sanitize_pv(root_pos: &Position, pv: &[Move]) -> Vec<Move> {
    let mut pos = root_pos.clone();
    let mut clean = Vec::with_capacity(pv.len());
    let mut legal = Vec::with_capacity(96);
    for &mv in pv {
        legal.clear();
        generate_legal_moves_into(&pos, &mut legal);
        if !legal.contains(&mv) {
            break;
        }
        clean.push(mv);
        pos.make_move(mv);
    }
    clean
}
