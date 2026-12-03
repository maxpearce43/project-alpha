"""Computer move selection for each Connect 4 difficulty."""

from __future__ import annotations

import random
from typing import Optional

from main import Board, EMPTY

VALID_DIFFICULTIES = ("easy", "medium", "hard")


def choose_ai_move(
    board: Board,
    ai_piece: str = "O",
    human_piece: str = "X",
    difficulty: str = "medium",
    rng: Optional[random.Random] = None,
) -> Optional[int]:
    """Return a 0-based column, or None when the board is full.

    Easy takes an immediate win or chooses a random playable column. Medium
    checks for a win, then a block, then chooses the nearest column to center.
    Both use O(C * (R + C)) time in the worst case for R rows and C columns.
    Hard searches on a board copy with depth-4 alpha-beta minimax. At depth d,
    the search visits O(C**d) positions in the worst case, with up to O(R*C*N)
    work per leaf for a target of N pieces in a row.
    """
    if difficulty not in VALID_DIFFICULTIES:
        raise ValueError(f"Unknown difficulty: {difficulty!r}")

    playable = [col for col in range(board.cols) if board.grid[0][col] == EMPTY]
    if not playable:
        return None

    if difficulty == "easy":
        win = board.find_winning_move(ai_piece)
        return win if win is not None else (rng or random).choice(playable)

    if difficulty == "medium":
        return board.choose_computer_move(ai_piece, human_piece)

    from hint import suggest_best_move

    return suggest_best_move(board, ai_piece, human_piece, depth=4)[0]
