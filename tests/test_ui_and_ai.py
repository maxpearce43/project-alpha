"""Tests for the terminal UI helpers and computer difficulty levels."""

from __future__ import annotations

import io
import os
import random
import re
import unittest
from unittest.mock import patch

from ai_levels import choose_ai_move
from ansi_ui import badge, banner, render_board, supports_color
from main import Board


class AiDifficultyTests(unittest.TestCase):
    def test_easy_takes_immediate_win_at_column_zero(self):
        board = Board()
        for col in (1, 2, 3):
            board.drop_piece(col, "O")
        before_grid = [row[:] for row in board.grid]
        before_history = board.history.moves[:]

        self.assertEqual(choose_ai_move(board, difficulty="easy"), 0)
        self.assertEqual(board.grid, before_grid)
        self.assertEqual(board.history.moves, before_history)

    def test_easy_uses_seeded_choice_among_playable_columns(self):
        board = Board()
        for piece in "XOXOXO":
            board.drop_piece(3, piece)
        before_grid = [row[:] for row in board.grid]
        before_history = board.history.moves[:]

        self.assertEqual(choose_ai_move(board, difficulty="easy", rng=random.Random(9)), 4)
        self.assertEqual(board.grid, before_grid)
        self.assertEqual(board.history.moves, before_history)

    def test_full_board_returns_none_for_every_level(self):
        board = Board(2, 2, 2)
        board.grid = [["X", "O"], ["O", "X"]]
        for difficulty in ("easy", "medium", "hard"):
            with self.subTest(difficulty=difficulty):
                self.assertIsNone(choose_ai_move(board, difficulty=difficulty))

    def test_medium_blocks_opponent_using_the_requested_pieces(self):
        board = Board()
        for _ in range(3):
            board.drop_piece(0, "O")
        self.assertEqual(choose_ai_move(board, ai_piece="X", human_piece="O"), 0)

    def test_hard_takes_immediate_win(self):
        board = Board()
        for _ in range(3):
            board.drop_piece(5, "O")
        self.assertEqual(choose_ai_move(board, difficulty="hard"), 5)

    def test_hard_blocks_immediate_win(self):
        board = Board()
        for _ in range(3):
            board.drop_piece(6, "X")
        self.assertEqual(choose_ai_move(board, difficulty="hard"), 6)

    def test_hard_finds_a_fork_and_preserves_the_board_and_history(self):
        board = Board()
        for turn, col in enumerate((5, 3, 4, 1, 0, 3, 2, 2, 0)):
            board.drop_piece(col, "XO"[turn % 2])
        before_grid = [row[:] for row in board.grid]
        before_history = board.history.moves[:]

        # Dropping O in column 4 makes two winning threats, in columns 1 and 5.
        self.assertEqual(choose_ai_move(board, difficulty="hard"), 4)
        self.assertEqual(board.grid, before_grid)
        self.assertEqual(board.history.moves, before_history)

    def test_invalid_difficulty_raises_value_error(self):
        with self.assertRaises(ValueError):
            choose_ai_move(Board(), difficulty="expert")


class ColorSupportTests(unittest.TestCase):
    class TtyStream(io.StringIO):
        def isatty(self):
            return True

    def test_explicit_no_color_disables_color_for_a_tty(self):
        with patch.dict(os.environ, clear=True):
            self.assertFalse(supports_color(no_color=True, stream=self.TtyStream()))

    def test_no_color_environment_disables_color_for_a_tty(self):
        with patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertFalse(supports_color(stream=self.TtyStream()))

    def test_non_tty_streams_disable_color(self):
        with patch.dict(os.environ, clear=True):
            self.assertFalse(supports_color(stream=io.StringIO()))
            self.assertFalse(supports_color(stream=object()))

    def test_tty_enables_color_without_a_no_color_setting(self):
        with patch.dict(os.environ, clear=True):
            self.assertTrue(supports_color(stream=self.TtyStream()))
            os.environ["NO_COLOR"] = ""
            self.assertTrue(supports_color(stream=self.TtyStream()))


class TerminalUiTests(unittest.TestCase):
    def test_empty_grid_renders_as_empty_string(self):
        self.assertEqual(render_board([]), "")
        self.assertEqual(render_board([[]]), "")

    def test_board_dimensions_and_headers(self):
        for rows, cols in ((6, 7), (4, 5), (2, 12)):
            with self.subTest(rows=rows, cols=cols):
                header, *box = render_board(Board(rows, cols).grid, use_color=False).splitlines()
                self.assertEqual(header.split(), [str(col + 1) for col in range(cols)])
                self.assertEqual(len(box), rows * 2 + 1)
                self.assertTrue(box[0].startswith("┌") and box[-1].endswith("┘"))
                self.assertTrue(all(len(line) == len(box[0]) for line in box))
                for row in box[1::2]:
                    self.assertEqual(row.count("│"), cols + 1)
                    self.assertEqual(row.count("."), cols)

    def test_plain_board_marks_the_last_move_without_ansi(self):
        board = Board()
        row = board.drop_piece(3, "X")
        board.drop_piece(4, "O")
        rendered = render_board(board.grid, {"row": row, "col": 3, "piece": "X"}, False)
        pointer, header, *box = rendered.splitlines()

        self.assertNotIn("\x1b", rendered)
        self.assertEqual(pointer.index("▼"), header.index("4"))
        self.assertEqual(box[-2].split("│")[4:6], ["[X]", " O "])
        self.assertEqual(len(box[-2]), len(box[0]))

    def test_colored_board_marks_the_last_move_and_keeps_cells_aligned(self):
        board = Board()
        board.drop_piece(2, "X")
        board.drop_piece(4, "O")
        row = board.drop_piece(3, "X")
        rendered = render_board(board.grid, {"row": row, "col": 3, "piece": "X"})
        pointer, header, *box = rendered.splitlines()

        self.assertEqual(pointer.index("▼"), header.index("4"))
        self.assertIn("\x1b[1;31m●\x1b[0m", rendered)
        self.assertIn("\x1b[1;33m●\x1b[0m", rendered)
        self.assertIn("\x1b[2m·\x1b[0m", rendered)
        visible_row = re.sub(r"\x1b\[[0-9;]+m", "", box[-2])
        self.assertEqual(visible_row.split("│")[4], " ◉ ")
        self.assertEqual(len(visible_row), len(box[0]))

    def test_pointer_accepts_a_column_without_a_row_and_ignores_invalid_columns(self):
        board = Board()
        self.assertIn("▼", render_board(board.grid, {"col": 0}, False))
        for col in (-1, board.cols, "3", 3.0, True):
            with self.subTest(col=col):
                self.assertNotIn("▼", render_board(board.grid, {"col": col}, False))

    def test_badge_tones_and_plain_output(self):
        self.assertEqual(badge("Ready", use_color=False), "[Ready]")
        tones = ("info", "success", "warning", "error", "accent", "muted")
        colored_badges = {badge("Ready", tone) for tone in tones}
        self.assertEqual(len(colored_badges), len(tones))
        for colored_badge in colored_badges:
            self.assertIn("\x1b", colored_badge)
            self.assertIn("[Ready]", colored_badge)
        self.assertEqual(badge("Ready", "unknown"), badge("Ready"))

    def test_plain_badge_and_banner_remove_ansi_from_input_text(self):
        title = "\x1b[32mReady\x1b[0m"
        self.assertEqual(badge(title, use_color=False), "[Ready]")
        self.assertEqual(banner(title, use_color=False), banner("Ready", use_color=False))

    def test_banner_is_boxed_with_optional_color_and_subtitle(self):
        plain = banner("Game over", "Rematch?", use_color=False)
        lines = plain.splitlines()
        self.assertNotIn("\x1b", plain)
        self.assertEqual(len(lines), 4)
        self.assertEqual(len({len(line) for line in lines}), 1)
        self.assertTrue(lines[0].startswith("┌") and lines[-1].endswith("┘"))
        self.assertIn("Game over", lines[1])
        self.assertIn("Rematch?", lines[2])
        self.assertEqual(len(banner("Game over", use_color=False).splitlines()), 3)

        colored = banner("Game over", "Rematch?", tone="warning")
        self.assertIn("\x1b", colored)
        self.assertEqual(re.sub(r"\x1b\[[0-9;]+m", "", colored), plain)


if __name__ == "__main__":
    unittest.main()
