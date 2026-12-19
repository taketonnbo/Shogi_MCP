//! Built-in MIT-licensed lightweight opening book covering classic Shogi openings
//! (Ibisha, Furibisha, Yagura, Kakugawari, Aigakari, Shikenbisha, Nakabisha).
//!
//! All entries are constructed from `Position::startpos()` by replaying verified legal move
//! sequences, guaranteeing 100% rule compliance (`CN-ENG-INV-001`, `CN-ENG-INV-003`).

use std::collections::HashMap;
use std::sync::OnceLock;

use crate::movegen::generate_legal_moves;
use crate::position::Position;
use crate::types::Move;

/// A candidate opening move stored in the built-in book.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BookEntry {
    /// Legal move for the booked position.
    pub mv: Move,
    /// Relative preference weight (higher = more canonical).
    pub weight: u16,
}

/// Curated classic opening lines (MIT original data).
/// Each tuple is `(weight, sequence of USI moves from startpos)`.
const OPENING_LINES: &[(u16, &[&str])] = &[
    // --- 居飛車系（角換わり / 矢倉 / 相掛かり） ---
    // 角換わり基本形 (Kakugawari)
    (
        100,
        &[
            "7g7f", "8c8d", "2g2f", "3c3d", "8h7g", "8d8e", "6i7h", "4a3b", "2f2e",
        ],
    ),
    (
        95,
        &[
            "7g7f", "8c8d", "2g2f", "3c3d", "2f2e", "2b3c", "7i6h", "8d8e", "8h7g", "7a6b",
        ],
    ),
    // 矢倉基本形 (Yagura)
    (
        95,
        &[
            "7g7f", "8c8d", "7i6h", "3c3d", "6g6f", "7a6b", "5g5f", "5c5d", "4i4h", "4a3b",
        ],
    ),
    (
        85,
        &[
            "7g7f", "8c8d", "2g2f", "8d8e", "6i7h", "3c3d", "6g6f", "7a6b", "7i6h",
        ],
    ),
    // 相掛かり基本形 (Aigakari)
    (
        90,
        &[
            "2g2f", "8c8d", "2f2e", "8d8e", "6i7h", "4a3b", "2e2d", "2c2d", "2h2d",
        ],
    ),
    (
        85,
        &[
            "2g2f", "8c8d", "2f2e", "8d8e", "7g7f", "4a3b", "8h7g", "3c3d",
        ],
    ),
    // 横歩取り入口 (Yokofudori)
    (
        75,
        &[
            "7g7f", "3c3d", "2g2f", "8c8d", "2f2e", "8d8e", "6i7h", "4a3b", "2e2d", "2c2d", "2h2d",
        ],
    ),
    // --- 振り飛車系（四間飛車 / 中飛車 / 三間飛車） ---
    // 先手四間飛車 (Sente Shikenbisha)
    (
        85,
        &[
            "7g7f", "3c3d", "6g6f", "8c8d", "2h6h", "8d8e", "8h7g", "7a6b", "4i3h", "5a4b",
        ],
    ),
    (
        80,
        &[
            "7g7f", "8c8d", "6g6f", "3c3d", "2h6h", "8d8e", "8h7g", "6a5b", "4i3h",
        ],
    ),
    // 先手中飛車 (Sente Nakabisha)
    (
        75,
        &[
            "5g5f", "8c8d", "2h5h", "3c3d", "7g7f", "8d8e", "8h7g", "7a6b", "5f5e",
        ],
    ),
    (
        70,
        &["7g7f", "3c3d", "5g5f", "8c8d", "2h5h", "8d8e", "8h7g"],
    ),
    // 後手四間飛車・ゴキゲン中飛車対策
    (
        80,
        &[
            "7g7f", "3c3d", "2g2f", "4c4d", "2f2e", "2b3c", "4i4h", "8b4b", "5i6h", "5a6b",
        ],
    ),
    (
        75,
        &[
            "7g7f", "3c3d", "2g2f", "5c5d", "2f2e", "8b5b", "5i6h", "5d5e",
        ],
    ),
    // 三間飛車 (Sankenbisha)
    (
        70,
        &[
            "7g7f", "3c3d", "6g6f", "8c8d", "2h7h", "8d8e", "8h7g", "7a6b",
        ],
    ),
];

type BookMap = HashMap<u64, Vec<BookEntry>>;

static BOOK: OnceLock<BookMap> = OnceLock::new();

fn build_book() -> BookMap {
    let mut map: BookMap = HashMap::new();

    for &(weight, line) in OPENING_LINES {
        let mut pos = Position::startpos();
        for &usi in line {
            let Ok(mv) = pos.parse_usi_move(usi) else {
                break;
            };
            let legal = generate_legal_moves(&pos);
            if !legal.contains(&mv) {
                break;
            }
            let entries = map.entry(pos.hash).or_default();
            if let Some(existing) = entries.iter_mut().find(|e| e.mv == mv) {
                existing.weight = existing.weight.saturating_add(weight);
            } else {
                entries.push(BookEntry { mv, weight });
            }
            pos.make_move(mv);
        }
    }

    for entries in map.values_mut() {
        entries.sort_by(|a, b| {
            b.weight
                .cmp(&a.weight)
                .then_with(|| a.mv.raw().cmp(&b.mv.raw()))
        });
    }

    map
}

/// Returns the sorted opening book candidate moves for `pos` (validated against current legal moves).
#[must_use]
pub fn lookup(pos: &Position) -> Vec<BookEntry> {
    let book = BOOK.get_or_init(build_book);
    let Some(entries) = book.get(&pos.hash) else {
        return Vec::new();
    };
    // Double-check against legal moves to guard against any theoretical 64-bit hash collision
    let legal = generate_legal_moves(pos);
    entries
        .iter()
        .copied()
        .filter(|e| legal.contains(&e.mv))
        .collect()
}

/// Returns the highest-weight legal opening book move for `pos`, if present.
#[must_use]
pub fn best_move(pos: &Position) -> Option<Move> {
    lookup(pos).first().map(|e| e.mv)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn startpos_book_returns_valid_canonical_openings() {
        let pos = Position::startpos();
        let entries = lookup(&pos);
        assert!(
            entries.len() >= 3,
            "startpos should have >= 3 opening choices (7g7f, 2g2f, 5g5f)"
        );
        let usis: Vec<String> = entries.iter().map(|e| e.mv.to_usi()).collect();
        assert!(usis.contains(&"7g7f".to_string()));
        assert!(usis.contains(&"2g2f".to_string()));
        assert!(usis.contains(&"5g5f".to_string()));
    }

    #[test]
    fn all_defined_opening_lines_contain_only_legal_moves() {
        for &(weight, line) in OPENING_LINES {
            assert!(weight > 0);
            let mut pos = Position::startpos();
            for (ply, &usi) in line.iter().enumerate() {
                let mv = pos
                    .parse_usi_move(usi)
                    .unwrap_or_else(|e| panic!("book move {usi} at ply {ply} failed parse: {e}"));
                let legal = generate_legal_moves(&pos);
                assert!(
                    legal.contains(&mv),
                    "book move {usi} at ply {ply} is not legal in line {line:?}"
                );
                pos.make_move(mv);
            }
        }
    }
}
