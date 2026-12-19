//! Full USI (Universal Shogi Interface) protocol controller with async search worker,
//! clean `stop`/`quit` cancellation, MultiPV `info` streaming, and `StrengthLevel` support
//! (`CN-ENG-001`..`CN-ENG-004`, `CN-ENG-INV-001`, `CN-ENG-INV-004`).

use std::io::{self, BufRead, Write};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::level::StrengthLevel;
use crate::movegen::generate_legal_moves;
use crate::position::Position;
use crate::search::{DEFAULT_TT_MB, MAX_TT_MB, SearchResult, Searcher};
use crate::types::Color;
use crate::{ENGINE_AUTHOR, engine_id_name};

/// Maximum permitted `Threads` USI option (resource safety bound).
pub const MAX_THREADS: usize = 4;

/// Maximum permitted `MultiPV` USI option.
pub const MAX_MULTIPV: usize = 10;

/// Active USI engine options.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UsiOptions {
    /// Transposition table memory limit in MiB (`1..=256`).
    pub hash_mb: usize,
    /// Configured thread count (`1..=4`; accepted for USI compatibility while current search runs single-threaded).
    pub threads: usize,
    /// Number of MultiPV candidate lines (`1..=10`).
    pub multi_pv: usize,
    /// Active strength tier (`ume` / `take` / `matsu`).
    pub strength_level: StrengthLevel,
    /// Whether the built-in opening book is enabled.
    pub own_book: bool,
}

impl Default for UsiOptions {
    fn default() -> Self {
        Self {
            hash_mb: DEFAULT_TT_MB,
            threads: 1,
            multi_pv: 1,
            strength_level: StrengthLevel::default(),
            own_book: true,
        }
    }
}

/// Parsed parameters of a USI `go` command.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct GoCommand {
    /// Explicit fixed thinking time in milliseconds.
    pub movetime: Option<u64>,
    /// Explicit maximum search depth.
    pub depth: Option<u8>,
    /// Explicit maximum node count.
    pub nodes: Option<u64>,
    /// Black remaining time in ms.
    pub btime: Option<u64>,
    /// White remaining time in ms.
    pub wtime: Option<u64>,
    /// Byoyomi per move in ms.
    pub byoyomi: Option<u64>,
    /// Black Fischer increment in ms.
    pub binc: Option<u64>,
    /// White Fischer increment in ms.
    pub winc: Option<u64>,
    /// Infinite analysis until `stop`.
    pub infinite: bool,
}

impl GoCommand {
    /// Parses tokens following `"go"`.
    #[must_use]
    pub fn parse(tokens: &[&str]) -> Self {
        let mut cmd = Self::default();
        let mut i = 0usize;
        while i < tokens.len() {
            match tokens[i] {
                "movetime" => {
                    if let Some(v) = tokens.get(i + 1).and_then(|s| s.parse::<u64>().ok()) {
                        cmd.movetime = Some(v);
                        i += 1;
                    }
                }
                "depth" => {
                    if let Some(v) = tokens.get(i + 1).and_then(|s| s.parse::<u8>().ok()) {
                        cmd.depth = Some(v);
                        i += 1;
                    }
                }
                "nodes" => {
                    if let Some(v) = tokens.get(i + 1).and_then(|s| s.parse::<u64>().ok()) {
                        cmd.nodes = Some(v);
                        i += 1;
                    }
                }
                "btime" => {
                    if let Some(v) = tokens.get(i + 1).and_then(|s| s.parse::<u64>().ok()) {
                        cmd.btime = Some(v);
                        i += 1;
                    }
                }
                "wtime" => {
                    if let Some(v) = tokens.get(i + 1).and_then(|s| s.parse::<u64>().ok()) {
                        cmd.wtime = Some(v);
                        i += 1;
                    }
                }
                "byoyomi" => {
                    if let Some(v) = tokens.get(i + 1).and_then(|s| s.parse::<u64>().ok()) {
                        cmd.byoyomi = Some(v);
                        i += 1;
                    }
                }
                "binc" => {
                    if let Some(v) = tokens.get(i + 1).and_then(|s| s.parse::<u64>().ok()) {
                        cmd.binc = Some(v);
                        i += 1;
                    }
                }
                "winc" => {
                    if let Some(v) = tokens.get(i + 1).and_then(|s| s.parse::<u64>().ok()) {
                        cmd.winc = Some(v);
                        i += 1;
                    }
                }
                "infinite" | "ponder" => {
                    cmd.infinite = true;
                }
                _ => {}
            }
            i += 1;
        }
        cmd
    }

    /// Computes an explicit movetime budget (ms) if `movetime` or clock parameters were provided.
    #[must_use]
    pub fn effective_movetime_ms(&self, side: Color, level: StrengthLevel) -> Option<u64> {
        if let Some(mt) = self.movetime {
            return Some(mt);
        }
        if self.infinite {
            return None;
        }
        let (rem, inc) = match side {
            Color::Black => (self.btime, self.binc.unwrap_or(0)),
            Color::White => (self.wtime, self.winc.unwrap_or(0)),
        };
        if rem.is_none() && self.byoyomi.is_none() {
            return None;
        }
        let byo = self.byoyomi.unwrap_or(0);
        let from_clock = rem.unwrap_or(0) / 30 + inc / 2 + byo.saturating_mul(8) / 10;
        let max_cap = level.profile().default_movetime_ms.max(5_000);
        Some(from_clock.clamp(50, max_cap))
    }
}

/// Returns the standard `usi` handshake response lines including all supported `option` declarations.
#[must_use]
pub fn usi_handshake_lines() -> Vec<String> {
    vec![
        format!("id name {}", engine_id_name()),
        format!("id author {ENGINE_AUTHOR}"),
        format!("option name USI_Hash type spin default {DEFAULT_TT_MB} min 1 max {MAX_TT_MB}"),
        format!("option name Threads type spin default 1 min 1 max {MAX_THREADS}"),
        format!("option name MultiPV type spin default 1 min 1 max {MAX_MULTIPV}"),
        "option name StrengthLevel type combo default take var ume var take var matsu".to_string(),
        "option name OwnBook type check default true".to_string(),
        "usiok".to_string(),
    ]
}

/// Formats all MultiPV lines of a `SearchResult` into standard USI `info` strings.
#[must_use]
pub fn format_info_lines(result: &SearchResult, max_lines: usize) -> Vec<String> {
    let mut out = Vec::with_capacity(result.lines.len().min(max_lines));
    let time_ms = result.elapsed_ms;
    let nodes = result.nodes;
    for line in result.lines.iter().take(max_lines.max(1)) {
        let pv_str: String = line
            .pv
            .iter()
            .map(|m| m.to_usi())
            .collect::<Vec<_>>()
            .join(" ");
        let seldepth = line.depth.max(line.pv.len().min(u8::MAX as usize) as u8);
        out.push(format!(
            "info depth {} seldepth {} multipv {} score {} nodes {} time {} pv {}",
            line.depth,
            seldepth,
            line.rank,
            line.score.to_usi_string(),
            nodes,
            time_ms,
            pv_str
        ));
    }
    out
}

/// Parses a USI `position` command (`startpos [moves ...]` or `sfen <4 fields> [moves ...]`).
///
/// # Errors
///
/// Returns a descriptive error string if the syntax, SFEN, or any move in `moves` is invalid or illegal.
pub fn parse_position_command(tokens: &[&str]) -> Result<Position, String> {
    if tokens.is_empty() {
        return Err("missing position specifier (expected 'startpos' or 'sfen')".to_string());
    }

    let (mut pos, moves_start) = match tokens[0] {
        "startpos" => (Position::startpos(), 1usize),
        "sfen" => {
            // Find optional "moves" keyword or end of tokens; SFEN has 3 or 4 fields
            let sfen_end = tokens[1..]
                .iter()
                .position(|&t| t == "moves")
                .map_or(tokens.len(), |idx| 1 + idx);
            if sfen_end < 4 {
                return Err("incomplete SFEN in position command".to_string());
            }
            let sfen_str = tokens[1..sfen_end].join(" ");
            let p = Position::from_sfen(&sfen_str).map_err(|e| format!("invalid SFEN: {e}"))?;
            (p, sfen_end)
        }
        other => return Err(format!("unexpected position token: {other:?}")),
    };

    if let Some(&kw) = tokens.get(moves_start) {
        if kw != "moves" {
            return Err(format!("expected 'moves', got {kw:?}"));
        }
        for &move_str in &tokens[(moves_start + 1)..] {
            let mv = pos
                .parse_usi_move(move_str)
                .map_err(|e| format!("invalid move {move_str:?}: {e}"))?;
            let legal = generate_legal_moves(&pos);
            if !legal.contains(&mv) {
                return Err(format!("illegal move in position command: {move_str:?}"));
            }
            pos.make_move(mv);
        }
    }

    Ok(pos)
}

/// Stateful USI protocol session managing engine options, current position, and async search worker.
pub struct UsiEngine {
    options: UsiOptions,
    position: Position,
    searcher: Option<Searcher>,
    active_stop: Option<Arc<AtomicBool>>,
    active_worker: Option<JoinHandle<Searcher>>,
    hash_dirty: bool,
}

impl Default for UsiEngine {
    fn default() -> Self {
        Self::new()
    }
}

impl UsiEngine {
    /// Creates a new USI engine session initialized to `startpos` and default options.
    #[must_use]
    pub fn new() -> Self {
        Self {
            options: UsiOptions::default(),
            position: Position::startpos(),
            searcher: None,
            active_stop: None,
            active_worker: None,
            hash_dirty: false,
        }
    }

    /// Returns current USI options.
    #[must_use]
    pub const fn options(&self) -> &UsiOptions {
        &self.options
    }

    /// Returns the current board position.
    #[must_use]
    pub const fn position(&self) -> &Position {
        &self.position
    }

    /// Ensures the internal `Searcher` is initialized and synchronized with `USI_Hash`.
    fn ensure_searcher(&mut self) -> &mut Searcher {
        if self.searcher.is_none() {
            self.searcher = Some(Searcher::new(self.options.hash_mb));
            self.hash_dirty = false;
        } else if self.hash_dirty {
            if let Some(s) = self.searcher.as_mut() {
                s.resize_tt(self.options.hash_mb);
            }
            self.hash_dirty = false;
        }
        self.searcher.as_mut().expect("searcher must exist")
    }

    /// Signals any active search worker to stop and joins it to reclaim `Searcher` cleanly.
    pub fn stop_and_join_worker(&mut self) {
        if let Some(flag) = self.active_stop.take() {
            flag.store(true, Ordering::SeqCst);
        }
        if let Some(handle) = self.active_worker.take() {
            match handle.join() {
                Ok(searcher) => self.searcher = Some(searcher),
                Err(_) => {
                    // Recover cleanly if worker panicked unexpectedly
                    self.searcher = Some(Searcher::new(self.options.hash_mb));
                    self.hash_dirty = false;
                }
            }
        }
    }

    /// Applies a `setoption name <Name> [value <Value>]` command.
    pub fn apply_setoption(&mut self, tokens: &[&str]) {
        // Parse tokens: name <n...> [value <v...>]
        let Some(name_pos) = tokens.iter().position(|&t| t.eq_ignore_ascii_case("name")) else {
            return;
        };
        let value_pos = tokens.iter().position(|&t| t.eq_ignore_ascii_case("value"));
        let name_end = value_pos.unwrap_or(tokens.len());
        if name_pos + 1 >= name_end {
            return;
        }
        let name = tokens[(name_pos + 1)..name_end].join(" ");
        let value = value_pos
            .map(|vp| tokens[(vp + 1)..].join(" "))
            .unwrap_or_default();

        match name.to_ascii_lowercase().as_str() {
            "usi_hash" | "hash" => {
                if let Ok(mb) = value.trim().parse::<usize>() {
                    let clamped = mb.clamp(1, MAX_TT_MB);
                    if clamped != self.options.hash_mb {
                        self.options.hash_mb = clamped;
                        self.hash_dirty = true;
                    }
                }
            }
            "threads" => {
                if let Ok(t) = value.trim().parse::<usize>() {
                    self.options.threads = t.clamp(1, MAX_THREADS);
                }
            }
            "multipv" => {
                if let Ok(m) = value.trim().parse::<usize>() {
                    self.options.multi_pv = m.clamp(1, MAX_MULTIPV);
                }
            }
            "strengthlevel" => {
                if let Some(level) = StrengthLevel::parse_usi(&value) {
                    self.options.strength_level = level;
                }
            }
            "ownbook" => match value.trim().to_ascii_lowercase().as_str() {
                "true" | "1" | "on" => self.options.own_book = true,
                "false" | "0" | "off" => self.options.own_book = false,
                _ => {}
            },
            _ => {}
        }
    }

    /// Runs the interactive USI session loop over `reader` and `writer` until `quit` or EOF.
    ///
    /// # Errors
    ///
    /// Returns an `io::Error` if reading from `reader` or writing/flushing to `writer` fails.
    pub fn run_loop<R, W>(&mut self, mut reader: R, writer: W) -> io::Result<()>
    where
        R: BufRead,
        W: Write + Send + 'static,
    {
        let shared_writer = Arc::new(Mutex::new(writer));
        let mut line = String::new();

        loop {
            line.clear();
            let bytes = reader.read_line(&mut line)?;
            if bytes == 0 {
                break;
            }
            let tokens: Vec<&str> = line.split_whitespace().collect();
            let Some(&cmd) = tokens.first() else {
                continue;
            };

            match cmd {
                "usi" => {
                    write_lines(&shared_writer, &usi_handshake_lines())?;
                }
                "isready" => {
                    self.stop_and_join_worker();
                    let _ = self.ensure_searcher();
                    write_lines(&shared_writer, &["readyok".to_string()])?;
                }
                "setoption" => {
                    self.stop_and_join_worker();
                    self.apply_setoption(&tokens[1..]);
                }
                "usinewgame" => {
                    self.stop_and_join_worker();
                    self.ensure_searcher().clear();
                    self.position = Position::startpos();
                }
                "position" => {
                    self.stop_and_join_worker();
                    match parse_position_command(&tokens[1..]) {
                        Ok(pos) => self.position = pos,
                        Err(err) => {
                            write_lines(&shared_writer, &[format!("info string error {err}")])?;
                        }
                    }
                }
                "go" => {
                    self.stop_and_join_worker();
                    let go_cmd = GoCommand::parse(&tokens[1..]);
                    self.spawn_search(go_cmd, Arc::clone(&shared_writer));
                }
                "stop" => {
                    self.stop_and_join_worker();
                }
                "quit" => {
                    self.stop_and_join_worker();
                    break;
                }
                _ => {
                    // Unknown commands are ignored per USI specification
                }
            }
        }

        // Guarantee worker thread is stopped and joined before exiting on EOF
        self.stop_and_join_worker();
        Ok(())
    }

    fn spawn_search<W>(&mut self, go_cmd: GoCommand, writer: Arc<Mutex<W>>)
    where
        W: Write + Send + 'static,
    {
        // Initialize searcher lazily (and resize TT if USI_Hash changed)
        let _ = self.ensure_searcher();
        let mut searcher = self.searcher.take().expect("searcher must exist");
        let pos = self.position.clone();
        let options = self.options.clone();
        let stop_flag = Arc::new(AtomicBool::new(false));
        let worker_stop = Arc::clone(&stop_flag);

        let effective_mt = go_cmd.effective_movetime_ms(pos.side_to_move, options.strength_level);
        let limits = options.strength_level.build_limits(
            go_cmd.depth,
            go_cmd.nodes,
            effective_mt,
            go_cmd.infinite,
            options.multi_pv,
            options.own_book,
        );
        let requested_multi_pv = options.multi_pv;
        let level = options.strength_level;
        let is_infinite = go_cmd.infinite;

        let handle = thread::spawn(move || {
            let mut emitted_info = false;
            let search_stop = Arc::clone(&worker_stop);
            let result = searcher.search_with_callback(&pos, limits, search_stop, |iter_res| {
                let info_lines = format_info_lines(iter_res, requested_multi_pv);
                if !info_lines.is_empty() {
                    emitted_info = true;
                    let _ = write_lines(&writer, &info_lines);
                }
            });

            if !emitted_info && !result.lines.is_empty() {
                let info_lines = format_info_lines(&result, requested_multi_pv);
                let _ = write_lines(&writer, &info_lines);
            }

            // Per USI specification, `go infinite` must not emit `bestmove` until `stop` (or `quit`) is received.
            if is_infinite {
                while !worker_stop.load(Ordering::Acquire) {
                    thread::sleep(std::time::Duration::from_millis(5));
                }
            }

            let best_line = if result.lines.is_empty() {
                "bestmove resign".to_string()
            } else {
                let seed = mix_seed(pos.hash, pos.ply);
                let chosen = level
                    .select_move(&result.lines, seed)
                    .or(result.best_move)
                    .map(|m| m.to_usi());
                match chosen {
                    Some(usi) => format!("bestmove {usi}"),
                    None => "bestmove resign".to_string(),
                }
            };
            let _ = write_lines(&writer, &[best_line]);

            searcher
        });

        self.active_stop = Some(stop_flag);
        self.active_worker = Some(handle);
    }
}

impl Drop for UsiEngine {
    fn drop(&mut self) {
        self.stop_and_join_worker();
    }
}

fn write_lines<W: Write>(writer: &Arc<Mutex<W>>, lines: &[String]) -> io::Result<()> {
    let mut guard = writer
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    for line in lines {
        writeln!(guard, "{line}")?;
    }
    guard.flush()
}

fn mix_seed(hash: u64, ply: u32) -> u64 {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0u64, |d| d.subsec_nanos() as u64);
    hash ^ (u64::from(ply) << 32) ^ nanos.rotate_left(17)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_position_startpos_and_sfen_with_moves() {
        let pos = parse_position_command(&["startpos", "moves", "7g7f", "3c3d"])
            .expect("valid startpos with moves");
        assert_eq!(pos.ply, 2);
        assert_eq!(pos.side_to_move, Color::Black);

        let sfen_pos = parse_position_command(&[
            "sfen",
            "4k4/9/9/9/9/9/9/9/4K4",
            "b",
            "G",
            "1",
            "moves",
            "G*5e",
        ])
        .expect("valid sfen with move");
        assert_eq!(sfen_pos.ply, 1);
        assert_eq!(sfen_pos.side_to_move, Color::White);

        // Illegal move is rejected cleanly
        assert!(parse_position_command(&["startpos", "moves", "7g7e"]).is_err());
    }

    #[test]
    fn setoption_updates_and_clamps_values() {
        let mut eng = UsiEngine::new();
        eng.apply_setoption(&["name", "USI_Hash", "value", "16"]);
        assert_eq!(eng.options().hash_mb, 16);
        eng.apply_setoption(&["name", "USI_Hash", "value", "9999"]);
        assert_eq!(eng.options().hash_mb, MAX_TT_MB);
        eng.apply_setoption(&["name", "Threads", "value", "2"]);
        assert_eq!(eng.options().threads, 2);
        eng.apply_setoption(&["name", "MultiPV", "value", "3"]);
        assert_eq!(eng.options().multi_pv, 3);
        eng.apply_setoption(&["name", "StrengthLevel", "value", "matsu"]);
        assert_eq!(eng.options().strength_level, StrengthLevel::Matsu);
        eng.apply_setoption(&["name", "OwnBook", "value", "false"]);
        assert!(!eng.options().own_book);
    }

    #[test]
    fn usi_engine_runs_session_and_outputs_info_and_bestmove() {
        use std::sync::mpsc;

        let (tx_in, rx_in) = mpsc::channel::<String>();
        let (tx_out, rx_out) = mpsc::channel::<String>();

        struct ChanReader {
            rx: mpsc::Receiver<String>,
            buf: Vec<u8>,
            pos: usize,
        }
        impl io::Read for ChanReader {
            fn read(&mut self, dst: &mut [u8]) -> io::Result<usize> {
                if self.pos >= self.buf.len() {
                    match self.rx.recv() {
                        Ok(s) => {
                            self.buf = s.into_bytes();
                            self.pos = 0;
                        }
                        Err(_) => return Ok(0),
                    }
                }
                let n = dst.len().min(self.buf.len() - self.pos);
                dst[..n].copy_from_slice(&self.buf[self.pos..self.pos + n]);
                self.pos += n;
                Ok(n)
            }
        }

        struct ChanWriter {
            tx: mpsc::Sender<String>,
            partial: String,
        }
        impl Write for ChanWriter {
            fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
                let s = String::from_utf8_lossy(buf);
                self.partial.push_str(&s);
                while let Some(nl) = self.partial.find('\n') {
                    let line = self.partial[..nl].trim_end_matches('\r').to_string();
                    self.partial.drain(..=nl);
                    let _ = self.tx.send(line);
                }
                Ok(buf.len())
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }

        let reader = io::BufReader::new(ChanReader {
            rx: rx_in,
            buf: Vec::new(),
            pos: 0,
        });
        let writer = ChanWriter {
            tx: tx_out,
            partial: String::new(),
        };

        let worker = thread::spawn(move || {
            let mut eng = UsiEngine::new();
            eng.run_loop(reader, writer)
                .expect("USI loop should succeed");
            eng.position().clone()
        });

        tx_in
            .send(
                "usi\nsetoption name USI_Hash value 4\nsetoption name MultiPV value 2\nsetoption name StrengthLevel value take\nsetoption name OwnBook value false\nisready\nposition startpos moves 7g7f 3c3d\ngo depth 2\n"
                    .to_string(),
            )
            .unwrap();

        let mut lines = Vec::new();
        loop {
            let line = rx_out
                .recv_timeout(std::time::Duration::from_secs(10))
                .expect("timed out waiting for bestmove");
            let done = line.starts_with("bestmove ");
            lines.push(line);
            if done {
                break;
            }
        }

        tx_in.send("quit\n".to_string()).unwrap();
        drop(tx_in);
        let final_pos = worker.join().expect("engine thread should exit cleanly");

        assert!(lines.iter().any(|l| l == "usiok"));
        assert!(lines.iter().any(|l| l == "readyok"));
        assert!(
            lines
                .iter()
                .any(|l| l.starts_with("info ") && l.contains("multipv 1"))
        );
        assert!(
            lines
                .iter()
                .any(|l| l.starts_with("info ") && l.contains("multipv 2"))
        );
        let best = lines
            .iter()
            .find(|l| l.starts_with("bestmove "))
            .expect("bestmove must be emitted");
        let mv_str = best.strip_prefix("bestmove ").unwrap();
        assert_ne!(mv_str, "resign");
        let parsed = final_pos.parse_usi_move(mv_str).expect("valid USI move");
        assert!(generate_legal_moves(&final_pos).contains(&parsed));
    }
}
