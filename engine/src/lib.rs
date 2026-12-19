//! Core library for the `shogi-mcp-engine` USI Shogi engine.

pub mod bitboard;
pub mod board;
pub mod book;
pub mod eval;
pub mod level;
pub mod movegen;
pub mod position;
pub mod search;
pub mod sfen;
pub mod types;
pub mod usi;
pub mod zobrist;

use std::io::{self, BufRead, Write};

use crate::movegen::generate_legal_moves;
use crate::position::Position;

/// Display name of the engine reported in USI `id name`.
pub const ENGINE_NAME: &str = "shogi-mcp-engine";

/// Author reported in USI `id author`.
pub const ENGINE_AUTHOR: &str = "Shogi_MCP Contributors";

/// Crate version derived from `Cargo.toml`.
pub const ENGINE_VERSION: &str = env!("CARGO_PKG_VERSION");

/// Returns the formatted engine identifier (`"<name> <version>"`).
#[must_use]
pub fn engine_id_name() -> String {
    format!("{ENGINE_NAME} {ENGINE_VERSION}")
}

/// Outcome of handling a single USI input line.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UsiResponse {
    /// Output lines to write to stdout (without trailing newlines).
    pub lines: Vec<String>,
    /// Whether the USI loop should terminate after sending `lines`.
    pub should_quit: bool,
}

/// Processes a single stateless USI command line (`usi` / `isready` / `quit`).
#[must_use]
pub fn handle_usi_line(line: &str) -> UsiResponse {
    let command = line.split_whitespace().next().unwrap_or("");
    match command {
        "usi" => UsiResponse {
            lines: usi::usi_handshake_lines(),
            should_quit: false,
        },
        "isready" => UsiResponse {
            lines: vec!["readyok".to_string()],
            should_quit: false,
        },
        "quit" => UsiResponse {
            lines: Vec::new(),
            should_quit: true,
        },
        _ => UsiResponse {
            lines: Vec::new(),
            should_quit: false,
        },
    }
}

/// Runs the full stateful USI protocol session over `reader` and `writer` until `quit` or EOF.
///
/// # Errors
///
/// Returns an `io::Error` if reading from `reader` or writing/flushing to `writer` fails.
pub fn run_usi_session<R, W>(reader: R, writer: W) -> io::Result<()>
where
    R: BufRead,
    W: Write + Send + 'static,
{
    let mut engine = usi::UsiEngine::new();
    engine.run_loop(reader, writer)
}

/// Runs the USI command loop over the given buffered reader and writer until `quit` or EOF.
///
/// # Errors
///
/// Returns an `io::Error` if reading from `reader` or writing/flushing to `writer` fails.
pub fn run_usi_loop<R: BufRead, W: Write>(mut reader: R, writer: &mut W) -> io::Result<()> {
    let mut line = String::new();
    loop {
        line.clear();
        let bytes_read = reader.read_line(&mut line)?;
        if bytes_read == 0 {
            break;
        }
        let response = handle_usi_line(&line);
        for out_line in response.lines {
            writeln!(writer, "{out_line}")?;
        }
        writer.flush()?;
        if response.should_quit {
            break;
        }
    }
    Ok(())
}

/// Batch mode for cross-checking legal move generation: reads one SFEN per line from `reader`
/// and writes the sorted, space-separated USI legal moves (or `ERROR <msg>`) to `writer`.
///
/// # Errors
///
/// Returns an `io::Error` if reading from `reader` or writing/flushing to `writer` fails.
pub fn run_legal_moves_batch<R: BufRead, W: Write>(
    mut reader: R,
    writer: &mut W,
) -> io::Result<()> {
    let mut line = String::new();
    loop {
        line.clear();
        let bytes_read = reader.read_line(&mut line)?;
        if bytes_read == 0 {
            break;
        }
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        match Position::from_sfen(trimmed) {
            Ok(pos) => {
                let mut usi_moves: Vec<String> = generate_legal_moves(&pos)
                    .into_iter()
                    .map(types::Move::to_usi)
                    .collect();
                usi_moves.sort();
                writeln!(writer, "{}", usi_moves.join(" "))?;
            }
            Err(err) => {
                writeln!(writer, "ERROR {err}")?;
            }
        }
    }
    writer.flush()
}

/// Computes the exact number of legal leaf nodes at `depth` plies from `pos` (Perft).
#[must_use]
pub fn perft(pos: &mut Position, depth: u32) -> u64 {
    if depth == 0 {
        return 1;
    }
    let moves = generate_legal_moves(pos);
    if depth == 1 {
        return moves.len() as u64;
    }
    let mut nodes = 0u64;
    for mv in moves {
        let undo = pos.make_move(mv);
        nodes += perft(pos, depth - 1);
        pos.unmake_move(mv, undo);
    }
    nodes
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    #[test]
    fn engine_metadata_is_non_empty() {
        assert_eq!(ENGINE_NAME, "shogi-mcp-engine");
        assert!(!ENGINE_VERSION.is_empty());
        assert_eq!(engine_id_name(), format!("{ENGINE_NAME} {ENGINE_VERSION}"));
    }

    #[test]
    fn handle_usi_command_returns_id_and_usiok() {
        let res = handle_usi_line("usi\r\n");
        assert!(!res.should_quit);
        assert_eq!(
            res.lines.first().map(String::as_str),
            Some(format!("id name {ENGINE_NAME} {ENGINE_VERSION}").as_str())
        );
        assert_eq!(
            res.lines.get(1).map(String::as_str),
            Some(format!("id author {ENGINE_AUTHOR}").as_str())
        );
        assert!(
            res.lines
                .iter()
                .any(|l| l.starts_with("option name USI_Hash "))
        );
        assert!(
            res.lines
                .iter()
                .any(|l| l.starts_with("option name StrengthLevel "))
        );
        assert_eq!(res.lines.last().map(String::as_str), Some("usiok"));
    }

    #[test]
    fn handle_isready_returns_readyok() {
        let res = handle_usi_line("  isready  \n");
        assert!(!res.should_quit);
        assert_eq!(res.lines, vec!["readyok".to_string()]);
    }

    #[test]
    fn handle_quit_signals_termination() {
        let res = handle_usi_line("quit\n");
        assert!(res.should_quit);
        assert!(res.lines.is_empty());
    }

    #[test]
    fn handle_unknown_and_blank_lines_are_ignored() {
        assert_eq!(
            handle_usi_line("   \n"),
            UsiResponse {
                lines: Vec::new(),
                should_quit: false,
            }
        );
        assert_eq!(
            handle_usi_line("usinewgame\n"),
            UsiResponse {
                lines: Vec::new(),
                should_quit: false,
            }
        );
    }

    #[test]
    fn run_usi_loop_processes_session_until_quit() {
        let input = Cursor::new(b"usi\nisready\nquit\nisready\n");
        let mut output = Vec::new();
        run_usi_loop(input, &mut output).expect("USI loop should succeed");

        let text = String::from_utf8(output).expect("output should be valid UTF-8");
        let lines: Vec<&str> = text.lines().collect();
        assert_eq!(
            lines.first().copied(),
            Some(format!("id name {ENGINE_NAME} {ENGINE_VERSION}").as_str())
        );
        assert!(lines.contains(&"usiok"));
        assert_eq!(lines.last().copied(), Some("readyok"));
        assert_eq!(lines.iter().filter(|&&l| l == "readyok").count(), 1);
    }

    #[test]
    fn run_legal_moves_batch_outputs_sorted_startpos_moves() {
        let input = Cursor::new(format!("{}\n", sfen::STARTPOS_SFEN));
        let mut output = Vec::new();
        run_legal_moves_batch(input, &mut output).expect("batch mode should succeed");
        let text = String::from_utf8(output).expect("valid utf-8");
        let moves: Vec<&str> = text.split_whitespace().collect();
        assert_eq!(moves.len(), 30);
        let mut sorted = moves.clone();
        sorted.sort_unstable();
        assert_eq!(moves, sorted);
    }
}
