"""Connect 4 network protocol: newline-delimited JSON (NDJSON) over TCP.

Every message is one JSON object encoded as UTF-8 and terminated by "\n", so a reader
can split the byte stream back into messages with a plain `readline()`. Every message
has a "type" field; the rest of the fields depend on the type (see the constants below).
"""

from __future__ import annotations

import json
import socket
import threading
from typing import Iterator, Optional

# Client -> Server message types
HELLO = "hello"              # {"name": str, "mode": "pvp" | "ai"}
MOVE = "move"                # {"col": int}  (0-based)
UNDO = "undo"                # {}
HINT = "hint"                # {}  (server replies with HINT too)
LEADERBOARD = "leaderboard"  # {}  (server replies with LEADERBOARD too)
CHAT = "chat"                # {"text": str}  (server forwards CHAT too)
HISTORY = "history"          # {}  (server replies with HISTORY too)
ROOMS = "rooms"              # {}  (server replies with ROOMS too)
SPECTATE = "spectate"        # {"room_id": int}
REMATCH = "rematch"          # {}  (server replies with REMATCH too)
STATS = "stats"              # {}  (server replies with STATS too)
QUIT = "quit"                # {}

# Server -> Client message types
WELCOME = "welcome"          # {"client_id": int, "name": str}
WAITING = "waiting"          # {"message": str}
MATCH_START = "match_start"  # {"room_id", "mode", "piece", "opponent", "turn", "board", "grid"}
BOARD_UPDATE = "board_update"  # {"turn", "board", "grid", ...}
GAME_OVER = "game_over"      # {"reason": "win" | "draw" | "disconnect", "winner", ...}
SPECTATE_START = "spectate_start"
REMATCH_OFFERED = "rematch_offered"
TIMER_WARNING = "timer_warning"
ERROR = "error"              # {"message": str}


def make_message(msg_type: str, **fields) -> dict:
    """Build a protocol message, e.g. make_message(MOVE, col=3)."""
    message = {"type": msg_type}
    message.update(fields)
    return message


def error_message(text: str) -> dict:
    return make_message(ERROR, message=text)


def send_json(sock: socket.socket, message: dict,
              lock: Optional[threading.Lock] = None) -> bool:
    """Send one NDJSON message. Returns False instead of raising if the socket is dead.

    `lock` serializes writers that share one socket, so two threads can never interleave
    the bytes of two different messages.
    """
    try:
        data = (json.dumps(message) + "\n").encode("utf-8")
        if lock is None:
            sock.sendall(data)
        else:
            with lock:
                sock.sendall(data)
        return True
    except (OSError, ValueError, TypeError):  # BrokenPipeError is an OSError
        return False


def read_messages(sock: socket.socket) -> Iterator[dict]:
    """Yield each JSON object received on `sock` until EOF or a socket error.

    Blank lines are skipped. A line that is not a JSON object is yielded as
    {"type": "_invalid", "raw": line} so the caller can report it without crashing.
    """
    stream = sock.makefile("r", encoding="utf-8")
    try:
        while True:
            try:
                line = stream.readline()
            except (OSError, ValueError):  # ValueError: socket closed under us / bad UTF-8
                return
            if line == "":
                return  # EOF: peer closed the connection
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                message = None
            if isinstance(message, dict):
                yield message
            else:
                yield {"type": "_invalid", "raw": line}
    finally:
        try:
            stream.close()
        except OSError:
            pass
