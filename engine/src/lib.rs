//! Core library for the `shogi-mcp-engine` USI Shogi engine.

use std::io::{self, BufRead, Write};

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

/// Processes a single USI command line and returns the response lines and termination flag.
#[must_use]
pub fn handle_usi_line(line: &str) -> UsiResponse {
    let command = line.split_whitespace().next().unwrap_or("");
    match command {
        "usi" => UsiResponse {
            lines: vec![
                format!("id name {}", engine_id_name()),
                format!("id author {ENGINE_AUTHOR}"),
                "usiok".to_string(),
            ],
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
            res.lines,
            vec![
                format!("id name {ENGINE_NAME} {ENGINE_VERSION}"),
                format!("id author {ENGINE_AUTHOR}"),
                "usiok".to_string(),
            ]
        );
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
            lines,
            vec![
                format!("id name {ENGINE_NAME} {ENGINE_VERSION}"),
                format!("id author {ENGINE_AUTHOR}"),
                "usiok".to_string(),
                "readyok".to_string(),
            ]
        );
    }
}
