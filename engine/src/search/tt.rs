//! Fixed-size memory-bounded Transposition Table (CN-APP-006).

use std::mem::size_of;

use crate::search::limits::MATE_THRESHOLD;
use crate::types::Move;

/// Default transposition table size in MiB.
pub const DEFAULT_TT_MB: usize = 64;

/// Maximum permitted transposition table size in MiB (resource safety cap).
pub const MAX_TT_MB: usize = 256;

/// Bound classification for a stored transposition table score.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Bound {
    /// Empty / unused slot.
    None = 0,
    /// Exact minimax score (`alpha < score < beta`).
    Exact = 1,
    /// Lower bound (beta cutoff, fail-high: true score >= stored score).
    Lower = 2,
    /// Upper bound (fail-low: true score <= stored score).
    Upper = 3,
}

/// Compact 16-byte transposition table entry.
#[derive(Debug, Clone, Copy)]
#[repr(C)]
struct TtEntry {
    key: u64,
    best_move: Move,
    score: i16,
    depth: i8,
    bound_gen: u8, // low 2 bits = Bound, high 6 bits = generation
}

const _: () = assert!(size_of::<TtEntry>() == 16);

impl Default for TtEntry {
    fn default() -> Self {
        Self {
            key: 0,
            best_move: Move::NONE,
            score: 0,
            depth: 0,
            bound_gen: 0,
        }
    }
}

impl TtEntry {
    #[inline]
    fn bound(self) -> Bound {
        match self.bound_gen & 0x03 {
            1 => Bound::Exact,
            2 => Bound::Lower,
            3 => Bound::Upper,
            _ => Bound::None,
        }
    }

    #[inline]
    const fn generation(self) -> u8 {
        self.bound_gen >> 2
    }

    #[inline]
    const fn pack_bound_gen(bound: Bound, generation: u8) -> u8 {
        ((generation & 0x3F) << 2) | (bound as u8)
    }
}

/// Result of a successful transposition table lookup.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TtHit {
    /// Best move recorded at this position (`Move::NONE` if none).
    pub best_move: Move,
    /// Ply-adjusted score.
    pub score: i32,
    /// Remaining search depth when stored.
    pub depth: i8,
    /// Score bound type.
    pub bound: Bound,
}

/// Fixed-capacity, power-of-two sized Transposition Table bounded by a MiB memory budget.
pub struct TranspositionTable {
    entries: Vec<TtEntry>,
    mask: usize,
    generation: u8,
}

impl TranspositionTable {
    /// Allocates a transposition table whose footprint is `<= size_mb.clamp(1, MAX_TT_MB)` MiB.
    #[must_use]
    pub fn new(size_mb: usize) -> Self {
        let clamped_mb = size_mb.clamp(1, MAX_TT_MB);
        let max_bytes = clamped_mb * 1024 * 1024;
        let raw_count = (max_bytes / size_of::<TtEntry>()).max(1);
        // Largest power of two <= raw_count so memory never exceeds budget
        let capacity = 1usize << (usize::BITS - 1 - raw_count.leading_zeros());
        Self {
            entries: vec![TtEntry::default(); capacity],
            mask: capacity - 1,
            generation: 0,
        }
    }

    /// Returns the number of slots in the table.
    #[inline]
    #[must_use]
    pub fn capacity(&self) -> usize {
        self.entries.len()
    }

    /// Returns the exact heap memory footprint of the table in bytes.
    #[inline]
    #[must_use]
    pub fn memory_bytes(&self) -> usize {
        self.entries.len() * size_of::<TtEntry>()
    }

    /// Clears all entries and resets the generation counter.
    pub fn clear(&mut self) {
        self.entries.fill(TtEntry::default());
        self.generation = 0;
    }

    /// Advances the search generation (called once per root search).
    pub fn new_search(&mut self) {
        self.generation = self.generation.wrapping_add(1) & 0x3F;
    }

    /// Looks up `hash` in the table, adjusting mate scores relative to `ply`.
    #[inline]
    #[must_use]
    pub fn probe(&self, hash: u64, ply: usize) -> Option<TtHit> {
        let idx = (hash as usize) & self.mask;
        let entry = self.entries[idx];
        let bound = entry.bound();
        if bound == Bound::None || entry.key != hash {
            return None;
        }
        let score = score_from_tt(i32::from(entry.score), ply);
        Some(TtHit {
            best_move: entry.best_move,
            score,
            depth: entry.depth,
            bound,
        })
    }

    /// Stores a search result in the table using depth-and-generation replacement.
    #[inline]
    pub fn store(
        &mut self,
        hash: u64,
        depth: i8,
        bound: Bound,
        score: i32,
        best_move: Move,
        ply: usize,
    ) {
        let idx = (hash as usize) & self.mask;
        let existing = self.entries[idx];
        let replace = existing.bound() == Bound::None
            || existing.generation() != self.generation
            || depth >= existing.depth
            || (existing.key == hash && bound == Bound::Exact);

        if replace {
            let stored_move = if !best_move.is_none() {
                best_move
            } else if existing.key == hash {
                existing.best_move
            } else {
                Move::NONE
            };
            let tt_score = score_to_tt(score, ply).clamp(i32::from(i16::MIN), i32::from(i16::MAX));
            self.entries[idx] = TtEntry {
                key: hash,
                best_move: stored_move,
                score: tt_score as i16,
                depth,
                bound_gen: TtEntry::pack_bound_gen(bound, self.generation),
            };
        }
    }
}

#[inline]
const fn score_to_tt(score: i32, ply: usize) -> i32 {
    if score >= MATE_THRESHOLD {
        score + ply as i32
    } else if score <= -MATE_THRESHOLD {
        score - ply as i32
    } else {
        score
    }
}

#[inline]
const fn score_from_tt(score: i32, ply: usize) -> i32 {
    if score >= MATE_THRESHOLD {
        score - ply as i32
    } else if score <= -MATE_THRESHOLD {
        score + ply as i32
    } else {
        score
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::search::limits::MATE_SCORE;
    use crate::types::{PieceType, Square};

    #[test]
    fn tt_respects_memory_budget_and_roundtrips_mate_scores() {
        let mut tt = TranspositionTable::new(1);
        assert!(tt.memory_bytes() <= 1024 * 1024);
        assert!(tt.capacity().is_power_of_two());

        let mv = Move::new_drop(Square::from_usi("5e").unwrap(), PieceType::Gold);
        let mate_in_5_at_ply_3 = MATE_SCORE - 8;
        tt.store(0xDEAD_BEEF, 4, Bound::Exact, mate_in_5_at_ply_3, mv, 3);

        // Probed at ply 3 -> same score; probed at ply 5 -> adjusted by -2
        let hit3 = tt.probe(0xDEAD_BEEF, 3).expect("should hit");
        assert_eq!(hit3.score, MATE_SCORE - 8);
        assert_eq!(hit3.best_move, mv);

        let hit5 = tt.probe(0xDEAD_BEEF, 5).expect("should hit");
        assert_eq!(hit5.score, MATE_SCORE - 10);
    }
}
