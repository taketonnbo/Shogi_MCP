use std::io::Write;
use std::process::{Command, Stdio};

#[test]
fn cli_binary_responds_to_usi_isready_and_quit() {
    let mut child = Command::new(env!("CARGO_BIN_EXE_shogi-mcp-engine"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("failed to spawn shogi-mcp-engine binary");

    {
        let stdin = child.stdin.as_mut().expect("stdin should be piped");
        stdin
            .write_all(b"usi\nisready\nquit\n")
            .expect("failed to write USI commands to stdin");
    }

    let output = child
        .wait_with_output()
        .expect("failed to wait for shogi-mcp-engine");
    assert!(
        output.status.success(),
        "engine exited with non-zero status: {:?}, stderr={}",
        output.status,
        String::from_utf8_lossy(&output.stderr)
    );

    let stdout = String::from_utf8(output.stdout).expect("stdout must be UTF-8");
    let lines: Vec<&str> = stdout.lines().collect();
    assert_eq!(lines.len(), 4, "unexpected output lines: {lines:?}");
    assert!(lines[0].starts_with("id name shogi-mcp-engine "));
    assert_eq!(lines[1], "id author Shogi_MCP Contributors");
    assert_eq!(lines[2], "usiok");
    assert_eq!(lines[3], "readyok");
}
