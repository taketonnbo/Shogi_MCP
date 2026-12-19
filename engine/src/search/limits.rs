//! Search limits, score constants, and time/node/abort control (CN-ENG-004).

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

/// Maximum search ply supported by PV tables, killer tables, and mate scoring.
pub const MAX_PLY: usize = 64;

/// Infinity sentinel score (strictly above any mate score).
pub const INF_SCORE: i32 = 30_000;

/// Base checkmate score; mate in `ply` half-moves is `MATE_SCORE - ply`.
pub const MATE_SCORE: i32 = 29_000;

/// Threshold above which a score represents a forced mate (`|score| >= MATE_THRESHOLD`).
pub const MATE_THRESHOLD: i32 = 28_000;

/// Maximum magnitude allowed for static (non-mate) evaluation scores so they never collide
/// with the forced-mate score band (`±MATE_THRESHOLD`).
pub const MAX_EVAL_SCORE: i32 = MATE_THRESHOLD - 1_000;

/// Clamps a static evaluation score into `[-MAX_EVAL_SCORE, MAX_EVAL_SCORE]`.
#[inline]
#[must_use]
pub const fn clamp_eval(score: i32) -> i32 {
    if score > MAX_EVAL_SCORE {
        MAX_EVAL_SCORE
    } else if score < -MAX_EVAL_SCORE {
        -MAX_EVAL_SCORE
    } else {
        score
    }
}

/// Resource and termination constraints for a single search invocation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SearchLimits {
    /// Maximum iterative deepening depth (`1..=MAX_PLY`).
    pub max_depth: u8,
    /// Optional hard node limit.
    pub max_nodes: Option<u64>,
    /// Optional hard wall-clock time limit in milliseconds.
    pub max_time_ms: Option<u64>,
    /// Number of principal variations to compute (clamped to >= 1).
    pub multi_pv: usize,
    /// Whether to consult the built-in opening book before searching.
    pub use_book: bool,
}

impl Default for SearchLimits {
    fn default() -> Self {
        Self {
            max_depth: 12,
            max_nodes: None,
            max_time_ms: Some(1_000),
            multi_pv: 1,
            use_book: true,
        }
    }
}

impl SearchLimits {
    /// Limits configured for fixed depth search.
    #[must_use]
    pub fn with_depth(depth: u8) -> Self {
        Self {
            max_depth: depth.clamp(1, MAX_PLY as u8),
            max_nodes: None,
            max_time_ms: None,
            multi_pv: 1,
            use_book: false,
        }
    }

    /// Limits configured for fixed wall-clock movetime in milliseconds.
    #[must_use]
    pub fn with_movetime(ms: u64) -> Self {
        Self {
            max_depth: MAX_PLY as u8,
            max_nodes: None,
            max_time_ms: Some(ms),
            multi_pv: 1,
            use_book: true,
        }
    }

    /// Limits configured for fixed node count.
    #[must_use]
    pub fn with_nodes(nodes: u64) -> Self {
        Self {
            max_depth: MAX_PLY as u8,
            max_nodes: Some(nodes),
            max_time_ms: None,
            multi_pv: 1,
            use_book: false,
        }
    }
}

/// Runtime search monitor enforcing node limit, wall-clock time limit, and external stop flag.
pub struct SearchControl {
    start: Instant,
    max_nodes: Option<u64>,
    max_time_ms: Option<u64>,
    stop_flag: Arc<AtomicBool>,
    nodes: u64,
    aborted: bool,
}

impl SearchControl {
    /// Creates a new `SearchControl` starting the timer immediately.
    #[must_use]
    pub fn new(limits: &SearchLimits, stop_flag: Arc<AtomicBool>) -> Self {
        Self {
            start: Instant::now(),
            max_nodes: limits.max_nodes,
            max_time_ms: limits.max_time_ms,
            stop_flag,
            nodes: 0,
            aborted: false,
        }
    }

    /// Increments the visited node counter and periodically polls time/stop conditions.
    /// Returns `true` if search must abort immediately.
    #[inline]
    pub fn tick_node(&mut self) -> bool {
        self.nodes += 1;
        if self.aborted {
            return true;
        }
        if let Some(limit) = self.max_nodes
            && self.nodes >= limit
        {
            self.aborted = true;
            return true;
        }
        // Poll wall clock and atomic stop flag every 1024 nodes for minimal overhead
        if (self.nodes & 1023) == 0 {
            return self.poll_stop();
        }
        false
    }

    /// Immediately polls atomic stop flag and wall-clock time limit.
    #[inline]
    pub fn poll_stop(&mut self) -> bool {
        if self.aborted {
            return true;
        }
        if self.stop_flag.load(Ordering::Relaxed) {
            self.aborted = true;
            return true;
        }
        if let Some(limit_ms) = self.max_time_ms
            && self.elapsed_ms() >= limit_ms
        {
            self.aborted = true;
            return true;
        }
        false
    }

    /// Returns `true` if search has been aborted by limit or external stop signal.
    #[inline]
    #[must_use]
    pub const fn is_aborted(&self) -> bool {
        self.aborted
    }

    /// Creates a child `SearchControl` sharing the same start time and stop flag
    /// with a capped node budget (used for bounded auxiliary solvers like mate-in-3).
    #[must_use]
    pub fn sub_budget(&self, max_sub_nodes: u64) -> Self {
        let effective_nodes = match self.max_nodes {
            Some(total) => total.saturating_sub(self.nodes).min(max_sub_nodes),
            None => max_sub_nodes,
        };
        Self {
            start: self.start,
            max_nodes: Some(effective_nodes.max(1)),
            max_time_ms: self.max_time_ms,
            stop_flag: Arc::clone(&self.stop_flag),
            nodes: 0,
            aborted: false,
        }
    }

    /// Adds nodes visited by a sub-budgeted auxiliary solver into the total counter.
    #[inline]
    pub fn add_nodes(&mut self, extra: u64) {
        self.nodes = self.nodes.saturating_add(extra);
    }

    /// Returns total nodes visited so far.
    #[inline]
    #[must_use]
    pub const fn nodes(&self) -> u64 {
        self.nodes
    }

    /// Returns elapsed wall-clock time in milliseconds since search started.
    #[inline]
    #[must_use]
    pub fn elapsed_ms(&self) -> u64 {
        self.start.elapsed().as_millis().min(u128::from(u64::MAX)) as u64
    }
}
