//! 128-bit bitboard representation (`u128`) and precomputed attack/line tables.
//!
//! Each square `sq` (`0..81`) maps to bit `1u128 << sq.index()`, where
//! `sq.index() = (file - 1) * 9 + (rank - 1)`.

use std::ops::{BitAnd, BitAndAssign, BitOr, BitOrAssign, BitXor, BitXorAssign, Not};
use std::sync::OnceLock;

use crate::types::{Color, PieceType, Square};

/// Mask of all 81 valid squares on the Shogi board.
pub const ALL_SQUARES_MASK: u128 = (1u128 << 81) - 1;

/// 128-bit bitboard representing a subset of the 81 Shogi squares.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Hash)]
pub struct Bitboard(u128);

impl Bitboard {
    /// Empty bitboard.
    pub const EMPTY: Self = Self(0);

    /// Bitboard with all 81 squares set.
    pub const ALL: Self = Self(ALL_SQUARES_MASK);

    /// Constructs a bitboard from raw bits (masked to 81 bits).
    #[inline]
    #[must_use]
    pub const fn from_raw(raw: u128) -> Self {
        Self(raw & ALL_SQUARES_MASK)
    }

    /// Returns the raw `u128` bitmask.
    #[inline]
    #[must_use]
    pub const fn raw(self) -> u128 {
        self.0
    }

    /// Constructs a bitboard with a single square set.
    #[inline]
    #[must_use]
    pub const fn from_square(sq: Square) -> Self {
        Self(1u128 << sq.index())
    }

    /// Returns `true` if no bits are set.
    #[inline]
    #[must_use]
    pub const fn is_empty(self) -> bool {
        self.0 == 0
    }

    /// Returns `true` if at least one bit is set.
    #[inline]
    #[must_use]
    pub const fn is_non_empty(self) -> bool {
        self.0 != 0
    }

    /// Returns the number of set squares.
    #[inline]
    #[must_use]
    pub const fn count(self) -> u32 {
        self.0.count_ones()
    }

    /// Returns `true` if `sq` is set in this bitboard.
    #[inline]
    #[must_use]
    pub const fn contains(self, sq: Square) -> bool {
        (self.0 & (1u128 << sq.index())) != 0
    }

    /// Sets the bit for `sq`.
    #[inline]
    pub fn set(&mut self, sq: Square) {
        self.0 |= 1u128 << sq.index();
    }

    /// Clears the bit for `sq`.
    #[inline]
    pub fn clear(&mut self, sq: Square) {
        self.0 &= !(1u128 << sq.index());
    }

    /// Toggles the bit for `sq`.
    #[inline]
    pub fn toggle(&mut self, sq: Square) {
        self.0 ^= 1u128 << sq.index();
    }

    /// Returns the least significant set square without modifying this bitboard.
    #[inline]
    #[must_use]
    pub const fn lsb(self) -> Option<Square> {
        if self.0 == 0 {
            None
        } else {
            Some(Square::from_index_unchecked(
                self.0.trailing_zeros() as usize
            ))
        }
    }

    /// Pops and returns the least significant set square.
    #[inline]
    pub fn pop_lsb(&mut self) -> Option<Square> {
        if self.0 == 0 {
            None
        } else {
            let idx = self.0.trailing_zeros() as usize;
            self.0 &= self.0 - 1;
            Some(Square::from_index_unchecked(idx))
        }
    }

    /// Iterates over all set squares in ascending index order.
    #[inline]
    #[must_use]
    pub const fn iter(self) -> BitboardIter {
        BitboardIter(self)
    }
}

/// Iterator over set squares in a `Bitboard`.
#[derive(Debug, Clone, Copy)]
pub struct BitboardIter(Bitboard);

impl Iterator for BitboardIter {
    type Item = Square;

    #[inline]
    fn next(&mut self) -> Option<Self::Item> {
        self.0.pop_lsb()
    }

    #[inline]
    fn size_hint(&self) -> (usize, Option<usize>) {
        let n = self.0.count() as usize;
        (n, Some(n))
    }
}

impl ExactSizeIterator for BitboardIter {}

impl IntoIterator for Bitboard {
    type Item = Square;
    type IntoIter = BitboardIter;

    #[inline]
    fn into_iter(self) -> Self::IntoIter {
        self.iter()
    }
}

impl BitOr for Bitboard {
    type Output = Self;
    #[inline]
    fn bitor(self, rhs: Self) -> Self::Output {
        Self(self.0 | rhs.0)
    }
}

impl BitOrAssign for Bitboard {
    #[inline]
    fn bitor_assign(&mut self, rhs: Self) {
        self.0 |= rhs.0;
    }
}

impl BitAnd for Bitboard {
    type Output = Self;
    #[inline]
    fn bitand(self, rhs: Self) -> Self::Output {
        Self(self.0 & rhs.0)
    }
}

impl BitAndAssign for Bitboard {
    #[inline]
    fn bitand_assign(&mut self, rhs: Self) {
        self.0 &= rhs.0;
    }
}

impl BitXor for Bitboard {
    type Output = Self;
    #[inline]
    fn bitxor(self, rhs: Self) -> Self::Output {
        Self(self.0 ^ rhs.0)
    }
}

impl BitXorAssign for Bitboard {
    #[inline]
    fn bitxor_assign(&mut self, rhs: Self) {
        self.0 ^= rhs.0;
    }
}

impl Not for Bitboard {
    type Output = Self;
    #[inline]
    fn not(self) -> Self::Output {
        Self((!self.0) & ALL_SQUARES_MASK)
    }
}

/// Ray direction indices for classical O(1) bitboard sliding attacks.
///
/// Positive-index rays increase bit index as we step; negative-index rays decrease it.
#[derive(Debug, Clone, Copy)]
#[repr(usize)]
enum RayDir {
    /// North: rank decreases (`dr = -1`, `df = 0`, bit delta = -1, negative).
    North = 0,
    /// South: rank increases (`dr = +1`, `df = 0`, bit delta = +1, positive).
    South = 1,
    /// East: file decreases (`df = -1`, `dr = 0`, bit delta = -9, negative).
    East = 2,
    /// West: file increases (`df = +1`, `dr = 0`, bit delta = +9, positive).
    West = 3,
    /// NorthEast: `df = -1, dr = -1` (bit delta = -10, negative).
    NorthEast = 4,
    /// SouthEast: `df = -1, dr = +1` (bit delta = -8, negative).
    SouthEast = 5,
    /// NorthWest: `df = +1, dr = -1` (bit delta = +8, positive).
    NorthWest = 6,
    /// SouthWest: `df = +1, dr = +1` (bit delta = +10, positive).
    SouthWest = 7,
}

const RAY_DELTAS: [(i8, i8); 8] = [
    (0, -1),  // North
    (0, 1),   // South
    (-1, 0),  // East
    (1, 0),   // West
    (-1, -1), // NorthEast
    (-1, 1),  // SouthEast
    (1, -1),  // NorthWest
    (1, 1),   // SouthWest
];

/// Precomputed bitboard lookup tables.
pub struct AttackTables {
    /// File masks indexed by `file_idx` (`0..9`, where `0` = 1筋).
    pub file_bb: [Bitboard; 9],
    /// Rank masks indexed by `rank_idx` (`0..9`, where `0` = 1段).
    pub rank_bb: [Bitboard; 9],
    /// Promotion zone masks indexed by `Color::index()`.
    pub promotion_zone_bb: [Bitboard; 2],
    /// Pawn attacks `[color][sq]`.
    pub pawn_attacks: [[Bitboard; Square::COUNT]; 2],
    /// Knight attacks `[color][sq]`.
    pub knight_attacks: [[Bitboard; Square::COUNT]; 2],
    /// Silver attacks `[color][sq]`.
    pub silver_attacks: [[Bitboard; Square::COUNT]; 2],
    /// Gold (and promoted P/L/N/S) attacks `[color][sq]`.
    pub gold_attacks: [[Bitboard; Square::COUNT]; 2],
    /// King attacks `[sq]`.
    pub king_attacks: [Bitboard; Square::COUNT],
    /// Ray masks `[dir][sq]` excluding `sq` itself.
    rays: [[Bitboard; Square::COUNT]; 8],
    /// Squares strictly between `a` and `b` if they are aligned orthogonally/diagonally.
    pub between_bb: Box<[[Bitboard; Square::COUNT]]>,
    /// Full board line passing through `a` and `b` (including `a` and `b`) if aligned.
    pub line_bb: Box<[[Bitboard; Square::COUNT]]>,
}

static TABLES: OnceLock<Box<AttackTables>> = OnceLock::new();

/// Returns a reference to the globally initialized attack tables.
#[inline]
#[must_use]
pub fn tables() -> &'static AttackTables {
    TABLES.get_or_init(|| Box::new(AttackTables::new()))
}

impl AttackTables {
    fn new() -> Self {
        let mut file_bb = [Bitboard::EMPTY; 9];
        let mut rank_bb = [Bitboard::EMPTY; 9];
        let mut promotion_zone_bb = [Bitboard::EMPTY; 2];

        for f in 0..9u8 {
            for r in 0..9u8 {
                let sq = Square::from_coords(f, r).unwrap();
                file_bb[f as usize].set(sq);
                rank_bb[r as usize].set(sq);
                if r <= 2 {
                    promotion_zone_bb[Color::Black.index()].set(sq);
                }
                if r >= 6 {
                    promotion_zone_bb[Color::White.index()].set(sq);
                }
            }
        }

        let mut pawn_attacks = [[Bitboard::EMPTY; Square::COUNT]; 2];
        let mut knight_attacks = [[Bitboard::EMPTY; Square::COUNT]; 2];
        let mut silver_attacks = [[Bitboard::EMPTY; Square::COUNT]; 2];
        let mut gold_attacks = [[Bitboard::EMPTY; Square::COUNT]; 2];
        let mut king_attacks = [Bitboard::EMPTY; Square::COUNT];
        let mut rays = [[Bitboard::EMPTY; Square::COUNT]; 8];

        let gold_sente: [(i8, i8); 6] = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (0, 1)];
        let silver_sente: [(i8, i8); 5] = [(-1, -1), (0, -1), (1, -1), (-1, 1), (1, 1)];
        let king_dirs: [(i8, i8); 8] = [
            (-1, -1),
            (0, -1),
            (1, -1),
            (-1, 0),
            (1, 0),
            (-1, 1),
            (0, 1),
            (1, 1),
        ];

        for idx in 0..Square::COUNT {
            let sq = Square::from_index(idx).unwrap();
            let f = sq.file_idx() as i8;
            let r = sq.rank_idx() as i8;

            for color in Color::ALL {
                let c = color.index();
                let fwd: i8 = match color {
                    Color::Black => -1,
                    Color::White => 1,
                };

                if let Some(t) = step_square(f, r, 0, fwd) {
                    pawn_attacks[c][idx].set(t);
                }
                for df in [-1i8, 1] {
                    if let Some(t) = step_square(f, r, df, 2 * fwd) {
                        knight_attacks[c][idx].set(t);
                    }
                }
                for &(df, dr) in &silver_sente {
                    let dr_adj = if color == Color::Black { dr } else { -dr };
                    if let Some(t) = step_square(f, r, df, dr_adj) {
                        silver_attacks[c][idx].set(t);
                    }
                }
                for &(df, dr) in &gold_sente {
                    let dr_adj = if color == Color::Black { dr } else { -dr };
                    if let Some(t) = step_square(f, r, df, dr_adj) {
                        gold_attacks[c][idx].set(t);
                    }
                }
            }

            for &(df, dr) in &king_dirs {
                if let Some(t) = step_square(f, r, df, dr) {
                    king_attacks[idx].set(t);
                }
            }

            for (dir_idx, &(df, dr)) in RAY_DELTAS.iter().enumerate() {
                let mut nf = f + df;
                let mut nr = r + dr;
                while (0..9).contains(&nf) && (0..9).contains(&nr) {
                    let t = Square::from_coords(nf as u8, nr as u8).unwrap();
                    rays[dir_idx][idx].set(t);
                    nf += df;
                    nr += dr;
                }
            }
        }

        let mut between_bb =
            vec![[Bitboard::EMPTY; Square::COUNT]; Square::COUNT].into_boxed_slice();
        let mut line_bb = vec![[Bitboard::EMPTY; Square::COUNT]; Square::COUNT].into_boxed_slice();

        for a_idx in 0..Square::COUNT {
            let a = Square::from_index(a_idx).unwrap();
            let af = a.file_idx() as i8;
            let ar = a.rank_idx() as i8;
            for b_idx in 0..Square::COUNT {
                if a_idx == b_idx {
                    continue;
                }
                let b = Square::from_index(b_idx).unwrap();
                let bf = b.file_idx() as i8;
                let br = b.rank_idx() as i8;
                let df = bf - af;
                let dr = br - ar;
                if df == 0 || dr == 0 || df.abs() == dr.abs() {
                    let sf = df.signum();
                    let sr = dr.signum();

                    // Between a and b (exclusive)
                    let mut nf = af + sf;
                    let mut nr = ar + sr;
                    while nf != bf || nr != br {
                        between_bb[a_idx][b_idx]
                            .set(Square::from_coords(nf as u8, nr as u8).unwrap());
                        nf += sf;
                        nr += sr;
                    }

                    // Full line through a and b (inclusive)
                    let mut line = Bitboard::from_square(a);
                    for sign in [-1i8, 1] {
                        let mut lf = af + sf * sign;
                        let mut lr = ar + sr * sign;
                        while (0..9).contains(&lf) && (0..9).contains(&lr) {
                            line.set(Square::from_coords(lf as u8, lr as u8).unwrap());
                            lf += sf * sign;
                            lr += sr * sign;
                        }
                    }
                    line_bb[a_idx][b_idx] = line;
                }
            }
        }

        Self {
            file_bb,
            rank_bb,
            promotion_zone_bb,
            pawn_attacks,
            knight_attacks,
            silver_attacks,
            gold_attacks,
            king_attacks,
            rays,
            between_bb,
            line_bb,
        }
    }

    #[inline]
    fn positive_ray_attacks(&self, dir: RayDir, sq: Square, occ: Bitboard) -> Bitboard {
        let ray = self.rays[dir as usize][sq.index()];
        let blockers = ray.0 & occ.0;
        if blockers != 0 {
            let first = blockers.trailing_zeros() as usize;
            Bitboard(ray.0 ^ self.rays[dir as usize][first].0)
        } else {
            ray
        }
    }

    #[inline]
    fn negative_ray_attacks(&self, dir: RayDir, sq: Square, occ: Bitboard) -> Bitboard {
        let ray = self.rays[dir as usize][sq.index()];
        let blockers = ray.0 & occ.0;
        if blockers != 0 {
            let first = 127 - blockers.leading_zeros() as usize;
            Bitboard(ray.0 ^ self.rays[dir as usize][first].0)
        } else {
            ray
        }
    }

    /// Returns lance attack bitboard from `sq` for `color` given board occupancy `occ`.
    #[inline]
    #[must_use]
    pub fn lance_attacks(&self, color: Color, sq: Square, occ: Bitboard) -> Bitboard {
        match color {
            Color::Black => self.negative_ray_attacks(RayDir::North, sq, occ),
            Color::White => self.positive_ray_attacks(RayDir::South, sq, occ),
        }
    }

    /// Returns rook attack bitboard from `sq` given board occupancy `occ`.
    #[inline]
    #[must_use]
    pub fn rook_attacks(&self, sq: Square, occ: Bitboard) -> Bitboard {
        self.negative_ray_attacks(RayDir::North, sq, occ)
            | self.positive_ray_attacks(RayDir::South, sq, occ)
            | self.negative_ray_attacks(RayDir::East, sq, occ)
            | self.positive_ray_attacks(RayDir::West, sq, occ)
    }

    /// Returns bishop attack bitboard from `sq` given board occupancy `occ`.
    #[inline]
    #[must_use]
    pub fn bishop_attacks(&self, sq: Square, occ: Bitboard) -> Bitboard {
        self.negative_ray_attacks(RayDir::NorthEast, sq, occ)
            | self.negative_ray_attacks(RayDir::SouthEast, sq, occ)
            | self.positive_ray_attacks(RayDir::NorthWest, sq, occ)
            | self.positive_ray_attacks(RayDir::SouthWest, sq, occ)
    }

    /// Returns attack bitboard for any piece type from `sq` for `color` given occupancy `occ`.
    #[inline]
    #[must_use]
    pub fn piece_attacks(
        &self,
        color: Color,
        pt: PieceType,
        sq: Square,
        occ: Bitboard,
    ) -> Bitboard {
        let c = color.index();
        let i = sq.index();
        match pt {
            PieceType::Pawn => self.pawn_attacks[c][i],
            PieceType::Lance => self.lance_attacks(color, sq, occ),
            PieceType::Knight => self.knight_attacks[c][i],
            PieceType::Silver => self.silver_attacks[c][i],
            PieceType::Gold
            | PieceType::ProPawn
            | PieceType::ProLance
            | PieceType::ProKnight
            | PieceType::ProSilver => self.gold_attacks[c][i],
            PieceType::Bishop => self.bishop_attacks(sq, occ),
            PieceType::Rook => self.rook_attacks(sq, occ),
            PieceType::King => self.king_attacks[i],
            PieceType::Horse => self.bishop_attacks(sq, occ) | self.king_attacks[i],
            PieceType::Dragon => self.rook_attacks(sq, occ) | self.king_attacks[i],
        }
    }
}

#[inline]
const fn step_square(f: i8, r: i8, df: i8, dr: i8) -> Option<Square> {
    let nf = f + df;
    let nr = r + dr;
    if nf >= 0 && nf < 9 && nr >= 0 && nr < 9 {
        Square::from_coords(nf as u8, nr as u8)
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bitboard_basic_operations() {
        let mut bb = Bitboard::EMPTY;
        let sq1 = Square::from_usi("7g").unwrap();
        let sq2 = Square::from_usi("1a").unwrap();
        let sq3 = Square::from_usi("9i").unwrap();
        bb.set(sq1);
        bb.set(sq2);
        bb.set(sq3);
        assert_eq!(bb.count(), 3);
        assert!(bb.contains(sq1));
        assert_eq!(bb.pop_lsb(), Some(sq2)); // 1a has index 0
        assert_eq!(bb.count(), 2);
        let collected: Vec<Square> = bb.iter().collect();
        assert_eq!(collected, vec![sq1, sq3]);
    }

    #[test]
    fn rook_and_bishop_sliding_attacks_respect_blockers() {
        let t = tables();
        let center = Square::from_usi("5e").unwrap();
        let blocker_n = Square::from_usi("5c").unwrap();
        let blocker_w = Square::from_usi("7e").unwrap();
        let mut occ = Bitboard::EMPTY;
        occ.set(blocker_n);
        occ.set(blocker_w);

        let rook = t.rook_attacks(center, occ);
        assert!(rook.contains(Square::from_usi("5d").unwrap()));
        assert!(rook.contains(blocker_n));
        assert!(!rook.contains(Square::from_usi("5b").unwrap()));
        assert!(rook.contains(blocker_w));
        assert!(!rook.contains(Square::from_usi("8e").unwrap()));
        assert!(rook.contains(Square::from_usi("1e").unwrap()));
        assert!(rook.contains(Square::from_usi("5i").unwrap()));

        let blocker_ne = Square::from_usi("3c").unwrap();
        occ.set(blocker_ne);
        let bishop = t.bishop_attacks(center, occ);
        assert!(bishop.contains(Square::from_usi("4d").unwrap()));
        assert!(bishop.contains(blocker_ne));
        assert!(!bishop.contains(Square::from_usi("2b").unwrap()));
        assert!(bishop.contains(Square::from_usi("9i").unwrap()));
    }

    #[test]
    fn lance_attacks_direction_by_color() {
        let t = tables();
        let sq = Square::from_usi("1i").unwrap();
        let blocker = Square::from_usi("1e").unwrap();
        let occ = Bitboard::from_square(blocker);

        let black_lance = t.lance_attacks(Color::Black, sq, occ);
        assert_eq!(black_lance.count(), 4); // 1h, 1g, 1f, 1e
        assert!(black_lance.contains(blocker));
        assert!(!black_lance.contains(Square::from_usi("1d").unwrap()));

        let sq_top = Square::from_usi("1a").unwrap();
        let white_lance = t.lance_attacks(Color::White, sq_top, occ);
        assert_eq!(white_lance.count(), 4); // 1b, 1c, 1d, 1e
        assert!(white_lance.contains(blocker));
        assert!(!white_lance.contains(Square::from_usi("1f").unwrap()));
    }
}
