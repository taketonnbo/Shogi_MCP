//! Deterministic Zobrist hashing keys for O(1) incremental position hashing.

use std::sync::OnceLock;

use crate::types::{Color, PieceType, Square};

/// Maximum possible count of any single piece type in hand (18 pawns).
pub const MAX_HAND_COUNT: usize = 18;

/// Precomputed Zobrist random 64-bit keys.
pub struct ZobristTable {
    /// Keys for board pieces `[color][piece_type][square]`.
    pub piece_sq: [[[u64; Square::COUNT]; PieceType::COUNT]; 2],
    /// Keys for hand piece counts `[color][hand_index][count]` (`count = 0` is always `0`).
    pub hand: [[[u64; MAX_HAND_COUNT + 1]; PieceType::HAND_COUNT]; 2],
    /// Key XORed when side to move is White.
    pub side_to_move: u64,
}

static ZOBRIST: OnceLock<Box<ZobristTable>> = OnceLock::new();

/// Returns a reference to the globally initialized Zobrist key table.
#[inline]
#[must_use]
pub fn zobrist() -> &'static ZobristTable {
    ZOBRIST.get_or_init(|| Box::new(ZobristTable::new()))
}

/// Deterministic SplitMix64 PRNG for reproducible Zobrist keys across runs/platforms.
struct SplitMix64 {
    state: u64,
}

impl SplitMix64 {
    const fn new(seed: u64) -> Self {
        Self { state: seed }
    }

    fn next(&mut self) -> u64 {
        self.state = self.state.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.state;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
}

impl ZobristTable {
    fn new() -> Self {
        let mut rng = SplitMix64::new(0x5348_4F47_495F_4D43); // "SHOGI_MC"
        let mut piece_sq = [[[0u64; Square::COUNT]; PieceType::COUNT]; 2];
        let mut hand = [[[0u64; MAX_HAND_COUNT + 1]; PieceType::HAND_COUNT]; 2];

        for color_arr in &mut piece_sq {
            for pt_arr in color_arr {
                for key in pt_arr {
                    *key = rng.next();
                }
            }
        }
        for color_arr in &mut hand {
            for pt_arr in color_arr {
                // count == 0 stays 0 so empty hand contributes 0 to hash
                for key in pt_arr.iter_mut().skip(1) {
                    *key = rng.next();
                }
            }
        }
        let side_to_move = rng.next();

        Self {
            piece_sq,
            hand,
            side_to_move,
        }
    }

    /// Returns the Zobrist key for a piece on a square.
    #[inline]
    #[must_use]
    pub const fn piece_key(&self, color: Color, pt: PieceType, sq: Square) -> u64 {
        self.piece_sq[color.index()][pt.index()][sq.index()]
    }

    /// Returns the Zobrist key for a hand piece count (clamped to `MAX_HAND_COUNT`).
    #[inline]
    #[must_use]
    pub fn hand_key(&self, color: Color, pt: PieceType, count: u8) -> u64 {
        let Some(hand_idx) = pt.hand_index() else {
            return 0;
        };
        let clamped = usize::from(count).min(MAX_HAND_COUNT);
        self.hand[color.index()][hand_idx][clamped]
    }
}
