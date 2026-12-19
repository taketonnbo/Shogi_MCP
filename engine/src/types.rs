//! Core primitive types for the Shogi engine: colors, pieces, squares, hands, and moves.

use std::fmt;

/// Side to move / piece owner.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[repr(u8)]
pub enum Color {
    /// Sente (先手, `'b'` in SFEN).
    Black = 0,
    /// Gote (後手, `'w'` in SFEN).
    White = 1,
}

impl Color {
    /// Both colors in index order (`[Black, White]`).
    pub const ALL: [Self; 2] = [Self::Black, Self::White];

    /// Returns the opponent color.
    #[inline]
    #[must_use]
    pub const fn opponent(self) -> Self {
        match self {
            Self::Black => Self::White,
            Self::White => Self::Black,
        }
    }

    /// Returns array index (`0` for Black, `1` for White).
    #[inline]
    #[must_use]
    pub const fn index(self) -> usize {
        self as usize
    }

    /// Returns the SFEN turn character (`'b'` or `'w'`).
    #[inline]
    #[must_use]
    pub const fn sfen_char(self) -> char {
        match self {
            Self::Black => 'b',
            Self::White => 'w',
        }
    }
}

/// Piece type including all 14 promoted and unpromoted variants.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[repr(u8)]
pub enum PieceType {
    /// Pawn (歩).
    Pawn = 0,
    /// Lance (香).
    Lance = 1,
    /// Knight (桂).
    Knight = 2,
    /// Silver (銀).
    Silver = 3,
    /// Gold (金).
    Gold = 4,
    /// Bishop (角).
    Bishop = 5,
    /// Rook (飛).
    Rook = 6,
    /// King (玉/王).
    King = 7,
    /// Promoted pawn (と).
    ProPawn = 8,
    /// Promoted lance (成香).
    ProLance = 9,
    /// Promoted knight (成桂).
    ProKnight = 10,
    /// Promoted silver (成銀).
    ProSilver = 11,
    /// Promoted bishop / Horse (馬).
    Horse = 12,
    /// Promoted rook / Dragon (龍).
    Dragon = 13,
}

impl PieceType {
    /// Total number of piece types (unpromoted + promoted).
    pub const COUNT: usize = 14;

    /// Number of hand-droppable piece types (Pawn..=Rook).
    pub const HAND_COUNT: usize = 7;

    /// All 14 piece types in discriminant order.
    pub const ALL: [Self; Self::COUNT] = [
        Self::Pawn,
        Self::Lance,
        Self::Knight,
        Self::Silver,
        Self::Gold,
        Self::Bishop,
        Self::Rook,
        Self::King,
        Self::ProPawn,
        Self::ProLance,
        Self::ProKnight,
        Self::ProSilver,
        Self::Horse,
        Self::Dragon,
    ];

    /// Hand piece types in internal index order (`0..7`).
    pub const HAND_TYPES: [Self; Self::HAND_COUNT] = [
        Self::Pawn,
        Self::Lance,
        Self::Knight,
        Self::Silver,
        Self::Gold,
        Self::Bishop,
        Self::Rook,
    ];

    /// Hand piece types in standard SFEN serialization order (R, B, G, S, N, L, P).
    pub const SFEN_HAND_ORDER: [Self; Self::HAND_COUNT] = [
        Self::Rook,
        Self::Bishop,
        Self::Gold,
        Self::Silver,
        Self::Knight,
        Self::Lance,
        Self::Pawn,
    ];

    /// Converts a numeric index (`0..14`) into a `PieceType`.
    #[inline]
    #[must_use]
    pub const fn from_index(index: usize) -> Option<Self> {
        if index < Self::COUNT {
            Some(Self::ALL[index])
        } else {
            None
        }
    }

    /// Returns the numeric index (`0..14`).
    #[inline]
    #[must_use]
    pub const fn index(self) -> usize {
        self as usize
    }

    /// Returns `true` if this piece type is promoted.
    #[inline]
    #[must_use]
    pub const fn is_promoted(self) -> bool {
        (self as u8) >= 8
    }

    /// Returns `true` if this piece type can promote (unpromoted P, L, N, S, B, R).
    #[inline]
    #[must_use]
    pub const fn can_promote(self) -> bool {
        matches!(
            self,
            Self::Pawn | Self::Lance | Self::Knight | Self::Silver | Self::Bishop | Self::Rook
        )
    }

    /// Returns the promoted form of this piece type, if promotable.
    #[inline]
    #[must_use]
    pub const fn promote(self) -> Option<Self> {
        match self {
            Self::Pawn => Some(Self::ProPawn),
            Self::Lance => Some(Self::ProLance),
            Self::Knight => Some(Self::ProKnight),
            Self::Silver => Some(Self::ProSilver),
            Self::Bishop => Some(Self::Horse),
            Self::Rook => Some(Self::Dragon),
            _ => None,
        }
    }

    /// Returns the unpromoted base form of this piece type.
    #[inline]
    #[must_use]
    pub const fn unpromote(self) -> Self {
        match self {
            Self::ProPawn => Self::Pawn,
            Self::ProLance => Self::Lance,
            Self::ProKnight => Self::Knight,
            Self::ProSilver => Self::Silver,
            Self::Horse => Self::Bishop,
            Self::Dragon => Self::Rook,
            other => other,
        }
    }

    /// Returns `true` if this piece type (unpromoted) can be held in hand and dropped.
    #[inline]
    #[must_use]
    pub const fn is_hand_piece(self) -> bool {
        (self as u8) < Self::HAND_COUNT as u8
    }

    /// Returns the hand slot index (`0..7`) if this is an unpromoted hand piece.
    #[inline]
    #[must_use]
    pub const fn hand_index(self) -> Option<usize> {
        if self.is_hand_piece() {
            Some(self as usize)
        } else {
            None
        }
    }

    /// Returns the hand piece type for a hand slot index (`0..7`).
    #[inline]
    #[must_use]
    pub const fn from_hand_index(index: usize) -> Option<Self> {
        if index < Self::HAND_COUNT {
            Some(Self::HAND_TYPES[index])
        } else {
            None
        }
    }

    /// Returns the uppercase SFEN/USI letter of the unpromoted base piece.
    #[inline]
    #[must_use]
    pub const fn base_usi_char(self) -> char {
        match self.unpromote() {
            Self::Pawn => 'P',
            Self::Lance => 'L',
            Self::Knight => 'N',
            Self::Silver => 'S',
            Self::Gold => 'G',
            Self::Bishop => 'B',
            Self::Rook => 'R',
            Self::King => 'K',
            _ => unreachable!(),
        }
    }

    /// Parses an uppercase unpromoted SFEN/USI piece character.
    #[inline]
    #[must_use]
    pub const fn from_base_usi_char(ch: char) -> Option<Self> {
        match ch {
            'P' => Some(Self::Pawn),
            'L' => Some(Self::Lance),
            'N' => Some(Self::Knight),
            'S' => Some(Self::Silver),
            'G' => Some(Self::Gold),
            'B' => Some(Self::Bishop),
            'R' => Some(Self::Rook),
            'K' => Some(Self::King),
            _ => None,
        }
    }
}

/// A piece on the board (owner color + piece type).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Piece {
    /// Piece owner.
    pub color: Color,
    /// Piece type (including promoted state).
    pub piece_type: PieceType,
}

impl Piece {
    /// Creates a new piece.
    #[inline]
    #[must_use]
    pub const fn new(color: Color, piece_type: PieceType) -> Self {
        Self { color, piece_type }
    }

    /// Returns the promoted piece if promotable.
    #[inline]
    #[must_use]
    pub const fn promoted(self) -> Option<Self> {
        match self.piece_type.promote() {
            Some(pt) => Some(Self {
                color: self.color,
                piece_type: pt,
            }),
            None => None,
        }
    }

    /// Serializes this piece to its SFEN token (e.g., `"P"`, `"+P"`, `"p"`, `"+r"`).
    #[must_use]
    pub fn to_sfen(self) -> String {
        let base = self.piece_type.base_usi_char();
        let ch = match self.color {
            Color::Black => base,
            Color::White => base.to_ascii_lowercase(),
        };
        if self.piece_type.is_promoted() {
            format!("+{ch}")
        } else {
            ch.to_string()
        }
    }
}

/// Board square (`0..=80`).
///
/// Layout: `index = (file - 1) * 9 + (rank - 1)` where `file` is `1..=9` (1筋..9筋)
/// and `rank` is `1..=9` (1段..9段, `'a'..='i'`).
/// Each file occupies 9 consecutive bits in a `Bitboard`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Square(u8);

impl Square {
    /// Total number of squares on a Shogi board.
    pub const COUNT: usize = 81;

    /// Constructs a `Square` from 1-based `file` (`1..=9`) and `rank` (`1..=9`).
    #[inline]
    #[must_use]
    pub const fn from_file_rank(file: u8, rank: u8) -> Option<Self> {
        if file >= 1 && file <= 9 && rank >= 1 && rank <= 9 {
            Some(Self((file - 1) * 9 + (rank - 1)))
        } else {
            None
        }
    }

    /// Constructs a `Square` from 0-based `file_idx` (`0..9`) and `rank_idx` (`0..9`).
    #[inline]
    #[must_use]
    pub const fn from_coords(file_idx: u8, rank_idx: u8) -> Option<Self> {
        if file_idx < 9 && rank_idx < 9 {
            Some(Self(file_idx * 9 + rank_idx))
        } else {
            None
        }
    }

    /// Constructs a `Square` from a raw index (`0..81`).
    #[inline]
    #[must_use]
    pub const fn from_index(index: usize) -> Option<Self> {
        if index < Self::COUNT {
            Some(Self(index as u8))
        } else {
            None
        }
    }

    /// Constructs a `Square` from a raw index without bounds checking (debug-asserted).
    #[inline]
    #[must_use]
    pub(crate) const fn from_index_unchecked(index: usize) -> Self {
        debug_assert!(index < Self::COUNT);
        Self(index as u8)
    }

    /// Returns the raw index (`0..81`).
    #[inline]
    #[must_use]
    pub const fn index(self) -> usize {
        self.0 as usize
    }

    /// Returns the raw `u8` index (`0..81`).
    #[inline]
    #[must_use]
    pub const fn raw(self) -> u8 {
        self.0
    }

    /// Returns 0-based file index (`0..9`, where `0` = 1筋, `8` = 9筋).
    #[inline]
    #[must_use]
    pub const fn file_idx(self) -> u8 {
        self.0 / 9
    }

    /// Returns 0-based rank index (`0..9`, where `0` = 1段/'a', `8` = 9段/'i').
    #[inline]
    #[must_use]
    pub const fn rank_idx(self) -> u8 {
        self.0 % 9
    }

    /// Returns 1-based file (`1..=9`).
    #[inline]
    #[must_use]
    pub const fn file(self) -> u8 {
        self.file_idx() + 1
    }

    /// Returns 1-based rank (`1..=9`).
    #[inline]
    #[must_use]
    pub const fn rank(self) -> u8 {
        self.rank_idx() + 1
    }

    /// Returns `true` if this square lies in `color`'s promotion zone
    /// (ranks 1..=3 for Black, ranks 7..=9 for White).
    #[inline]
    #[must_use]
    pub const fn is_promotion_zone(self, color: Color) -> bool {
        let r = self.rank();
        match color {
            Color::Black => r <= 3,
            Color::White => r >= 7,
        }
    }

    /// Parses a USI square string (e.g., `"7g"`).
    #[must_use]
    pub fn from_usi(s: &str) -> Option<Self> {
        let bytes = s.as_bytes();
        if bytes.len() != 2 {
            return None;
        }
        let file = bytes[0].checked_sub(b'0')?;
        let rank = bytes[1].checked_sub(b'a')?.checked_add(1)?;
        Self::from_file_rank(file, rank)
    }

    /// Formats this square as a USI string (e.g., `"7g"`).
    #[must_use]
    pub fn to_usi(self) -> String {
        let f = (b'0' + self.file()) as char;
        let r = (b'a' + self.rank_idx()) as char;
        let mut s = String::with_capacity(2);
        s.push(f);
        s.push(r);
        s
    }
}

impl fmt::Display for Square {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{}{}",
            (b'0' + self.file()) as char,
            (b'a' + self.rank_idx()) as char
        )
    }
}

/// Captured pieces held in hand for one side.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Hash)]
pub struct Hand {
    counts: [u8; PieceType::HAND_COUNT],
}

impl Hand {
    /// An empty hand.
    pub const EMPTY: Self = Self {
        counts: [0; PieceType::HAND_COUNT],
    };

    /// Returns the number of pieces of `pt` held in hand (`0` for non-hand types).
    #[inline]
    #[must_use]
    pub const fn count(self, pt: PieceType) -> u8 {
        match pt.hand_index() {
            Some(idx) => self.counts[idx],
            None => 0,
        }
    }

    /// Returns `true` if the hand holds at least one piece of `pt`.
    #[inline]
    #[must_use]
    pub const fn has(self, pt: PieceType) -> bool {
        self.count(pt) > 0
    }

    /// Returns `true` if no pieces are held in hand.
    #[inline]
    #[must_use]
    pub fn is_empty(self) -> bool {
        self.counts.iter().all(|&c| c == 0)
    }

    /// Adds one piece of `pt` (must be a hand piece type) and returns the new count.
    #[inline]
    pub fn add(&mut self, pt: PieceType) -> u8 {
        let idx = pt.hand_index().expect("non-hand piece added to hand");
        self.counts[idx] += 1;
        self.counts[idx]
    }

    /// Adds `n` pieces of `pt` (must be a hand piece type).
    #[inline]
    pub fn add_many(&mut self, pt: PieceType, n: u8) {
        let idx = pt.hand_index().expect("non-hand piece added to hand");
        self.counts[idx] = self.counts[idx].saturating_add(n);
    }

    /// Removes one piece of `pt` (must have count >= 1) and returns the remaining count.
    #[inline]
    pub fn remove(&mut self, pt: PieceType) -> u8 {
        let idx = pt.hand_index().expect("non-hand piece removed from hand");
        debug_assert!(self.counts[idx] > 0, "hand underflow for {pt:?}");
        self.counts[idx] -= 1;
        self.counts[idx]
    }

    /// Returns the raw counts array indexed by `PieceType::hand_index()`.
    #[inline]
    #[must_use]
    pub const fn raw_counts(self) -> [u8; PieceType::HAND_COUNT] {
        self.counts
    }
}

/// Compact 32-bit move representation.
///
/// Bit layout:
/// - bits  0..=6  (7 bits): `to_sq` (`0..=80`)
/// - bits  7..=13 (7 bits): `from_sq` (`0..=80`, `0` for drops)
/// - bit  14      (1 bit):  `is_drop`
/// - bit  15      (1 bit):  `is_promote`
/// - bits 16..=19 (4 bits): moved / dropped `PieceType` index (`0..=13`)
/// - bits 20..=23 (4 bits): captured `PieceType` + 1 (`0` = none, `1..=14` = captured `PieceType`)
/// - bit  24      (1 bit):  non-zero sentinel so even `to=0, from=0` is distinct from `Move::NONE`
#[derive(Clone, Copy, PartialEq, Eq, Hash, Default)]
pub struct Move(u32);

impl Move {
    /// Null / invalid move sentinel.
    pub const NONE: Self = Self(0);

    const TO_MASK: u32 = 0x7F;
    const FROM_SHIFT: u32 = 7;
    const FROM_MASK: u32 = 0x7F;
    const DROP_BIT: u32 = 1 << 14;
    const PROMOTE_BIT: u32 = 1 << 15;
    const PIECE_SHIFT: u32 = 16;
    const PIECE_MASK: u32 = 0x0F;
    const CAPTURED_SHIFT: u32 = 20;
    const CAPTURED_MASK: u32 = 0x0F;
    const VALID_BIT: u32 = 1 << 24;

    /// Creates a normal (non-drop) board move.
    #[inline]
    #[must_use]
    pub const fn new_normal(
        from: Square,
        to: Square,
        piece_type: PieceType,
        captured: Option<PieceType>,
        promote: bool,
    ) -> Self {
        let cap_bits = match captured {
            Some(pt) => (pt as u32) + 1,
            None => 0,
        };
        let prom_bit = if promote { Self::PROMOTE_BIT } else { 0 };
        let bits = Self::VALID_BIT
            | (to.raw() as u32)
            | ((from.raw() as u32) << Self::FROM_SHIFT)
            | prom_bit
            | ((piece_type as u32) << Self::PIECE_SHIFT)
            | (cap_bits << Self::CAPTURED_SHIFT);
        Self(bits)
    }

    /// Creates a piece drop move.
    #[inline]
    #[must_use]
    pub const fn new_drop(to: Square, piece_type: PieceType) -> Self {
        let bits = Self::VALID_BIT
            | Self::DROP_BIT
            | (to.raw() as u32)
            | ((piece_type as u32) << Self::PIECE_SHIFT);
        Self(bits)
    }

    /// Returns `true` if this is `Move::NONE`.
    #[inline]
    #[must_use]
    pub const fn is_none(self) -> bool {
        self.0 == 0
    }

    /// Returns the raw 32-bit encoding.
    #[inline]
    #[must_use]
    pub const fn raw(self) -> u32 {
        self.0
    }

    /// Returns the destination square.
    #[inline]
    #[must_use]
    pub const fn to_sq(self) -> Square {
        Square::from_index_unchecked((self.0 & Self::TO_MASK) as usize)
    }

    /// Returns the origin square if this is a board move, or `None` for drops.
    #[inline]
    #[must_use]
    pub const fn from_sq(self) -> Option<Square> {
        if self.is_drop() || self.is_none() {
            None
        } else {
            Some(Square::from_index_unchecked(
                ((self.0 >> Self::FROM_SHIFT) & Self::FROM_MASK) as usize,
            ))
        }
    }

    /// Returns `true` if this is a drop move.
    #[inline]
    #[must_use]
    pub const fn is_drop(self) -> bool {
        (self.0 & Self::DROP_BIT) != 0
    }

    /// Returns `true` if this move promotes the moving piece.
    #[inline]
    #[must_use]
    pub const fn is_promote(self) -> bool {
        (self.0 & Self::PROMOTE_BIT) != 0
    }

    /// Returns the moving or dropped piece type.
    #[inline]
    #[must_use]
    pub const fn piece_type(self) -> PieceType {
        let idx = ((self.0 >> Self::PIECE_SHIFT) & Self::PIECE_MASK) as usize;
        match PieceType::from_index(idx) {
            Some(pt) => pt,
            None => PieceType::Pawn,
        }
    }

    /// Returns the captured piece type (as it stood on the board), if any.
    #[inline]
    #[must_use]
    pub const fn captured(self) -> Option<PieceType> {
        let raw = ((self.0 >> Self::CAPTURED_SHIFT) & Self::CAPTURED_MASK) as usize;
        if raw == 0 {
            None
        } else {
            PieceType::from_index(raw - 1)
        }
    }

    /// Formats this move in standard USI notation (e.g., `"7g7f"`, `"8h2b+"`, `"P*5e"`).
    #[must_use]
    pub fn to_usi(self) -> String {
        if self.is_none() {
            return "none".to_string();
        }
        let to = self.to_sq();
        if self.is_drop() {
            format!("{}*{to}", self.piece_type().base_usi_char())
        } else {
            let from = self.from_sq().expect("normal move must have from_sq");
            if self.is_promote() {
                format!("{from}{to}+")
            } else {
                format!("{from}{to}")
            }
        }
    }
}

impl fmt::Debug for Move {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Move({})", self.to_usi())
    }
}

impl fmt::Display for Move {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.to_usi())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn square_coordinate_roundtrip() {
        for file in 1..=9 {
            for rank in 1..=9 {
                let sq = Square::from_file_rank(file, rank).expect("valid square");
                assert_eq!(sq.file(), file);
                assert_eq!(sq.rank(), rank);
                let usi = sq.to_usi();
                assert_eq!(Square::from_usi(&usi), Some(sq));
            }
        }
        assert!(Square::from_file_rank(0, 1).is_none());
        assert!(Square::from_file_rank(10, 1).is_none());
        assert!(Square::from_usi("7j").is_none());
    }

    #[test]
    fn move_encoding_roundtrip() {
        let from = Square::from_usi("8h").unwrap();
        let to = Square::from_usi("2b").unwrap();
        let mv = Move::new_normal(from, to, PieceType::Bishop, Some(PieceType::Bishop), true);
        assert!(!mv.is_none());
        assert!(!mv.is_drop());
        assert!(mv.is_promote());
        assert_eq!(mv.from_sq(), Some(from));
        assert_eq!(mv.to_sq(), to);
        assert_eq!(mv.piece_type(), PieceType::Bishop);
        assert_eq!(mv.captured(), Some(PieceType::Bishop));
        assert_eq!(mv.to_usi(), "8h2b+");

        let drop_sq = Square::from_usi("5e").unwrap();
        let drop_mv = Move::new_drop(drop_sq, PieceType::Pawn);
        assert!(drop_mv.is_drop());
        assert!(!drop_mv.is_promote());
        assert_eq!(drop_mv.from_sq(), None);
        assert_eq!(drop_mv.to_sq(), drop_sq);
        assert_eq!(drop_mv.piece_type(), PieceType::Pawn);
        assert_eq!(drop_mv.captured(), None);
        assert_eq!(drop_mv.to_usi(), "P*5e");
    }
}
