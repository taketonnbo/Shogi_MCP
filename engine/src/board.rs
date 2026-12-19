//! Bitboard-backed Shogi board state, attack queries, and pin detection.

use crate::bitboard::{Bitboard, tables};
use crate::types::{Color, Piece, PieceType, Square};

/// Board representation combining square-mailbox lookup and 128-bit bitboards.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Board {
    squares: [Option<Piece>; Square::COUNT],
    color_bb: [Bitboard; 2],
    piece_bb: [Bitboard; PieceType::COUNT],
    occupied: Bitboard,
    king_sq: [Option<Square>; 2],
}

impl Default for Board {
    fn default() -> Self {
        Self::empty()
    }
}

impl Board {
    /// Creates an empty board with no pieces.
    #[must_use]
    pub const fn empty() -> Self {
        Self {
            squares: [None; Square::COUNT],
            color_bb: [Bitboard::EMPTY; 2],
            piece_bb: [Bitboard::EMPTY; PieceType::COUNT],
            occupied: Bitboard::EMPTY,
            king_sq: [None; 2],
        }
    }

    /// Returns the piece on `sq`, if any.
    #[inline]
    #[must_use]
    pub const fn piece_at(&self, sq: Square) -> Option<Piece> {
        self.squares[sq.index()]
    }

    /// Returns the bitboard of all occupied squares.
    #[inline]
    #[must_use]
    pub const fn occupied(&self) -> Bitboard {
        self.occupied
    }

    /// Returns the bitboard of all pieces owned by `color`.
    #[inline]
    #[must_use]
    pub const fn color_bb(&self, color: Color) -> Bitboard {
        self.color_bb[color.index()]
    }

    /// Returns the bitboard of all pieces of `pt` (both colors).
    #[inline]
    #[must_use]
    pub const fn piece_type_bb(&self, pt: PieceType) -> Bitboard {
        self.piece_bb[pt.index()]
    }

    /// Returns the bitboard of pieces owned by `color` with type `pt`.
    #[inline]
    #[must_use]
    pub fn piece_bb(&self, color: Color, pt: PieceType) -> Bitboard {
        self.color_bb[color.index()] & self.piece_bb[pt.index()]
    }

    /// Returns the king square for `color`, if a king is present on the board.
    #[inline]
    #[must_use]
    pub const fn king_sq(&self, color: Color) -> Option<Square> {
        self.king_sq[color.index()]
    }

    /// Places `piece` onto an empty square `sq`.
    #[inline]
    pub fn put_piece(&mut self, sq: Square, piece: Piece) {
        debug_assert!(
            self.squares[sq.index()].is_none(),
            "put_piece on occupied square {sq}"
        );
        self.squares[sq.index()] = Some(piece);
        let sq_bb = Bitboard::from_square(sq);
        self.color_bb[piece.color.index()] |= sq_bb;
        self.piece_bb[piece.piece_type.index()] |= sq_bb;
        self.occupied |= sq_bb;
        if piece.piece_type == PieceType::King {
            self.king_sq[piece.color.index()] = Some(sq);
        }
    }

    /// Removes and returns the piece on `sq`, if any.
    #[inline]
    pub fn remove_piece(&mut self, sq: Square) -> Option<Piece> {
        let piece = self.squares[sq.index()].take()?;
        let sq_bb = Bitboard::from_square(sq);
        self.color_bb[piece.color.index()] ^= sq_bb;
        self.piece_bb[piece.piece_type.index()] ^= sq_bb;
        self.occupied ^= sq_bb;
        if piece.piece_type == PieceType::King && self.king_sq[piece.color.index()] == Some(sq) {
            self.king_sq[piece.color.index()] = None;
        }
        Some(piece)
    }

    /// Returns a bitboard of all `by_color` pieces attacking `target` under occupancy `occ`.
    #[must_use]
    pub fn attackers_to(&self, target: Square, by_color: Color, occ: Bitboard) -> Bitboard {
        let t = tables();
        let opp = by_color.opponent();
        let opp_idx = opp.index();
        let sq_idx = target.index();
        let by_bb = self.color_bb[by_color.index()];

        let golds = self.piece_bb[PieceType::Gold.index()]
            | self.piece_bb[PieceType::ProPawn.index()]
            | self.piece_bb[PieceType::ProLance.index()]
            | self.piece_bb[PieceType::ProKnight.index()]
            | self.piece_bb[PieceType::ProSilver.index()];
        let bishops =
            self.piece_bb[PieceType::Bishop.index()] | self.piece_bb[PieceType::Horse.index()];
        let rooks =
            self.piece_bb[PieceType::Rook.index()] | self.piece_bb[PieceType::Dragon.index()];
        let kings_plus = self.piece_bb[PieceType::King.index()]
            | self.piece_bb[PieceType::Horse.index()]
            | self.piece_bb[PieceType::Dragon.index()];

        let mut attackers = Bitboard::EMPTY;
        attackers |= t.pawn_attacks[opp_idx][sq_idx] & self.piece_bb[PieceType::Pawn.index()];
        attackers |= t.knight_attacks[opp_idx][sq_idx] & self.piece_bb[PieceType::Knight.index()];
        attackers |= t.silver_attacks[opp_idx][sq_idx] & self.piece_bb[PieceType::Silver.index()];
        attackers |= t.gold_attacks[opp_idx][sq_idx] & golds;
        attackers |= t.king_attacks[sq_idx] & kings_plus;
        attackers |= t.lance_attacks(opp, target, occ) & self.piece_bb[PieceType::Lance.index()];
        attackers |= t.bishop_attacks(target, occ) & bishops;
        attackers |= t.rook_attacks(target, occ) & rooks;

        attackers & by_bb
    }

    /// Returns `true` if `target` is attacked by any piece of `by_color` under `occ`.
    #[inline]
    #[must_use]
    pub fn is_square_attacked(&self, target: Square, by_color: Color, occ: Bitboard) -> bool {
        self.attackers_to(target, by_color, occ).is_non_empty()
    }

    /// Returns `true` if `color`'s king is currently in check.
    /// Returns `false` if `color` has no king on the board.
    #[inline]
    #[must_use]
    pub fn is_in_check(&self, color: Color) -> bool {
        match self.king_sq[color.index()] {
            Some(ksq) => self.is_square_attacked(ksq, color.opponent(), self.occupied),
            None => false,
        }
    }

    /// Returns the bitboard of pieces owned by `king_owner` that are pinned to their king
    /// under the given occupancy `occ`.
    #[must_use]
    pub fn pinned_pieces(&self, king_owner: Color, occ: Bitboard) -> Bitboard {
        let Some(ksq) = self.king_sq[king_owner.index()] else {
            return Bitboard::EMPTY;
        };
        let t = tables();
        let enemy = king_owner.opponent();
        let enemy_bb = self.color_bb[enemy.index()];
        let own_bb = self.color_bb[king_owner.index()];

        let enemy_rooks = (self.piece_bb[PieceType::Rook.index()]
            | self.piece_bb[PieceType::Dragon.index()])
            & enemy_bb;
        let enemy_bishops = (self.piece_bb[PieceType::Bishop.index()]
            | self.piece_bb[PieceType::Horse.index()])
            & enemy_bb;
        let enemy_lances = self.piece_bb[PieceType::Lance.index()] & enemy_bb;

        // Potential snipers with an empty-board X-ray from king_sq
        let snipers = (t.rook_attacks(ksq, Bitboard::EMPTY) & enemy_rooks)
            | (t.bishop_attacks(ksq, Bitboard::EMPTY) & enemy_bishops)
            | (t.lance_attacks(king_owner, ksq, Bitboard::EMPTY) & enemy_lances);

        let mut pinned = Bitboard::EMPTY;
        for sniper_sq in snipers {
            let between = t.between_bb[ksq.index()][sniper_sq.index()] & occ;
            if between.count() == 1 {
                let blocker = between & own_bb;
                pinned |= blocker;
            }
        }
        pinned
    }

    /// Returns `true` if `color` already has an unpromoted pawn on `file_idx` (`0..9`).
    #[inline]
    #[must_use]
    pub fn has_unpromoted_pawn_on_file(&self, color: Color, file_idx: u8) -> bool {
        let t = tables();
        (self.piece_bb(color, PieceType::Pawn) & t.file_bb[file_idx as usize]).is_non_empty()
    }
}
