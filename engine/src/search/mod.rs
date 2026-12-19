//! Search engine core: PVS, iterative deepening, quiescence, transposition table,
//! move ordering, MultiPV, and tactical mate solver.

pub mod alpha_beta;
pub mod limits;
pub mod mate;
pub mod multipv;
pub mod ordering;
pub mod quiescence;
pub mod tt;

pub use alpha_beta::Searcher;
pub use limits::{INF_SCORE, MATE_SCORE, MATE_THRESHOLD, MAX_PLY, SearchControl, SearchLimits};
pub use mate::{find_mate_in_1, find_mate_in_3};
pub use multipv::{PvLine, Score, SearchResult};
pub use tt::{DEFAULT_TT_MB, MAX_TT_MB, TranspositionTable};
