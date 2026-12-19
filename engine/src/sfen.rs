//! SFEN position parsing/serialization and USI move parsing.

use std::fmt;

use crate::board::Board;
use crate::position::Position;
use crate::types::{Color, Hand, Move, Piece, PieceType, Square};

/// Standard hirate (平手) initial position SFEN.
pub const STARTPOS_SFEN: &str = "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1";

/// Error returned when parsing a malformed SFEN string.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SfenError {
    /// Human-readable error description.
    pub message: String,
}

impl SfenError {
    fn new(msg: impl Into<String>) -> Self {
        Self {
            message: msg.into(),
        }
    }
}

impl fmt::Display for SfenError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for SfenError {}

/// Error returned when parsing a malformed or inconsistent USI move string.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UsiMoveError {
    /// Human-readable error description.
    pub message: String,
}

impl UsiMoveError {
    fn new(msg: impl Into<String>) -> Self {
        Self {
            message: msg.into(),
        }
    }
}

impl fmt::Display for UsiMoveError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for UsiMoveError {}

impl Position {
    /// Creates the standard initial Shogi position (`startpos`).
    #[must_use]
    pub fn startpos() -> Self {
        Self::from_sfen(STARTPOS_SFEN).expect("STARTPOS_SFEN must be valid")
    }

    /// Parses a standard 3-field or 4-field SFEN string into a `Position`.
    ///
    /// # Errors
    ///
    /// Returns [`SfenError`] if any field (board, turn, hands, move number) is invalid.
    pub fn from_sfen(sfen: &str) -> Result<Self, SfenError> {
        let parts: Vec<&str> = sfen.split_whitespace().collect();
        if parts.len() != 3 && parts.len() != 4 {
            return Err(SfenError::new(format!(
                "SFEN must have 3 or 4 fields, got {}: {sfen:?}",
                parts.len()
            )));
        }

        let board = parse_sfen_board(parts[0])?;
        let side_to_move = match parts[1] {
            "b" => Color::Black,
            "w" => Color::White,
            other => {
                return Err(SfenError::new(format!(
                    "invalid SFEN turn field: {other:?}"
                )));
            }
        };
        let hands = parse_sfen_hands(parts[2])?;
        let move_num: u32 = if parts.len() == 4 {
            parts[3]
                .parse::<u32>()
                .map_err(|_| SfenError::new(format!("invalid SFEN move number: {:?}", parts[3])))?
        } else {
            1
        };
        if move_num < 1 {
            return Err(SfenError::new(format!(
                "SFEN move number must be >= 1, got {move_num}"
            )));
        }

        Ok(Self::from_parts(board, hands, side_to_move, move_num - 1))
    }

    /// Serializes this position into a standard 4-field SFEN string.
    #[must_use]
    pub fn to_sfen(&self) -> String {
        let mut board_str = String::with_capacity(80);
        for rank in 1..=9u8 {
            if rank > 1 {
                board_str.push('/');
            }
            let mut empty_run = 0u8;
            for file in (1..=9u8).rev() {
                let sq = Square::from_file_rank(file, rank).unwrap();
                if let Some(piece) = self.board.piece_at(sq) {
                    if empty_run > 0 {
                        board_str.push((b'0' + empty_run) as char);
                        empty_run = 0;
                    }
                    board_str.push_str(&piece.to_sfen());
                } else {
                    empty_run += 1;
                }
            }
            if empty_run > 0 {
                board_str.push((b'0' + empty_run) as char);
            }
        }

        let hand_str = format_sfen_hands(self.hands);
        format!(
            "{board_str} {} {hand_str} {}",
            self.side_to_move.sfen_char(),
            self.ply + 1
        )
    }

    /// Parses a USI move string (e.g., `"7g7f"`, `"8h2b+"`, `"P*5e"`) in the context
    /// of this position, populating the moving piece and captured piece metadata.
    ///
    /// Note: This validates structural consistency with the board (origin piece presence,
    /// droppable piece type) but does not perform full legality checking; check against
    /// `generate_legal_moves` when validating untrusted moves.
    ///
    /// # Errors
    ///
    /// Returns [`UsiMoveError`] if the USI syntax is malformed or references an empty origin square.
    pub fn parse_usi_move(&self, usi: &str) -> Result<Move, UsiMoveError> {
        let raw = usi.trim();
        if !raw.is_ascii() {
            return Err(UsiMoveError::new(format!(
                "USI move must be ASCII: {raw:?}"
            )));
        }
        let bytes = raw.as_bytes();
        if bytes.len() == 4 && bytes[1] == b'*' {
            let piece_char = bytes[0] as char;
            if !piece_char.is_ascii_uppercase() {
                return Err(UsiMoveError::new(format!(
                    "drop piece must be uppercase ASCII: {raw:?}"
                )));
            }
            let pt = PieceType::from_base_usi_char(piece_char)
                .ok_or_else(|| UsiMoveError::new(format!("unknown drop piece type: {raw:?}")))?;
            if !pt.is_hand_piece() {
                return Err(UsiMoveError::new(format!(
                    "piece type cannot be dropped: {raw:?}"
                )));
            }
            let to = Square::from_usi(&raw[2..4])
                .ok_or_else(|| UsiMoveError::new(format!("invalid destination square: {raw:?}")))?;
            return Ok(Move::new_drop(to, pt));
        }

        if bytes.len() == 4 || (bytes.len() == 5 && bytes[4] == b'+') {
            let promote = bytes.len() == 5;
            let from = Square::from_usi(&raw[0..2])
                .ok_or_else(|| UsiMoveError::new(format!("invalid origin square: {raw:?}")))?;
            let to = Square::from_usi(&raw[2..4])
                .ok_or_else(|| UsiMoveError::new(format!("invalid destination square: {raw:?}")))?;
            if from == to {
                return Err(UsiMoveError::new(format!(
                    "origin and destination squares cannot be identical: {raw:?}"
                )));
            }
            let moving = self.board.piece_at(from).ok_or_else(|| {
                UsiMoveError::new(format!("no piece on origin square {from}: {raw:?}"))
            })?;
            let captured = self.board.piece_at(to).map(|p| p.piece_type);
            return Ok(Move::new_normal(
                from,
                to,
                moving.piece_type,
                captured,
                promote,
            ));
        }

        Err(UsiMoveError::new(format!("malformed USI move: {raw:?}")))
    }
}

fn parse_sfen_board(board_str: &str) -> Result<Board, SfenError> {
    let ranks: Vec<&str> = board_str.split('/').collect();
    if ranks.len() != 9 {
        return Err(SfenError::new(format!(
            "SFEN board must have 9 ranks, got {}",
            ranks.len()
        )));
    }

    let mut board = Board::empty();
    for (rank_idx, rank_str) in ranks.iter().enumerate() {
        let rank = (rank_idx + 1) as u8;
        let bytes = rank_str.as_bytes();
        let mut i = 0usize;
        let mut col = 0u8;

        while i < bytes.len() {
            let b = bytes[i];
            if b.is_ascii_digit() {
                let step = b - b'0';
                if !(1..=9).contains(&step) {
                    return Err(SfenError::new(format!(
                        "invalid empty run digit '{}' in rank {rank}",
                        b as char
                    )));
                }
                col = col.saturating_add(step);
                i += 1;
            } else {
                let promoted = if b == b'+' {
                    i += 1;
                    if i >= bytes.len() {
                        return Err(SfenError::new(format!(
                            "dangling '+' in SFEN rank {rank}: {rank_str:?}"
                        )));
                    }
                    true
                } else {
                    false
                };

                if col >= 9 {
                    return Err(SfenError::new(format!(
                        "SFEN rank {rank} exceeds 9 files: {rank_str:?}"
                    )));
                }
                let ch = bytes[i] as char;
                if !ch.is_ascii_alphabetic() {
                    return Err(SfenError::new(format!(
                        "unexpected character {ch:?} in SFEN rank {rank}"
                    )));
                }
                let color = if ch.is_ascii_uppercase() {
                    Color::Black
                } else {
                    Color::White
                };
                let base_pt = PieceType::from_base_usi_char(ch.to_ascii_uppercase())
                    .ok_or_else(|| SfenError::new(format!("unknown SFEN piece {ch:?}")))?;
                let pt = if promoted {
                    base_pt.promote().ok_or_else(|| {
                        SfenError::new(format!("piece {ch:?} cannot be promoted in SFEN"))
                    })?
                } else {
                    base_pt
                };
                let file = 9 - col;
                let sq = Square::from_file_rank(file, rank).unwrap();
                if pt == PieceType::King && board.king_sq(color).is_some() {
                    return Err(SfenError::new(format!(
                        "duplicate king for {color:?} in SFEN rank {rank}"
                    )));
                }
                board.put_piece(sq, Piece::new(color, pt));
                col += 1;
                i += 1;
            }
        }

        if col != 9 {
            return Err(SfenError::new(format!(
                "SFEN rank {rank} has {col} files instead of 9: {rank_str:?}"
            )));
        }
    }

    Ok(board)
}

fn parse_sfen_hands(hand_str: &str) -> Result<[Hand; 2], SfenError> {
    if hand_str == "-" {
        return Ok([Hand::EMPTY; 2]);
    }
    let bytes = hand_str.as_bytes();
    let mut hands = [Hand::EMPTY; 2];
    let mut i = 0usize;

    while i < bytes.len() {
        let num_start = i;
        while i < bytes.len() && bytes[i].is_ascii_digit() {
            i += 1;
        }
        let count: u8 = if i > num_start {
            let n = hand_str[num_start..i].parse::<u8>().map_err(|_| {
                SfenError::new(format!("invalid hand count {:?}", &hand_str[num_start..i]))
            })?;
            if n < 1 {
                return Err(SfenError::new(format!(
                    "hand count must be >= 1: {:?}",
                    &hand_str[num_start..i]
                )));
            }
            n
        } else {
            1
        };

        if i >= bytes.len() {
            return Err(SfenError::new(format!(
                "missing piece letter after count in SFEN hand: {hand_str:?}"
            )));
        }
        let ch = bytes[i] as char;
        i += 1;
        if !ch.is_ascii_alphabetic() {
            return Err(SfenError::new(format!(
                "invalid character {ch:?} in SFEN hand"
            )));
        }
        let color = if ch.is_ascii_uppercase() {
            Color::Black
        } else {
            Color::White
        };
        let pt = PieceType::from_base_usi_char(ch.to_ascii_uppercase())
            .ok_or_else(|| SfenError::new(format!("unknown hand piece {ch:?}")))?;
        if !pt.is_hand_piece() {
            return Err(SfenError::new(format!("king cannot be in hand: {ch:?}")));
        }
        let max_allowed = max_hand_count(pt);
        let new_total = hands[color.index()].count(pt).saturating_add(count);
        if new_total > max_allowed {
            return Err(SfenError::new(format!(
                "hand count for {ch:?} exceeds maximum {max_allowed}: {new_total}"
            )));
        }
        hands[color.index()].add_many(pt, count);
    }

    Ok(hands)
}

#[inline]
const fn max_hand_count(pt: PieceType) -> u8 {
    match pt {
        PieceType::Pawn => 18,
        PieceType::Lance | PieceType::Knight | PieceType::Silver | PieceType::Gold => 4,
        PieceType::Bishop | PieceType::Rook => 2,
        _ => 0,
    }
}

fn format_sfen_hands(hands: [Hand; 2]) -> String {
    let mut out = String::new();
    for color in Color::ALL {
        let hand = hands[color.index()];
        for pt in PieceType::SFEN_HAND_ORDER {
            let cnt = hand.count(pt);
            if cnt == 0 {
                continue;
            }
            if cnt > 1 {
                out.push_str(&cnt.to_string());
            }
            let base = pt.base_usi_char();
            let ch = match color {
                Color::Black => base,
                Color::White => base.to_ascii_lowercase(),
            };
            out.push(ch);
        }
    }
    if out.is_empty() { "-".to_string() } else { out }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn startpos_sfen_roundtrip() {
        let pos = Position::startpos();
        assert_eq!(pos.to_sfen(), STARTPOS_SFEN);
        assert_eq!(pos.side_to_move, Color::Black);
        assert_eq!(pos.ply, 0);
        assert_eq!(pos.hash, pos.compute_hash());
    }

    #[test]
    fn arbitrary_sfen_with_promoted_and_hands_roundtrip() {
        let sfen = "lnsgk2nl/1r4gs1/p1pppp1pp/1p4p2/7P1/2P6/PP1PPPP1P/1+B5R1/LNSGKGSNL w Rb2p 15";
        let pos = Position::from_sfen(sfen).expect("valid SFEN");
        assert_eq!(pos.to_sfen(), sfen);
        assert_eq!(pos.hand(Color::Black).count(PieceType::Rook), 1);
        assert_eq!(pos.hand(Color::White).count(PieceType::Bishop), 1);
        assert_eq!(pos.hand(Color::White).count(PieceType::Pawn), 2);
    }

    #[test]
    fn sfen_without_move_number_defaults_to_one() {
        let pos =
            Position::from_sfen("lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b -")
                .expect("3-field SFEN should parse");
        assert_eq!(pos.to_sfen(), STARTPOS_SFEN);
    }

    #[test]
    fn invalid_sfens_are_rejected() {
        assert!(Position::from_sfen("invalid").is_err());
        assert!(Position::from_sfen("9/9/9/9/9/9/9/9 b - 1").is_err()); // 8 ranks
        assert!(Position::from_sfen("9/9/9/9/9/9/9/9/8 b - 1").is_err()); // 8 files
        assert!(Position::from_sfen("9/9/9/9/9/9/9/9/9 x - 1").is_err()); // bad turn
        assert!(Position::from_sfen("9/9/9/9/9/9/9/9/9 b K 1").is_err()); // king in hand
        assert!(Position::from_sfen("9/9/9/9/9/9/9/9/9 b - 0").is_err()); // move num 0
        assert!(Position::from_sfen("+K8/9/9/9/9/9/9/9/9 b - 1").is_err()); // promoted king
        assert!(Position::from_sfen("K3K4/9/9/9/9/9/9/9/4k4 b - 1").is_err()); // duplicate Black king
        assert!(Position::from_sfen("k3k4/9/9/9/9/9/9/9/4K4 b - 1").is_err()); // duplicate White king
        assert!(Position::from_sfen("4k4/9/9/9/9/9/9/9/4K4 b 19P 1").is_err()); // too many pawns in hand
        assert!(Position::from_sfen("4k4/9/9/9/9/9/9/9/4K4 b 3R 1").is_err()); // too many rooks in hand
        assert!(Position::from_sfen("4k4/9/9/9/9/9/9/9/4K4 b 10P10P 1").is_err()); // cumulative overflow
    }

    #[test]
    fn parse_usi_move_handles_valid_and_malformed_including_non_ascii() {
        let pos = Position::startpos();
        let mv = pos.parse_usi_move("7g7f").expect("valid pawn push");
        assert_eq!(mv.to_usi(), "7g7f");

        let pos_hand = Position::from_sfen("4k4/9/9/9/9/9/9/9/4K4 b P 1").unwrap();
        let drop_mv = pos_hand.parse_usi_move("P*5e").expect("valid drop");
        assert_eq!(drop_mv.to_usi(), "P*5e");

        // Non-ASCII UTF-8 strings with byte length 4 or 5 must return Err without panicking.
        for bad in ["あa", "aあ", "あa+", "p*5e", "K*5e", "7g7g", "5e5d", ""] {
            assert!(
                pos.parse_usi_move(bad).is_err(),
                "expected Err for malformed USI move {bad:?}"
            );
        }
    }
}
