//! Piece material values (board and hand) and Tapered Eval phase weights.

use std::ops::{Add, AddAssign, Neg, Sub, SubAssign};

use crate::types::PieceType;

/// Maximum game phase progress (`0` = opening/midgame, `256` = full endgame).
pub const MAX_PHASE: i32 = 256;

/// Paired middlegame (`mg`) and endgame (`eg`) centipawn score for Tapered Evaluation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct EvalScore {
    /// Middlegame score component (centipawns).
    pub mg: i32,
    /// Endgame score component (centipawns).
    pub eg: i32,
}

impl EvalScore {
    /// Zero score.
    pub const ZERO: Self = Self { mg: 0, eg: 0 };

    /// Creates a new `(mg, eg)` score pair.
    #[inline]
    #[must_use]
    pub const fn new(mg: i32, eg: i32) -> Self {
        Self { mg, eg }
    }

    /// Interpolates between `mg` and `eg` using `phase_progress` (`0..=MAX_PHASE`).
    ///
    /// Because subtraction between Black and White is performed before this division,
    /// signed integer truncation toward zero preserves exact sign antisymmetry:
    /// `(-score).taper(p) == -(score.taper(p))`.
    #[inline]
    #[must_use]
    pub const fn taper(self, phase_progress: i32) -> i32 {
        let eg_weight = if phase_progress < 0 {
            0
        } else if phase_progress > MAX_PHASE {
            MAX_PHASE
        } else {
            phase_progress
        };
        let mg_weight = MAX_PHASE - eg_weight;
        (self.mg * mg_weight + self.eg * eg_weight) / MAX_PHASE
    }
}

impl Add for EvalScore {
    type Output = Self;
    #[inline]
    fn add(self, rhs: Self) -> Self::Output {
        Self {
            mg: self.mg + rhs.mg,
            eg: self.eg + rhs.eg,
        }
    }
}

impl AddAssign for EvalScore {
    #[inline]
    fn add_assign(&mut self, rhs: Self) {
        self.mg += rhs.mg;
        self.eg += rhs.eg;
    }
}

impl Sub for EvalScore {
    type Output = Self;
    #[inline]
    fn sub(self, rhs: Self) -> Self::Output {
        Self {
            mg: self.mg - rhs.mg,
            eg: self.eg - rhs.eg,
        }
    }
}

impl SubAssign for EvalScore {
    #[inline]
    fn sub_assign(&mut self, rhs: Self) {
        self.mg -= rhs.mg;
        self.eg -= rhs.eg;
    }
}

impl Neg for EvalScore {
    type Output = Self;
    #[inline]
    fn neg(self) -> Self::Output {
        Self {
            mg: -self.mg,
            eg: -self.eg,
        }
    }
}

/// Board piece material values indexed by `PieceType::index()` (`0..14`).
const BOARD_MATERIAL: [EvalScore; PieceType::COUNT] = [
    EvalScore::new(90, 100),    // Pawn (歩)
    EvalScore::new(315, 300),   // Lance (香)
    EvalScore::new(360, 340),   // Knight (桂)
    EvalScore::new(520, 530),   // Silver (銀)
    EvalScore::new(580, 600),   // Gold (金)
    EvalScore::new(850, 870),   // Bishop (角)
    EvalScore::new(990, 1040),  // Rook (飛)
    EvalScore::new(0, 0),       // King (玉)
    EvalScore::new(540, 590),   // ProPawn (と)
    EvalScore::new(530, 570),   // ProLance (成香)
    EvalScore::new(540, 570),   // ProKnight (成桂)
    EvalScore::new(570, 595),   // ProSilver (成銀)
    EvalScore::new(1100, 1160), // Horse (馬)
    EvalScore::new(1260, 1340), // Dragon (龍)
];

/// Hand piece material values indexed by `PieceType::hand_index()` (`0..7`).
/// Slightly higher than board values to capture Shogi drop flexibility.
const HAND_MATERIAL: [EvalScore; PieceType::HAND_COUNT] = [
    EvalScore::new(105, 115),   // Pawn
    EvalScore::new(340, 325),   // Lance
    EvalScore::new(390, 370),   // Knight
    EvalScore::new(560, 565),   // Silver
    EvalScore::new(615, 630),   // Gold
    EvalScore::new(910, 920),   // Bishop
    EvalScore::new(1050, 1090), // Rook
];

/// Returns the board material value for `pt`.
#[inline]
#[must_use]
pub const fn board_material(pt: PieceType) -> EvalScore {
    BOARD_MATERIAL[pt.index()]
}

/// Returns the hand material value for `pt` (`EvalScore::ZERO` for non-hand pieces).
#[inline]
#[must_use]
pub const fn hand_material(pt: PieceType) -> EvalScore {
    match pt.hand_index() {
        Some(idx) => HAND_MATERIAL[idx],
        None => EvalScore::ZERO,
    }
}

/// Phase progression weight contributed by a promoted piece on the board.
/// In Shogi, piece exchanges (pieces in hand) and promotions drive the game toward endgame.
#[inline]
#[must_use]
pub const fn board_phase_weight(pt: PieceType) -> i32 {
    match pt {
        PieceType::ProPawn | PieceType::ProLance | PieceType::ProKnight | PieceType::ProSilver => {
            14
        }
        PieceType::Horse => 26,
        PieceType::Dragon => 30,
        _ => 0,
    }
}

/// Phase progression weight contributed by a single piece held in hand.
#[inline]
#[must_use]
pub const fn hand_phase_weight(pt: PieceType) -> i32 {
    match pt {
        PieceType::Pawn => 4,
        PieceType::Lance | PieceType::Knight => 10,
        PieceType::Silver | PieceType::Gold => 16,
        PieceType::Bishop | PieceType::Rook => 28,
        _ => 0,
    }
}
