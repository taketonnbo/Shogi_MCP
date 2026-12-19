//! Three-tier engine strength presets: Ume (beginner), Take (intermediate), Matsu (advanced)
//! (`CN-ENG-002`, `CN-ENG-004`).

use crate::search::{PvLine, Score, SearchLimits};
use crate::types::Move;

/// Engine strength tier selectable via USI `StrengthLevel` option and GUI selector.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]
pub enum StrengthLevel {
    /// 梅（初級）: shallow search + deliberate evaluation noise for casual beginners.
    Ume,
    /// 竹（中級）: balanced tactical depth + light variety for club/intermediate players (default).
    #[default]
    Take,
    /// 松（上級）: full tactical search, mate solver, and opening book within resource limits.
    Matsu,
}

/// Internal search and move-selection profile for a `StrengthLevel`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LevelProfile {
    /// Maximum search depth cap for this tier.
    pub max_depth: u8,
    /// Node limit cap for this tier (keeps tiers clearly separated and resource-bounded).
    pub max_nodes: u64,
    /// Default wall-clock thinking time budget (ms) when `go` specifies no explicit time limit.
    pub default_movetime_ms: u64,
    /// Whether this tier uses the built-in opening book (when `OwnBook` is enabled).
    pub use_book: bool,
    /// Number of top root candidates evaluated when injecting move variety.
    pub candidate_pool: usize,
    /// Maximum centipawn jitter applied to candidate scores during move selection (`0` = deterministic best).
    pub noise_cp: i32,
    /// Maximum centipawn drop below the top move still eligible under jitter (prevents total blunders in Take).
    pub max_drop_cp: i32,
}

impl StrengthLevel {
    /// Canonical USI string identifier (`"ume"`, `"take"`, `"matsu"`).
    #[inline]
    #[must_use]
    pub const fn as_usi_str(self) -> &'static str {
        match self {
            Self::Ume => "ume",
            Self::Take => "take",
            Self::Matsu => "matsu",
        }
    }

    /// Parses a USI option value case-insensitively (`"ume"`, `"take"`, `"matsu"`).
    #[must_use]
    pub fn parse_usi(s: &str) -> Option<Self> {
        match s.trim().to_ascii_lowercase().as_str() {
            "ume" | "梅" => Some(Self::Ume),
            "take" | "竹" => Some(Self::Take),
            "matsu" | "松" => Some(Self::Matsu),
            _ => None,
        }
    }

    /// Returns the tuned search profile for this strength tier.
    #[inline]
    #[must_use]
    pub const fn profile(self) -> LevelProfile {
        match self {
            Self::Ume => LevelProfile {
                max_depth: 2,
                max_nodes: 800,
                default_movetime_ms: 150,
                use_book: false,
                candidate_pool: 4,
                noise_cp: 240,
                max_drop_cp: 420,
            },
            Self::Take => LevelProfile {
                max_depth: 4,
                max_nodes: 18_000,
                default_movetime_ms: 600,
                use_book: true,
                candidate_pool: 2,
                noise_cp: 30,
                max_drop_cp: 80,
            },
            Self::Matsu => LevelProfile {
                max_depth: 12,
                max_nodes: 300_000,
                default_movetime_ms: 2_000,
                use_book: true,
                candidate_pool: 1,
                noise_cp: 0,
                max_drop_cp: 0,
            },
        }
    }

    /// Builds effective `SearchLimits` combining this tier's profile with optional USI `go` overrides.
    #[must_use]
    pub fn build_limits(
        self,
        explicit_depth: Option<u8>,
        explicit_nodes: Option<u64>,
        explicit_movetime_ms: Option<u64>,
        infinite: bool,
        multi_pv: usize,
        own_book: bool,
    ) -> SearchLimits {
        let p = self.profile();

        let max_depth = match explicit_depth {
            Some(d) => d.clamp(1, 60),
            None if infinite => 60,
            None => p.max_depth,
        };

        let max_nodes = match explicit_nodes {
            Some(n) => Some(n.max(1)),
            None if infinite => None,
            None => Some(p.max_nodes),
        };

        let max_time_ms = if infinite {
            None
        } else {
            Some(explicit_movetime_ms.unwrap_or(p.default_movetime_ms))
        };

        // Ensure at least `candidate_pool` candidates are evaluated for noisy tiers (disabled in infinite analysis)
        let effective_multi_pv = multi_pv.max(1).max(if !infinite && p.noise_cp > 0 {
            p.candidate_pool
        } else {
            1
        });

        SearchLimits {
            max_depth,
            max_nodes,
            max_time_ms,
            multi_pv: effective_multi_pv,
            use_book: own_book && p.use_book && !infinite && multi_pv == 1,
        }
    }

    /// Selects a legal move from MultiPV `lines` according to this tier's jitter profile.
    ///
    /// Always returns a move from `lines` (never an illegal move). Forced winning mates are
    /// always played directly in `Take` and `Matsu`.
    #[must_use]
    pub fn select_move(self, lines: &[PvLine], rng_seed: u64) -> Option<Move> {
        let top = lines.first()?;
        let top_mv = top.pv.first().copied()?;
        let p = self.profile();

        if p.noise_cp <= 0 || lines.len() == 1 {
            return Some(top_mv);
        }

        // In Take/Matsu, never throw away a proven forced winning mate
        if self != Self::Ume && matches!(top.score, Score::Mate(m) if m > 0) {
            return Some(top_mv);
        }

        let mut rng = SplitMix64::new(rng_seed);
        let pool_len = lines.len().min(p.candidate_pool);
        let best_raw = top.raw_score;

        let mut chosen_mv = top_mv;
        let mut best_noisy = i32::MIN;

        for line in &lines[..pool_len] {
            let Some(&mv) = line.pv.first() else {
                continue;
            };
            // Do not pick catastrophic blunders outside `max_drop_cp` unless it's the top move
            if mv != top_mv && (best_raw - line.raw_score) > p.max_drop_cp {
                continue;
            }
            let span = i64::from(p.noise_cp) * 2 + 1;
            let jitter = ((rng.next() % (span as u64)) as i64 - i64::from(p.noise_cp)) as i32;
            let noisy = line.raw_score.saturating_add(jitter);
            if noisy > best_noisy {
                best_noisy = noisy;
                chosen_mv = mv;
            }
        }

        Some(chosen_mv)
    }
}

struct SplitMix64 {
    state: u64,
}

impl SplitMix64 {
    const fn new(seed: u64) -> Self {
        Self {
            state: seed ^ 0x9E37_79B9_7F4A_7C15,
        }
    }

    fn next(&mut self) -> u64 {
        self.state = self.state.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.state;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::types::{PieceType, Square};

    #[test]
    fn strength_level_parses_case_insensitively() {
        assert_eq!(StrengthLevel::parse_usi("ume"), Some(StrengthLevel::Ume));
        assert_eq!(StrengthLevel::parse_usi("TAKE"), Some(StrengthLevel::Take));
        assert_eq!(
            StrengthLevel::parse_usi("  Matsu "),
            Some(StrengthLevel::Matsu)
        );
        assert_eq!(StrengthLevel::parse_usi("unknown"), None);
        assert_eq!(StrengthLevel::default(), StrengthLevel::Take);
    }

    #[test]
    fn tier_profiles_scale_monotonically_from_ume_to_matsu() {
        let ume = StrengthLevel::Ume.profile();
        let take = StrengthLevel::Take.profile();
        let matsu = StrengthLevel::Matsu.profile();

        assert!(ume.max_depth < take.max_depth && take.max_depth < matsu.max_depth);
        assert!(ume.max_nodes < take.max_nodes && take.max_nodes < matsu.max_nodes);
        assert!(ume.noise_cp > take.noise_cp && take.noise_cp > matsu.noise_cp);
        assert_eq!(matsu.noise_cp, 0);
    }

    #[test]
    fn select_move_returns_legal_candidate_and_introduces_variety_for_ume() {
        let m1 = Move::new_drop(Square::from_usi("5e").unwrap(), PieceType::Gold);
        let m2 = Move::new_drop(Square::from_usi("5d").unwrap(), PieceType::Gold);
        let m3 = Move::new_drop(Square::from_usi("5c").unwrap(), PieceType::Gold);
        let lines = vec![
            PvLine {
                rank: 1,
                score: Score::Cp(50),
                raw_score: 50,
                pv: vec![m1],
                depth: 2,
                nodes: 100,
            },
            PvLine {
                rank: 2,
                score: Score::Cp(10),
                raw_score: 10,
                pv: vec![m2],
                depth: 2,
                nodes: 100,
            },
            PvLine {
                rank: 3,
                score: Score::Cp(-20),
                raw_score: -20,
                pv: vec![m3],
                depth: 2,
                nodes: 100,
            },
        ];

        // Matsu always picks top move
        for seed in 0..20 {
            assert_eq!(StrengthLevel::Matsu.select_move(&lines, seed), Some(m1));
        }

        // Ume varies across candidates when scores are close
        let mut picked_alt = false;
        for seed in 0..50 {
            let picked = StrengthLevel::Ume.select_move(&lines, seed).unwrap();
            assert!([m1, m2, m3].contains(&picked));
            if picked != m1 {
                picked_alt = true;
            }
        }
        assert!(picked_alt, "Ume should occasionally pick alternative moves");
    }

    #[test]
    fn take_tier_uses_opening_book_and_infinite_disables_book_and_depth_cap() {
        use crate::position::Position;
        use crate::search::Searcher;
        use std::sync::Arc;
        use std::sync::atomic::AtomicBool;

        // Take with OwnBook=true & MultiPV=1 should hit the built-in opening book on startpos
        let take_limits = StrengthLevel::Take.build_limits(None, None, None, false, 1, true);
        assert!(take_limits.use_book);
        let mut searcher = Searcher::new(2);
        let res = searcher.search(
            &Position::startpos(),
            take_limits,
            Arc::new(AtomicBool::new(false)),
        );
        assert!(
            res.from_book,
            "Take tier should use built-in opening book on startpos"
        );
        assert!(res.best_move.is_some());

        // Ume should NOT use book even when OwnBook=true
        let ume_limits = StrengthLevel::Ume.build_limits(None, None, None, false, 1, true);
        assert!(!ume_limits.use_book);

        // go infinite removes tier depth cap and disables book shortcut
        let inf_limits = StrengthLevel::Take.build_limits(None, None, None, true, 1, true);
        assert!(!inf_limits.use_book);
        assert_eq!(inf_limits.max_depth, 60);
        assert_eq!(inf_limits.max_nodes, None);
        assert_eq!(inf_limits.max_time_ms, None);
    }
}
