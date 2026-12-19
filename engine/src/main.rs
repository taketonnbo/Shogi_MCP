//! CLI entrypoint for the `shogi-mcp-engine` USI Shogi engine.

use std::io;
use std::process::ExitCode;

fn main() -> ExitCode {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut stdout_lock = stdout.lock();

    match shogi_mcp_engine::run_usi_loop(stdin.lock(), &mut stdout_lock) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("shogi-mcp-engine I/O error: {err}");
            ExitCode::FAILURE
        }
    }
}
