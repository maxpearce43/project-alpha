"""Terminal client for the Connect 4 server.

Two threads: the main thread reads your commands, and a daemon receiver thread prints
server messages (moves, chat, game over) the moment they arrive, even mid-typing.
Run `python3 client.py --help` for options.
"""

from __future__ import annotations

import argparse
import socket
import threading
from typing import Optional

from protocol import (CHAT, HELLO, HINT, LEADERBOARD, MOVE, QUIT, UNDO, make_message,
                      read_messages, send_json)

HELP = "Commands: 1-{cols} move, u undo, h hint, l leaderboard, c <msg> chat, q quit"


class Connect4Client:
    def __init__(self, host: str, port: int, name: str, mode: str = "pvp") -> None:
        self.host, self.port, self.name, self.mode = host, port, name, mode
        self.sock: Optional[socket.socket] = None
        self.stop_event = threading.Event()
        self.send_lock = threading.Lock()
        self.print_lock = threading.Lock()
        self.piece: Optional[str] = None
        self.cols = 7

    def connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.settimeout(None)  # blocking reads from now on; the game may idle
        self.send(make_message(HELLO, name=self.name, mode=self.mode))

    def send(self, payload: dict) -> bool:
        return send_json(self.sock, payload, self.send_lock)

    def _print(self, *lines: str) -> None:
        with self.print_lock:
            for line in lines:
                print(line)

    # ---- receiver thread -----------------------------------------------------------

    def _listen_loop(self) -> None:
        for msg in read_messages(self.sock):
            self._render(msg)
        if not self.stop_event.is_set():
            self._print("Disconnected from server. Press Enter to exit.")
        self.stop_event.set()

    def _turn_line(self, msg: dict) -> str:
        return "Your turn." if msg.get("turn") == self.piece else "Waiting for opponent..."

    def _render(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "welcome":
            self._print(f"Connected as {msg.get('name')}.")
        elif kind == "waiting":
            self._print(msg.get("message", "Waiting for an opponent..."))
        elif kind == "match_start":
            self.piece, self.cols = msg.get("piece"), msg.get("cols", self.cols)
            self._print("", f"Match started vs {msg.get('opponent')}. You are {self.piece}.",
                        msg.get("board", ""), self._turn_line(msg), HELP.format(cols=self.cols))
        elif kind == "board_update":
            lines = [""]
            if msg.get("undo"):
                lines.append("A move was undone.")
            if msg.get("ai_col") is not None:
                lines.append(f"Computer played column {msg['ai_col'] + 1}.")
            self._print(*lines, msg.get("board", ""), self._turn_line(msg))
        elif kind == "game_over":
            reason = msg.get("reason")
            if reason == "draw":
                result = "It's a draw."
            elif msg.get("winner") == self.piece:
                result = "You win!"
            else:
                result = f"{msg.get('winner_name')} wins."
            if reason == "disconnect":
                result = f"{msg.get('message', 'Opponent disconnected.')} {result}"
            self._print("", msg.get("board", ""), f"Game over: {result}",
                        "Type q to quit.")
        elif kind == "hint":
            if msg.get("col") is None:
                self._print("Hint: no moves left.")
            else:
                self._print(f"Hint: column {msg['column_1based']} "
                            f"({msg.get('reason')}, score {msg.get('score')})")
        elif kind == "chat":
            self._print(f"[{msg.get('sender')}] {msg.get('text')}")
        elif kind == "leaderboard":
            entries = msg.get("entries", [])
            lines = (["Leaderboard:"] + [
                f"  {e['name']}: {e['wins']} wins, {e['losses']} losses, {e['draws']} draws"
                for e in entries]) if entries else ["Leaderboard is empty."]
            self._print(*lines)
        elif kind == "error":
            self._print(f"Error: {msg.get('message')}")
        else:
            self._print(f"(unknown message: {msg})")

    # ---- input loop (main thread) --------------------------------------------------

    def _input_loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                text = input().strip()
            except (EOFError, KeyboardInterrupt):
                break
            if self.stop_event.is_set():
                break
            command = text.lower()
            if command == "q":
                break
            if command.isdigit() and int(command) >= 1:
                self.send(make_message(MOVE, col=int(command) - 1))
            elif command == "u":
                self.send(make_message(UNDO))
            elif command == "h":
                self.send(make_message(HINT))
            elif command == "l":
                self.send(make_message(LEADERBOARD))
            elif command.startswith("c ") and text[2:].strip():
                self.send(make_message(CHAT, text=text[2:].strip()))
            elif command:
                self._print(HELP.format(cols=self.cols))

    def run(self) -> None:
        self.connect()
        listener = threading.Thread(target=self._listen_loop, name="Receiver", daemon=True)
        listener.start()
        try:
            self._input_loop()
        finally:
            self.close()
            listener.join(timeout=1)

    def close(self) -> None:
        self.stop_event.set()
        sock, self.sock = self.sock, None
        if sock is None:
            return
        send_json(sock, make_message(QUIT), self.send_lock)
        try:
            sock.shutdown(socket.SHUT_RDWR)  # unblocks the receiver thread
        except OSError:
            pass
        sock.close()


def run_client(host: str = "127.0.0.1", port: int = 5000, name: str = "Player",
               mode: str = "pvp") -> None:
    """Connect and play until the user quits. Returns (never raises) on connection errors."""
    client = Connect4Client(host, port, name, mode)
    try:
        client.run()
    except OSError as exc:
        print(f"Could not connect to {host}:{port} ({exc}).")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Connect 4 network client.")
    parser.add_argument("--host", default="127.0.0.1", help="server address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5000, help="server port (default 5000)")
    parser.add_argument("--name", default="Player", help="your player name")
    parser.add_argument("--mode", choices=["pvp", "ai"], default="pvp",
                        help="pvp: matched with another player; ai: play the computer")
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    run_client(args.host, args.port, args.name, args.mode)


if __name__ == "__main__":
    main()
