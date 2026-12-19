//! CLI entrypoint for the `shogi-mcp-engine` USI Shogi engine.

use std::env;
use std::io;
use std::process::ExitCode;

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let stdin = io::stdin();

    let result = if args.first().map(String::as_str) == Some("--legal-moves") {
        let stdout = io::stdout();
        let mut stdout_lock = stdout.lock();
        shogi_mcp_engine::run_legal_moves_batch(stdin.lock(), &mut stdout_lock)
    } else {
        shogi_mcp_engine::run_usi_session(stdin.lock(), io::stdout())
    };

    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("shogi-mcp-engine I/O error: {err}");
            ExitCode::FAILURE
        }
    }
}
