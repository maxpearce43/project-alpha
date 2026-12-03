"""Box-drawn Connect 4 boards and terminal status formatting."""

from __future__ import annotations

import os
import re
import sys
from typing import List, Optional


_PIECE_COLORS = {"X": "1;31", "O": "1;33"}
_TONES = {
    "info": "36",
    "success": "32",
    "warning": "33",
    "error": "31",
    "accent": "35",
    "muted": "2",
}
_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~])?")


def supports_color(no_color: bool = False, stream=None) -> bool:
    """Check whether the output stream is a TTY and color is enabled."""
    if no_color or os.environ.get("NO_COLOR"):
        return False
    out = stream if stream is not None else sys.stdout
    return bool(getattr(out, "isatty", lambda: False)())


def _styled(text: str, code: str) -> str:
    return f"\x1b[{code}m{text}\x1b[0m"


def render_board(
    grid: List[List[str]], last_move: Optional[dict] = None, use_color: bool = True
) -> str:
    """Render a rectangular grid with numbered columns and an optional last move."""
    if not grid or not grid[0]:
        return ""

    cols = len(grid[0])
    cell_width = max(3, len(str(cols)))
    left_pad = " " * ((cell_width - 1) // 2)
    right_pad = " " * (cell_width // 2)
    horizontal = ["─" * cell_width] * cols
    move = last_move or {}
    last_col = move.get("col")
    last_row = move.get("row")

    lines = []
    if type(last_col) is int and 0 <= last_col < cols:
        lines.append(" " * (1 + last_col * (cell_width + 1)) + left_pad + "▼")
    else:
        last_col = None
    labels = (str(col + 1).center(cell_width) for col in range(cols))
    lines.append((" " + " ".join(labels)).rstrip())
    lines.append("┌" + "┬".join(horizontal) + "┐")

    divider = "├" + "┼".join(horizontal) + "┤"
    for row_index, row in enumerate(grid):
        if row_index:
            lines.append(divider)
        is_last_row = type(last_row) is int and row_index == last_row
        cells = []
        for col, piece in enumerate(row):
            highlight = is_last_row and col == last_col
            if use_color:
                if piece in _PIECE_COLORS:
                    token = _styled("◉" if highlight else "●", _PIECE_COLORS[piece])
                else:
                    token = _styled("·", "2;4" if highlight else "2")
                cells.append(left_pad + token + right_pad)
            else:
                token = piece if piece in _PIECE_COLORS else "."
                if highlight:
                    token = f"[{token}]"
                cells.append(token.center(cell_width))
        lines.append("│" + "│".join(cells) + "│")

    lines.append("└" + "┴".join(horizontal) + "┘")
    return "\n".join(lines)


def badge(label: str, tone: str = "info", use_color: bool = True) -> str:
    """Return a bracketed label in the requested tone."""
    text = "[" + _ANSI_ESCAPE.sub("", label) + "]"
    return _styled(text, _TONES.get(tone, _TONES["info"])) if use_color else text


def banner(
    title: str, subtitle: str = "", tone: str = "info", use_color: bool = True
) -> str:
    """Return a boxed title with an optional subtitle."""
    content = _ANSI_ESCAPE.sub("", title).splitlines() or [""]
    content.extend(_ANSI_ESCAPE.sub("", subtitle).splitlines())
    width = max(map(len, content))
    border = "─" * (width + 2)
    lines = ["┌" + border + "┐"]
    lines.extend(f"│ {line.ljust(width)} │" for line in content)
    lines.append("└" + border + "┘")
    text = "\n".join(lines)
    return _styled(text, _TONES.get(tone, _TONES["info"])) if use_color else text
