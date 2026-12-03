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

from ai_levels import VALID_DIFFICULTIES
from ansi_ui import badge, banner, render_board, supports_color
from protocol import (BOARD_UPDATE, CHAT, ERROR, GAME_OVER, HELLO, HINT, HISTORY,
                      LEADERBOARD, MATCH_START, MOVE, QUIT, REMATCH, REMATCH_OFFERED,
                      ROOMS, SPECTATE, SPECTATE_START, STATS, TIMER_WARNING, UNDO,
                      WAITING, WELCOME, make_message, read_messages, send_json)

HELP = ("Commands: 1-{cols} move, u undo, h hint, m history, l/lw leaderboard, "
        "c <msg> chat, r rooms, w <id> watch, n rematch, s stats, q quit")


class Connect4Client:
    def __init__(self, host: str, port: int, name: str, mode: str = "pvp",
                 difficulty: str = "medium", room_id: Optional[int] = None,
                 no_color: bool = False) -> None:
        self.host, self.port, self.name, self.mode = host, port, name, mode
        self.difficulty = difficulty
        self.room_id = room_id
        self.use_color = supports_color(no_color=no_color)
        self.spectating = mode == "spectate"
        self.sock: Optional[socket.socket] = None
        self.stop_event = threading.Event()
        self.send_lock = threading.Lock()
        self.print_lock = threading.Lock()
        self.piece: Optional[str] = None
        self.cols = 7

    def connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.settimeout(None)  # blocking reads from now on; the game may idle
        hello = make_message(HELLO, name=self.name, mode=self.mode, difficulty=self.difficulty)
        if self.room_id is not None:
            hello["room_id"] = self.room_id
        self.send(hello)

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
        turn = msg.get("turn")
        if self.spectating:
            return "Game over." if msg.get("finished") or turn is None else f"Current turn: {turn}"
        return "Your turn." if turn == self.piece else "Waiting for opponent..."

    def _board(self, msg: dict) -> str:
        if "grid" in msg:
            return render_board(msg["grid"], last_move=msg.get("last_move"),
                                use_color=self.use_color)
        return msg.get("board", "")

    def _chat_line(self, msg: dict) -> str:
        sender, text = msg.get("sender"), msg.get("text")
        if msg.get("spectator"):
            return f"{badge('Spectator', 'accent', self.use_color)} {sender}: {text}"
        return f"[{sender}] {text}"

    def _render(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == WELCOME:
            self._print(f"Connected as {msg.get('name')}.")
        elif kind == WAITING:
            label = badge("Waiting", use_color=self.use_color)
            self._print(f"{label} {msg.get('message', 'Waiting for an opponent...')}")
        elif kind == MATCH_START:
            self.spectating = False
            self.piece, self.cols = msg.get("piece"), msg.get("cols", self.cols)
            title = "Rematch started" if msg.get("rematch") else "Match started"
            subtitle = f"Against {msg.get('opponent')}. You are {self.piece}."
            self._print("", banner(title, subtitle, "success", self.use_color),
                        self._board(msg), self._turn_line(msg), HELP.format(cols=self.cols))
        elif kind == SPECTATE_START:
            self.spectating, self.piece = True, None
            grid = msg.get("grid")
            self.cols = msg.get("cols", len(grid[0]) if grid else self.cols)
            title = (f"Spectating Room #{msg.get('room_id')}: "
                     f"{msg.get('player_x')} vs {msg.get('player_o')}")
            subtitle = "Rematch started." if msg.get("rematch") else ""
            chat = [self._chat_line(entry) for entry in msg.get("chat_history", [])]
            self._print("", banner(title, subtitle, "accent", self.use_color),
                        *chat, self._board(msg), self._turn_line(msg), HELP.format(cols=self.cols))
        elif kind == BOARD_UPDATE:
            lines = [""]
            if msg.get("undo"):
                lines.append("A move was undone.")
            if msg.get("ai_col") is not None:
                lines.append(f"Computer played column {msg['ai_col'] + 1}.")
            self._print(*lines, self._board(msg), self._turn_line(msg))
        elif kind == GAME_OVER:
            reason = msg.get("reason")
            winner = msg.get("winner")
            won = not self.spectating and winner is not None and winner == self.piece
            if reason == "draw":
                result = "It's a draw."
            elif won:
                result = "You win!"
            else:
                winner_name = msg.get("winner_name") or winner
                result = f"{winner_name} wins." if winner_name else ""
            tone = "success" if won else "info"
            if reason == "disconnect":
                result = f"{msg.get('message', 'Opponent disconnected.')} {result}".strip()
                tone = "warning"
            elif reason == "timeout":
                result = f"{msg.get('message', 'Turn timed out.')} {result}".strip()
                tone = "warning"
            prompt = "Type 'r' for rooms or 'q' to quit."
            if not self.spectating and reason != "disconnect":
                prompt = "Type 'n' for rematch, 'r' to watch rooms, or 'q' to quit."
            self._print("", banner("Game over", result, tone, self.use_color),
                        self._board(msg), prompt)
        elif kind == REMATCH_OFFERED:
            self._print(f"{msg.get('from_name')} wants a rematch! Type 'n' to accept.")
        elif kind == REMATCH:
            if msg.get("status") == "pending":
                self._print("Rematch request sent — waiting for opponent...")
            elif msg.get("status") == "cancelled":
                label = badge("Rematch cancelled", "warning", self.use_color)
                self._print(f"{label} {msg.get('message') or 'The rematch is no longer available.'}")
        elif kind == HISTORY:
            moves = msg.get("moves", [])
            lines = [
                f"Move {number}: Player {move['piece']} -> "
                f"Row {move['row'] + 1}, Column {move['col'] + 1}"
                for number, move in enumerate(moves, start=1)
            ]
            self._print(*(lines or ["No moves played yet."]))
        elif kind == ROOMS:
            lines = []
            for room in msg.get("rooms", []):
                room_id = room["room_id"]
                mode = room["mode"]
                if mode == "ai" and room.get("difficulty"):
                    mode = f"{mode}/{room['difficulty']}"
                lines.append(
                    f"Room #{room_id} [{mode}]: {room['player_x']} vs {room['player_o']} | "
                    f"Turn {room['turn']} | {room['moves']} moves | "
                    f"{room['spectators']} watching — join with 'w {room_id}'"
                )
            self._print(*(lines or ["No live rooms. Type 'r' to refresh or 'q' to quit."]))
        elif kind == STATS:
            self._print(badge("Server stats", use_color=self.use_color),
                        f"Connected clients: {msg['connected_clients']} | "
                        f"Active rooms: {msg['active_rooms']} | Waiting queue: {msg['waiting_players']}",
                        f"Spectators: {msg['spectators']} | Active threads: {msg['active_threads']} | "
                        f"Games completed: {msg['games_completed']}")
        elif kind == TIMER_WARNING:
            self._print(badge(f"{msg['seconds_left']}s left for {msg['turn']}!",
                              "warning", self.use_color))
        elif kind == HINT:
            label = badge("Hint", "accent", self.use_color)
            if msg.get("col") is None:
                self._print(f"{label} No moves left.")
            else:
                self._print(f"{label} Column {msg['column_1based']} "
                            f"({msg.get('reason')}, score {msg.get('score')})")
        elif kind == CHAT:
            self._print(self._chat_line(msg))
        elif kind == LEADERBOARD:
            entries = msg.get("entries", [])
            label = f"Leaderboard by {msg.get('sort_by', 'wins')}"
            lines = [badge(label, use_color=self.use_color)]
            for entry in entries:
                record = f"{entry['wins']}W / {entry['losses']}L / {entry['draws']}D"
                if "win_rate" in entry:
                    record += f" | {entry['win_rate']:.1%} wins"
                lines.append(f"  {entry['name']}: {record}")
            if not entries:
                lines.append("Leaderboard is empty.")
            self._print(*lines)
        elif kind == ERROR:
            self._print(f"{badge('Error', 'error', self.use_color)} {msg.get('message')}")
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
            if command.isdecimal() and 1 <= int(command) <= self.cols:
                self.send(make_message(MOVE, col=int(command) - 1))
            elif command == "u":
                self.send(make_message(UNDO))
            elif command == "h":
                self.send(make_message(HINT))
            elif command == "m":
                self.send(make_message(HISTORY))
            elif command in ("l", "lw"):
                sort_by = "wins" if command == "l" else "winrate"
                self.send(make_message(LEADERBOARD, sort_by=sort_by))
            elif command.startswith("c ") and text[2:].strip():
                self.send(make_message(CHAT, text=text[2:].strip()))
            elif command == "r":
                self.send(make_message(ROOMS))
            elif command.startswith("w"):
                room = command[1:].strip()
                if room.isdecimal() and int(room) > 0:
                    self.send(make_message(SPECTATE, room_id=int(room)))
                else:
                    self._print("Use 'w <id>' with a positive room ID.")
            elif command == "n":
                self.send(make_message(REMATCH))
            elif command == "s":
                self.send(make_message(STATS))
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
               mode: str = "pvp", difficulty: str = "medium",
               room_id: Optional[int] = None, no_color: bool = False) -> None:
    """Connect and play until the user quits. Returns (never raises) on connection errors."""
    client = Connect4Client(host, port, name, mode, difficulty, room_id, no_color)
    try:
        client.run()
    except OSError as exc:
        print(f"Could not connect to {host}:{port} ({exc}).")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Connect 4 network client.")
    parser.add_argument("--host", default="127.0.0.1", help="server address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5000, help="server port (default 5000)")
    parser.add_argument("--name", default="Player", help="your player name")
    parser.add_argument("--mode", choices=("pvp", "ai", "spectate"), default="pvp",
                        help="play against another player or the computer, or watch a room")
    parser.add_argument("--difficulty", choices=VALID_DIFFICULTIES, default="medium",
                        help="computer difficulty (default medium)")
    parser.add_argument("--room", type=int, default=None, help="room ID to watch in spectate mode")
    parser.add_argument("--no-color", action="store_true", help="disable ANSI colors")
    return parser.parse_args(argv)


def main(argv=None) -> None:
    args = parse_args(argv)
    run_client(args.host, args.port, args.name, args.mode, args.difficulty, args.room, args.no_color)


if __name__ == "__main__":
    main()
