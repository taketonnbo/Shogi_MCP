//! End-to-end CLI integration tests for the `shogi-mcp-engine` USI binary
//! (`CN-ENG-001`..`CN-ENG-004`, `CN-ENG-INV-001`, `CN-ENG-INV-004`).

use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

use shogi_mcp_engine::movegen::generate_legal_moves;
use shogi_mcp_engine::position::Position;

struct UsiProcess {
    child: Child,
    stdin: ChildStdin,
    rx: mpsc::Receiver<String>,
}

impl UsiProcess {
    fn spawn() -> Self {
        let mut child = Command::new(env!("CARGO_BIN_EXE_shogi-mcp-engine"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("failed to spawn shogi-mcp-engine binary");

        let stdin = child.stdin.take().expect("stdin should be piped");
        let stdout = child.stdout.take().expect("stdout should be piped");
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let reader = BufReader::new(stdout);
            for line in reader.lines() {
                match line {
                    Ok(l) => {
                        if tx.send(l).is_err() {
                            break;
                        }
                    }
                    Err(_) => break,
                }
            }
        });

        Self { child, stdin, rx }
    }

    fn send(&mut self, cmd: &str) {
        writeln!(self.stdin, "{cmd}").expect("write to engine stdin");
        self.stdin.flush().expect("flush engine stdin");
    }

    fn read_until<F>(&self, timeout: Duration, mut predicate: F) -> Vec<String>
    where
        F: FnMut(&str) -> bool,
    {
        let deadline = Instant::now() + timeout;
        let mut lines = Vec::new();
        loop {
            let remaining = deadline.saturating_duration_since(Instant::now());
            assert!(
                !remaining.is_zero(),
                "timed out waiting for USI output; received so far: {lines:?}"
            );
            let line = self
                .rx
                .recv_timeout(remaining)
                .unwrap_or_else(|e| panic!("channel error ({e}); received so far: {lines:?}"));
            let matched = predicate(&line);
            lines.push(line);
            if matched {
                return lines;
            }
        }
    }

    fn quit_and_wait(mut self) {
        self.send("quit");
        drop(self.stdin);
        let status = self
            .child
            .wait()
            .expect("engine process should exit cleanly");
        assert!(status.success(), "engine exited with non-zero: {status:?}");
    }
}

#[test]
fn cli_binary_responds_to_usi_isready_and_quit() {
    let mut proc = UsiProcess::spawn();
    proc.send("usi");
    let usi_lines = proc.read_until(Duration::from_secs(5), |l| l == "usiok");
    assert!(usi_lines[0].starts_with("id name shogi-mcp-engine "));
    assert_eq!(usi_lines[1], "id author Shogi_MCP Contributors");
    assert!(
        usi_lines
            .iter()
            .any(|l| l.starts_with("option name USI_Hash "))
    );
    assert!(
        usi_lines
            .iter()
            .any(|l| l.starts_with("option name MultiPV "))
    );
    assert!(
        usi_lines
            .iter()
            .any(|l| l.starts_with("option name StrengthLevel "))
    );
    assert_eq!(usi_lines.last().map(String::as_str), Some("usiok"));

    proc.send("isready");
    let ready_lines = proc.read_until(Duration::from_secs(5), |l| l == "readyok");
    assert_eq!(ready_lines, vec!["readyok".to_string()]);

    proc.quit_and_wait();
}

#[test]
fn cli_multipv_analysis_outputs_legal_candidates_and_bestmove() {
    let mut proc = UsiProcess::spawn();
    proc.send("usi");
    proc.read_until(Duration::from_secs(5), |l| l == "usiok");

    proc.send("setoption name USI_Hash value 8");
    proc.send("setoption name MultiPV value 3");
    proc.send("setoption name StrengthLevel value matsu");
    proc.send("setoption name OwnBook value false");
    proc.send("isready");
    proc.read_until(Duration::from_secs(5), |l| l == "readyok");

    proc.send("usinewgame");
    proc.send("position startpos moves 7g7f 3c3d");
    proc.send("go depth 2");
    let go_lines = proc.read_until(Duration::from_secs(10), |l| l.starts_with("bestmove "));

    let mut expected_pos = Position::startpos();
    for usi in ["7g7f", "3c3d"] {
        let mv = expected_pos.parse_usi_move(usi).unwrap();
        expected_pos.make_move(mv);
    }
    let legal = generate_legal_moves(&expected_pos);

    for rank in 1..=3 {
        let tag = format!("multipv {rank} ");
        let info = go_lines
            .iter()
            .rev()
            .find(|l| l.starts_with("info ") && l.contains(&tag))
            .unwrap_or_else(|| panic!("missing {tag} in {go_lines:?}"));
        let pv_part = info
            .split(" pv ")
            .nth(1)
            .expect("info line must contain pv");
        let first_move = pv_part
            .split_whitespace()
            .next()
            .expect("pv must contain first move");
        let parsed = expected_pos
            .parse_usi_move(first_move)
            .expect("pv first move must parse");
        assert!(
            legal.contains(&parsed),
            "MultiPV move {first_move} must be legal"
        );
    }

    let best_line = go_lines.last().unwrap();
    let best_usi = best_line.strip_prefix("bestmove ").unwrap();
    let parsed_best = expected_pos
        .parse_usi_move(best_usi)
        .expect("bestmove must parse");
    assert!(legal.contains(&parsed_best), "bestmove must be legal");

    proc.quit_and_wait();
}

#[test]
fn cli_go_infinite_stops_promptly_and_handles_checkmate_and_malformed_commands() {
    let mut proc = UsiProcess::spawn();
    proc.send("usi");
    proc.read_until(Duration::from_secs(5), |l| l == "usiok");
    proc.send("setoption name USI_Hash value 4");
    proc.send("setoption name StrengthLevel value matsu");
    proc.send("setoption name OwnBook value false");
    proc.send("isready");
    proc.read_until(Duration::from_secs(5), |l| l == "readyok");

    // 1. Unknown / malformed commands must not crash the engine
    proc.send("foobar_unknown_cmd 123");
    proc.send("setoption name UnknownOption value abc");
    proc.send("position sfen malformed_sfen_here");
    let err_lines = proc.read_until(Duration::from_secs(5), |l| {
        l.starts_with("info string error ")
    });
    assert!(!err_lines.is_empty());

    // 2. go infinite -> stop interrupts promptly with legal bestmove
    proc.send("position startpos");
    proc.send("go infinite");
    thread::sleep(Duration::from_millis(80));
    let stop_start = Instant::now();
    proc.send("stop");
    let stop_lines = proc.read_until(Duration::from_secs(5), |l| l.starts_with("bestmove "));
    assert!(
        stop_start.elapsed() < Duration::from_secs(2),
        "stop should terminate go infinite promptly"
    );
    let best_usi = stop_lines
        .last()
        .unwrap()
        .strip_prefix("bestmove ")
        .unwrap();
    let start_pos = Position::startpos();
    let mv = start_pos
        .parse_usi_move(best_usi)
        .expect("bestmove after stop must be valid");
    assert!(generate_legal_moves(&start_pos).contains(&mv));

    // 3. Checkmate position returns `bestmove resign`
    proc.send("position sfen 4k4/4G4/4K4/9/9/9/9/9/9 w - 2");
    proc.send("go movetime 100");
    let mate_lines = proc.read_until(Duration::from_secs(5), |l| l.starts_with("bestmove "));
    assert_eq!(
        mate_lines.last().map(String::as_str),
        Some("bestmove resign")
    );

    // 4. `go infinite` under default Take + OwnBook=true must wait for `stop` before emitting `bestmove`
    proc.send("setoption name StrengthLevel value take");
    proc.send("setoption name OwnBook value true");
    proc.send("position sfen 4k4/4G4/4K4/9/9/9/9/9/9 w - 2");
    proc.send("go infinite");
    assert!(
        proc.rx.recv_timeout(Duration::from_millis(60)).is_err(),
        "go infinite must not emit bestmove before receiving stop"
    );
    proc.send("stop");
    let inf_stop_lines = proc.read_until(Duration::from_secs(5), |l| l.starts_with("bestmove "));
    assert_eq!(
        inf_stop_lines.last().map(String::as_str),
        Some("bestmove resign")
    );

    proc.quit_and_wait();
}
