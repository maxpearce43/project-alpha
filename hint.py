"""Move hints: depth-limited minimax with alpha-beta pruning (a backtracking search).

Strategy: try a move, recurse to see how the opponent's best reply would go, then undo
the move (backtrack) and try the next one. The player we are advising maximises the
heuristic score from `score_board`; the opponent minimises it. Alpha-beta pruning skips
branches that cannot change the final choice, and trying centre columns first makes
those cut-offs happen early.

Big-O, with C columns, R rows and search depth d:
  time  O(C^d * R * C) worst case - C^d leaf positions, each scored by scanning every
        window of the board (O(R * C) windows of constant length connect_n).
        Alpha-beta with centre-first ordering cuts this to roughly O(C^(d/2) * R * C).
  space O(d) - the recursion stack; the board is mutated in place and undone.
On the standard 6x7 board at d=4 that is at most 7^4 = 2401 leaves, so a hint is instant.
"""

from __future__ import annotations

from typing import List, Optional, Tuple

from main import EMPTY, Board

WIN_SCORE = 1_000_000


def _ordered_columns(board: Board) -> List[int]:
    """Playable columns, centre first, so alpha-beta sees the strongest moves early."""
    center = board.cols // 2
    playable = [col for col in range(board.cols) if board.grid[0][col] == EMPTY]
    return sorted(playable, key=lambda col: abs(col - center))


def _score_window(window: List[str], piece: str, opponent: str, n: int) -> int:
    mine = window.count(piece)
    theirs = window.count(opponent)
    empty = window.count(EMPTY)
    if mine == n:
        return 1000
    if mine == n - 1 and empty == 1:
        return 5    # three-in-a-row with room to finish
    if mine == n - 2 and empty == 2:
        return 2    # two-in-a-row with room to grow
    if theirs == n - 1 and empty == 1:
        return -4   # opponent threat
    return 0


def score_board(board: Board, piece: str, opponent: str) -> int:
    """Heuristic value of `board` for `piece`: centre control plus every connect_n window."""
    n = board.connect_n
    center = board.cols // 2
    score = 3 * sum(1 for row in range(board.rows) if board.grid[row][center] == piece)

    # horizontal, vertical and both diagonals - the same DIRECTIONS main.py checks wins with
    for d_row, d_col in ((0, 1), (1, 0), (1, 1), (-1, 1)):
        for row in range(board.rows):
            for col in range(board.cols):
                end_row = row + d_row * (n - 1)
                end_col = col + d_col * (n - 1)
                if not (0 <= end_row < board.rows and 0 <= end_col < board.cols):
                    continue
                window = [board.grid[row + d_row * i][col + d_col * i] for i in range(n)]
                score += _score_window(window, piece, opponent, n)
    return score


def _minimax(board: Board, depth: int, alpha: float, beta: float, maximizing: bool,
             piece: str, opponent: str) -> float:
    columns = _ordered_columns(board)
    if depth == 0 or not columns:
        return score_board(board, piece, opponent)

    mover = piece if maximizing else opponent
    best = float("-inf") if maximizing else float("inf")
    for col in columns:
        row = board.drop_piece(col, mover)
        if board.check_winner(row, col):
            # + depth prefers faster wins; - depth prefers slower losses
            value = (WIN_SCORE + depth) if maximizing else -(WIN_SCORE + depth)
        else:
            value = _minimax(board, depth - 1, alpha, beta, not maximizing, piece, opponent)
        board.undo_move()  # backtrack
        if maximizing:
            best = max(best, value)
            alpha = max(alpha, best)
        else:
            best = min(best, value)
            beta = min(beta, best)
        if alpha >= beta:
            break  # prune: the other player would never allow this line
    return best


def suggest_best_move(board: Board, piece: str, opponent: str,
                      depth: int = 4) -> Tuple[Optional[int], int, str]:
    """Return (best_col, score, reason) for `piece`; best_col is 0-based, None if full.

    Works on a copy, so the caller's live board is never changed. Immediate wins and
    blocks are returned straight away; otherwise a depth-limited minimax with alpha-beta
    pruning picks the move. See the module docstring for the Big-O analysis.
    """
    snapshot = Board.from_dict(board.to_dict())
    columns = _ordered_columns(snapshot)
    if not columns:
        return None, 0, "board is full"

    win = snapshot.find_winning_move(piece)
    if win is not None:
        return win, WIN_SCORE, "winning move"
    block = snapshot.find_winning_move(opponent)
    if block is not None:
        return block, WIN_SCORE // 2, "blocks opponent win"

    depth = max(1, depth)
    best_col, best_score = columns[0], float("-inf")
    alpha, beta = float("-inf"), float("inf")
    for col in columns:
        snapshot.drop_piece(col, piece)
        value = _minimax(snapshot, depth - 1, alpha, beta, False, piece, opponent)
        snapshot.undo_move()
        if value > best_score:
            best_col, best_score = col, value
        alpha = max(alpha, best_score)
    return best_col, int(best_score), f"minimax search, depth {depth} (alpha-beta)"
