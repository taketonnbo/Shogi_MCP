"""Rust 将棋エンジンと Python ドメインの合法手生成 100% 一致クロス検証テスト (CN-ENG-INV-001)."""

from __future__ import annotations

import random
import subprocess
import sys
from pathlib import Path

import pytest

from shogi_mcp.domain.rules import apply_move, generate_legal_moves
from shogi_mcp.domain.sfen import STARTING_SFEN, position_to_sfen, sfen_to_position

REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_DIR = REPO_ROOT / "engine"

# 各種ルール境界・反則判定を網羅する特殊 SFEN 群（40 枚保存則を満たさない検証用局面も含む）
SPECIAL_SFENS: tuple[str, ...] = (
    # 平手初期局面
    STARTING_SFEN,
    # 本将棋最大合法手数局面 (593 手)
    "R8/2K1S1SSk/4B4/9/9/9/9/9/1L1L1L3 b RBGSNLP3g3n17p 1",
    # 二歩禁止（先手 7 筋に未成歩あり）
    "4k4/9/9/9/9/9/2P6/9/4K4 b P 1",
    # と金は二歩にならない（先手 7 筋にと金あり）
    "4k4/9/9/9/9/9/2+P6/9/4K4 b P 1",
    # 後手番の二歩禁止（3 筋に後手未成歩あり）
    "4k4/9/6p2/9/9/9/9/9/4K4 w p 2",
    # 打ち歩詰め禁止（先手 P*5b が詰み）
    "3rkr3/9/4G4/9/9/9/9/9/4K4 b P 1",
    # 打ち歩詰めではない（後手銀で 5b の歩を取れる）
    "3sks3/9/4G4/9/9/9/9/9/4K4 b P 1",
    # 打ち歩詰め禁止（唯一の捕獲駒である 6a 銀が 9a 飛車にピンされている）
    "R2skr3/9/4G4/9/9/9/9/9/4K4 b P 1",
    # 打ち歩詰めではない（P*5b が自軍 7d 角の利きを遮り 4a に逃げ道ができる）
    "3pk4/9/4G4/2B6/9/9/9/9/4K4 b P 1",
    # 後手番の打ち歩詰め禁止（P*5h が先手玉への詰み）
    "4k4/9/9/9/9/9/4g4/9/3RKR3 w p 2",
    # 後手番の打ち歩詰め回避（先手銀が 5h を取れる）
    "4k4/9/9/9/9/9/4g4/9/3SKS3 w p 2",
    # 強制成り（先手歩・香・桂）
    "8k/4P1L2/4N4/9/9/9/9/9/4K4 b PLN 1",
    # 強制成り（後手歩・香・桂）
    "4k4/9/9/9/9/9/4n4/4p1l2/8K w pln 2",
    # 両王手（玉移動のみ合法）
    "4r4/7b1/9/9/4K4/9/9/9/4k4 b GSNLP 1",
    # 単一王手（7c 角→5e 玉）＋合駒（6d）・王手駒捕獲（7h 飛→7c）・ピン（5a 飛→5c 銀→5e 玉）混在
    "4r4/9/2b1S4/9/4K4/9/9/2R6/4k4 b Gp 1",
    # 敵陣からの脱出成り・敵陣内成り分岐
    "4k4/2B3R2/3S1G3/9/9/9/3s1g3/2b3r2/4K4 b - 1",
    # 詰み局面（合法手 0）
    "4k4/4G4/4K4/9/9/9/9/9/9 w - 2",
    # 歩・香・桂の敵陣最奥への打ち禁止と中段打ち許可
    "4k4/9/9/9/9/9/9/9/4K4 b PLNSGBR 1",
    "4k4/9/9/9/9/9/9/9/4K4 w plnsgbr 2",
    # 飛車・角・香の貫通王手で玉が同じラインへ逃げられないケース
    "4k4/9/4l4/9/r3K3r/9/2b6/9/9 b - 1",
    # 成駒（と・杏・圭・全・馬・龍）が混在する中終盤局面
    "4k4/1+R5+B1/2+P+L+N+S3/9/9/9/3+s+n+l+p2/1+b5+r1/4K4 b PGS 25",
    "4k4/1+R5+B1/2+P+L+N+S3/9/9/9/3+s+n+l+p2/1+b5+r1/4K4 w pgs 26",
)


@pytest.fixture(scope="module")
def engine_binary() -> Path:
    """Rust エンジンバイナリをビルドしてパスを返す."""
    result = subprocess.run(
        ["cargo", "build", "--manifest-path", str(ENGINE_DIR / "Cargo.toml")],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(f"cargo build failed:\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}")

    exe_name = "shogi-mcp-engine.exe" if sys.platform == "win32" else "shogi-mcp-engine"
    bin_path = ENGINE_DIR / "target" / "debug" / exe_name
    assert bin_path.is_file(), f"engine binary not found at {bin_path}"
    return bin_path


def _query_rust_legal_moves(bin_path: Path, sfens: list[str]) -> list[list[str]]:
    """Rust エンジンの `--legal-moves` バッチモードで複数 SFEN の合法手を取得する."""
    payload = "\n".join(sfens) + "\n"
    proc = subprocess.run(
        [str(bin_path), "--legal-moves"],
        input=payload,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    lines = proc.stdout.splitlines()
    assert len(lines) == len(sfens), (
        f"Rust engine returned {len(lines)} lines for {len(sfens)} SFENs"
    )
    results: list[list[str]] = []
    for sfen, line in zip(sfens, lines, strict=True):
        assert not line.startswith("ERROR "), f"Rust failed to parse SFEN {sfen!r}: {line}"
        results.append(line.split() if line.strip() else [])
    return results


def _collect_random_game_sfens(seed: int, games: int, max_plies: int) -> list[str]:
    """Python ドメイン上でランダム対局を進め、多様な局面 SFEN を収集する."""
    rng = random.Random(seed)
    sfens: list[str] = []

    # 初期局面および持ち駒が発生しやすい中盤局面からもランダム進行する
    start_sfens = [
        STARTING_SFEN,
        "lnsgk2nl/1r4gs1/p1pppp1pp/1p4p2/7P1/2P6/PP1PPPP1P/1B5R1/LNSGKGSNL b P 10",
        "ln1gk2nl/1r1s2gs1/p2ppp1pp/1pp3p2/7P1/2P2P3/PP1PP1P1P/1B3S1R1/LNSGK1GNL w Bp 16",
    ]
    for game_idx in range(games):
        pos = sfen_to_position(
            start_sfens[game_idx % len(start_sfens)], validate_conservation=False
        )
        for _ in range(max_plies):
            sfens.append(position_to_sfen(pos))
            legal = generate_legal_moves(pos)
            if not legal:
                break
            # 駒取り・成り・打ち手が出やすいよう少し重み付けして多様な局面に到達させる
            tactical = [m for m in legal if m.is_drop or m.promote or pos.board.get(m.to_square)]
            chosen = rng.choice(tactical) if tactical and rng.random() < 0.65 else rng.choice(legal)
            pos = apply_move(pos, chosen)
    return sfens


def test_special_positions_legal_moves_match_100_percent(engine_binary: Path) -> None:
    """特殊局面（二歩・打ち歩詰め・両王手・ピン・強制成り・最大合法手 593 手等）の 100% 一致."""
    sfens = list(SPECIAL_SFENS)
    rust_results = _query_rust_legal_moves(engine_binary, sfens)

    for sfen, rust_moves in zip(sfens, rust_results, strict=True):
        pos = sfen_to_position(sfen, validate_conservation=False)
        py_moves = [m.to_usi() for m in generate_legal_moves(pos)]
        assert rust_moves == py_moves, (
            f"Legal move mismatch at SFEN: {sfen}\n"
            f"Only in Rust:   {sorted(set(rust_moves) - set(py_moves))}\n"
            f"Only in Python: {sorted(set(py_moves) - set(rust_moves))}"
        )


def test_random_playout_positions_legal_moves_match_100_percent(engine_binary: Path) -> None:
    """ランダム進行 180 局面以上で Rust エンジンと Python ドメインの合法手集合が 100% 一致."""
    sfens = _collect_random_game_sfens(seed=20260501, games=6, max_plies=35)
    assert len(sfens) >= 150

    rust_results = _query_rust_legal_moves(engine_binary, sfens)
    for idx, (sfen, rust_moves) in enumerate(zip(sfens, rust_results, strict=True)):
        pos = sfen_to_position(sfen, validate_conservation=False)
        py_moves = [m.to_usi() for m in generate_legal_moves(pos)]
        assert rust_moves == py_moves, (
            f"Legal move mismatch at random position #{idx}, SFEN: {sfen}\n"
            f"Only in Rust:   {sorted(set(rust_moves) - set(py_moves))}\n"
            f"Only in Python: {sorted(set(py_moves) - set(rust_moves))}"
        )
