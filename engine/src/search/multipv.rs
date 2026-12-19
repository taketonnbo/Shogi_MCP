//! MultiPV structured search output types and mate/centipawn score conversion (CN-ENG-003).

use crate::search::limits::{MATE_SCORE, MATE_THRESHOLD};
use crate::types::Move;

/// Structured evaluation score returned by the search engine.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Score {
    /// Centipawn score from the side-to-move perspective.
    Cp(i32),
    /// Forced mate in N plies (positive = side to move mates in N plies,
    /// negative = side to move is mated in |N| plies).
    Mate(i32),
}

impl Score {
    /// Converts an internal search score into `Score::Cp` or `Score::Mate`.
    #[inline]
    #[must_use]
    pub const fn from_raw(raw: i32) -> Self {
        if raw >= MATE_THRESHOLD {
            let d = MATE_SCORE - raw;
            let plies = if d < 1 { 1 } else { d };
            Self::Mate(plies)
        } else if raw <= -MATE_THRESHOLD {
            let d = MATE_SCORE + raw;
            let plies = if d < 1 { 1 } else { d };
            Self::Mate(-plies)
        } else {
            Self::Cp(raw)
        }
    }

    /// Formats the score as a USI `score` token (`"cp 120"` or `"mate 3"`).
    #[must_use]
    pub fn to_usi_string(self) -> String {
        match self {
            Self::Cp(cp) => format!("cp {cp}"),
            Self::Mate(plies) => format!("mate {plies}"),
        }
    }
}

/// A single candidate line in a MultiPV search result.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PvLine {
    /// 1-based rank (`1` = best move, `2` = second best, ...).
    pub rank: usize,
    /// Structured centipawn or mate score.
    pub score: Score,
    /// Raw internal score used for deterministic sorting.
    pub raw_score: i32,
    /// Principal variation move sequence starting with the root candidate move.
    pub pv: Vec<Move>,
    /// Search depth reached for this line.
    pub depth: u8,
    /// Cumulative nodes searched when this line was produced.
    pub nodes: u64,
}

/// Complete structured outcome of a search invocation.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SearchResult {
    /// Selected best move (`None` if no legal moves exist, i.e., checkmate).
    pub best_move: Option<Move>,
    /// MultiPV candidate lines sorted from best (`rank = 1`) to worst.
    pub lines: Vec<PvLine>,
    /// Maximum completed iterative deepening depth.
    pub depth: u8,
    /// Total nodes visited.
    pub nodes: u64,
    /// Wall-clock duration in milliseconds.
    pub elapsed_ms: u64,
    /// Whether the result came directly from the built-in opening book.
    pub from_book: bool,
}
