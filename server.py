"""Concurrent Connect 4 server: one worker thread per client, many games at once.

Run `python3 server.py --help` for options. Clients speak the NDJSON protocol in
protocol.py. Run `python3 client.py --help` for client options.

Lock order (never acquired in reverse, never nested beyond this order, so no deadlock):
  MatchManager.state_lock -> release -> GameRoom.lock -> release
  -> MatchManager.leaderboard_lock -> release -> ClientSession.send_lock (inside send)
Board work and network sends never happen while state_lock is held, and a slow hint
search runs on an unlocked snapshot, so one busy room never stalls another.
"""

from __future__ import annotations

import argparse
import collections
import socket
import threading
from typing import Dict, List, Optional, Tuple

from hint import suggest_best_move
from main import Board, Leaderboard
from protocol import (BOARD_UPDATE, CHAT, ERROR, GAME_OVER, HELLO, HINT, LEADERBOARD,
                      MATCH_START, MOVE, QUIT, UNDO, WAITING, WELCOME, error_message,
                      make_message, read_messages, send_json)

COMPUTER = "Computer"


class ClientSession:
    """One connected client: its socket plus which room/piece it is playing."""

    def __init__(self, client_id: int, sock: socket.socket, addr) -> None:
        self.client_id = client_id
        self.sock = sock
        self.addr = addr
        self.name = f"Player{client_id}"
        self.room_id: Optional[int] = None
        self.piece: Optional[str] = None
        self.send_lock = threading.Lock()  # one writer per socket at a time
        self.closed = threading.Event()

    def send(self, payload: dict) -> bool:
        return send_json(self.sock, payload, self.send_lock)

    def close(self) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # wakes a worker blocked in readline()
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class GameRoom:
    """One game: the board, whose turn it is, and a lock guarding both."""

    def __init__(self, room_id: int, rows: int, cols: int, connect_n: int, mode: str,
                 player_x: Optional[ClientSession],
                 player_o: Optional[ClientSession]) -> None:
        self.room_id = room_id
        self.board = Board(rows, cols, connect_n)
        self.mode = mode  # "pvp" or "ai"
        self.players: Dict[str, Optional[ClientSession]] = {"X": player_x, "O": player_o}
        self.turn_queue = collections.deque(["X", "O"])  # front = player to move
        self.finished = False
        self.lock = threading.Lock()

    def current_turn(self) -> str:
        return self.turn_queue[0]

    def advance_turn(self) -> None:
        self.turn_queue.rotate(-1)

    def rewind_turn(self) -> None:
        self.turn_queue.rotate(1)

    @staticmethod
    def opponent_of(piece: str) -> str:
        return "O" if piece == "X" else "X"

    def name_of(self, piece: Optional[str]) -> Optional[str]:
        if piece is None:
            return None
        session = self.players.get(piece)
        return session.name if session is not None else COMPUTER

    def sessions(self) -> List[ClientSession]:
        return [s for s in self.players.values() if s is not None]

    def state(self) -> dict:
        """Board fields shared by every update. Call with self.lock held."""
        return {
            "room_id": self.room_id,
            "turn": self.current_turn(),
            "board": str(self.board),
            "grid": [row[:] for row in self.board.grid],
        }


class MatchManager:
    """Shared server state: clients, rooms, the matchmaking queue and the leaderboard."""

    def __init__(self, rows: int = 6, cols: int = 7, connect_n: int = 4,
                 scores_file: str = "scores.json") -> None:
        self.rows, self.cols, self.connect_n = rows, cols, connect_n
        self.state_lock = threading.Lock()  # guards the four fields below
        self.clients: Dict[int, ClientSession] = {}
        self.rooms: Dict[int, GameRoom] = {}
        self.waiting_queue = collections.deque()  # FIFO of sessions waiting for PvP
        self._next_client_id = 1
        self._next_room_id = 1
        self.leaderboard_lock = threading.Lock()  # guards leaderboard and scores_file
        self.scores_file = scores_file
        self.leaderboard = Leaderboard.load(scores_file)

    # ---- registry (state_lock) -------------------------------------------------

    def register(self, sock: socket.socket, addr) -> ClientSession:
        with self.state_lock:
            session = ClientSession(self._next_client_id, sock, addr)
            self._next_client_id += 1
            self.clients[session.client_id] = session
        return session

    def all_sessions(self) -> List[ClientSession]:
        with self.state_lock:
            return list(self.clients.values())

    def _room_of(self, session: ClientSession) -> Tuple[Optional[GameRoom], Optional[str]]:
        with self.state_lock:
            return self.rooms.get(session.room_id), session.piece

    def _create_room_locked(self, mode: str, player_x: ClientSession,
                            player_o: Optional[ClientSession]) -> GameRoom:
        """Create and register a room. Caller holds state_lock."""
        room = GameRoom(self._next_room_id, self.rows, self.cols, self.connect_n,
                        mode, player_x, player_o)
        self._next_room_id += 1
        self.rooms[room.room_id] = room
        for piece, session in room.players.items():
            if session is not None:
                session.room_id, session.piece = room.room_id, piece
        return room

    def _close_room(self, room: GameRoom) -> None:
        with self.state_lock:
            self.rooms.pop(room.room_id, None)
            for session in room.sessions():
                if session.room_id == room.room_id:
                    session.room_id, session.piece = None, None

    def _pair_or_enqueue(self, session: ClientSession, enqueue: bool) -> Optional[GameRoom]:
        """Pair `session` with the oldest live waiter, or (if `enqueue`) join the queue."""
        with self.state_lock:
            while self.waiting_queue:
                opponent = self.waiting_queue.popleft()
                if not opponent.closed.is_set() and opponent is not session:
                    return self._create_room_locked("pvp", opponent, session)
            if enqueue:
                self.waiting_queue.append(session)
        return None

    # ---- command dispatch --------------------------------------------------------

    def handle(self, session: ClientSession, msg: dict) -> None:
        handlers = {
            HELLO: self._on_hello, MOVE: self._on_move, UNDO: self._on_undo,
            HINT: self._on_hint, CHAT: self._on_chat, LEADERBOARD: self._on_leaderboard,
        }
        handler = handlers.get(msg.get("type"))
        if handler is None:
            session.send(error_message(f"Unknown message type: {msg.get('type')!r}"))
        else:
            handler(session, msg)

    def _on_hello(self, session: ClientSession, msg: dict) -> None:
        mode = msg.get("mode", "pvp")
        if mode not in ("pvp", "ai"):
            session.send(error_message("mode must be 'pvp' or 'ai'."))
            return
        with self.state_lock:
            busy = session.room_id is not None or session in self.waiting_queue
            if not busy:
                name = str(msg.get("name") or "").strip()[:32]
                session.name = name or session.name
        if busy:
            session.send(error_message("You are already in a game or waiting for one."))
            return
        session.send(make_message(WELCOME, client_id=session.client_id, name=session.name))

        if mode == "ai":
            with self.state_lock:
                room = self._create_room_locked("ai", session, None)
        else:
            room = self._pair_or_enqueue(session, enqueue=False)
            if room is None:
                # announce before joining the queue so "waiting" can never arrive
                # after a "match_start" sent by the worker that pairs us
                session.send(make_message(WAITING, message="Waiting for an opponent..."))
                room = self._pair_or_enqueue(session, enqueue=True)
        if room is not None:
            self._send_match_start(room)

    def _send_match_start(self, room: GameRoom) -> None:
        with room.lock:
            state = room.state()
        for piece, session in room.players.items():
            if session is not None:
                session.send(make_message(
                    MATCH_START, mode=room.mode, piece=piece,
                    opponent=room.name_of(room.opponent_of(piece)),
                    rows=room.board.rows, cols=room.board.cols,
                    connect_n=room.board.connect_n, **state))

    def _play_locked(self, room: GameRoom, col: int, piece: str) -> Tuple[bool, Optional[str]]:
        """Drop a piece and update turn/finished. Caller holds room.lock.

        Returns (accepted, outcome) where outcome is None, "win" or "draw".
        """
        row = room.board.drop_piece(col, piece)
        if row is None:
            return False, None
        if room.board.check_winner(row, col):
            room.finished = True
            return True, "win"
        if room.board.is_full():
            room.finished = True
            return True, "draw"
        room.advance_turn()
        return True, None

    def _on_move(self, session: ClientSession, msg: dict) -> None:
        room, piece = self._room_of(session)
        if room is None:
            session.send(error_message("You are not in a game."))
            return
        col = msg.get("col")
        if not isinstance(col, int) or isinstance(col, bool):
            session.send(error_message("move needs an integer 'col'."))
            return

        error, outcome, winner, extra = None, None, None, {}
        with room.lock:
            if room.finished:
                error = "The game is over."
            elif room.current_turn() != piece:
                error = "Not your turn."
            else:
                accepted, outcome = self._play_locked(room, col, piece)
                if not accepted:
                    error = f"Column {col + 1} is full or does not exist."
                else:
                    winner = piece if outcome == "win" else None
                    extra = {"last_move": {"col": col, "piece": piece}}
                    if room.mode == "ai" and outcome is None:
                        # the computer replies on this client's worker thread, so other
                        # rooms keep running while it thinks
                        ai_col = room.board.choose_computer_move("O", "X")
                        if ai_col is not None:
                            _, outcome = self._play_locked(room, ai_col, "O")
                            winner = "O" if outcome == "win" else None
                            extra = {"last_move": {"col": ai_col, "piece": "O"},
                                     "ai_col": ai_col}
            state = room.state()
        if error is not None:
            session.send(error_message(error))
            return
        if outcome is None:
            self._broadcast(room, make_message(BOARD_UPDATE, **extra, **state))
        else:
            self._finish(room, outcome, winner, make_message(
                GAME_OVER, reason=outcome, winner=winner,
                winner_name=room.name_of(winner), **extra, **state))

    def _finish(self, room: GameRoom, outcome: str, winner: Optional[str],
                payload: dict) -> None:
        """Retire a finished room, record the result, then tell both players."""
        self._close_room(room)
        names = {piece: room.name_of(piece) for piece in ("X", "O")}
        with self.leaderboard_lock:
            if outcome == "win":
                self.leaderboard.record_result(names[winner], "win")
                self.leaderboard.record_result(names[room.opponent_of(winner)], "loss")
            else:
                self.leaderboard.record_result(names["X"], "draw")
                self.leaderboard.record_result(names["O"], "draw")
            try:
                self.leaderboard.save(self.scores_file)
            except OSError as exc:
                print(f"[server] could not save {self.scores_file}: {exc}")
        self._broadcast(room, payload)

    def _broadcast(self, room: GameRoom, payload: dict) -> None:
        for session in room.sessions():
            session.send(payload)

    def _on_undo(self, session: ClientSession, msg: dict) -> None:
        room, piece = self._room_of(session)
        if room is None:
            session.send(error_message("You are not in a game."))
            return
        error = None
        with room.lock:
            moves = room.board.history.moves
            undo_count = 2 if room.mode == "ai" else 1  # AI: take back its reply too
            if room.finished:
                error = "The game is over."
            elif len(moves) < undo_count:
                error = "No moves to undo."
            elif room.mode == "pvp" and moves[-1][2] != piece:
                error = "You can only undo your own last move."
            else:
                for _ in range(undo_count):
                    room.board.undo_move()  # pops the MoveHistory stack
                    room.rewind_turn()
            state = room.state()
        if error is not None:
            session.send(error_message(error))
        else:
            self._broadcast(room, make_message(BOARD_UPDATE, undo=True, **state))

    def _on_hint(self, session: ClientSession, msg: dict) -> None:
        room, piece = self._room_of(session)
        if room is None:
            session.send(error_message("You are not in a game."))
            return
        with room.lock:  # held only long enough to copy the board
            if room.finished or room.current_turn() != piece:
                snapshot = None
            else:
                snapshot = Board.from_dict(room.board.to_dict())
        if snapshot is None:
            session.send(error_message("Hints are only available on your turn."))
            return
        col, score, reason = suggest_best_move(snapshot, piece, room.opponent_of(piece))
        session.send(make_message(HINT, col=col,
                                  column_1based=None if col is None else col + 1,
                                  score=score, reason=reason))

    def _on_chat(self, session: ClientSession, msg: dict) -> None:
        text = str(msg.get("text", "")).strip()[:500]
        if not text:
            session.send(error_message("chat needs some 'text'."))
            return
        room, piece = self._room_of(session)
        if room is None:
            session.send(error_message("You are not in a game."))
            return
        opponent = room.players.get(room.opponent_of(piece))
        if opponent is not None:
            opponent.send(make_message(CHAT, sender=session.name, text=text))
        else:
            session.send(make_message(CHAT, sender=COMPUTER,
                                      text="Beep boop. I only speak Connect 4."))

    def _on_leaderboard(self, session: ClientSession, msg: dict) -> None:
        with self.leaderboard_lock:
            top = self.leaderboard.top(10)
            entries = [{"name": name, "wins": s["wins"], "losses": s["losses"],
                        "draws": s["draws"]} for name, s in top]
        session.send(make_message(LEADERBOARD, entries=entries))

    def handle_disconnect(self, session: ClientSession) -> None:
        """Forget a client; if it left mid-game, end the game and tell the opponent."""
        with self.state_lock:
            self.clients.pop(session.client_id, None)
            try:
                self.waiting_queue.remove(session)
            except ValueError:
                pass
            room, piece = self.rooms.get(session.room_id), session.piece
        if room is None:
            return
        with room.lock:
            was_active = not room.finished
            room.finished = True
            state = room.state()
        if not was_active:
            return
        self._close_room(room)
        opponent = room.players.get(room.opponent_of(piece))
        if opponent is not None:
            opponent.send(make_message(
                GAME_OVER, reason="disconnect", winner=room.opponent_of(piece),
                winner_name=opponent.name,
                message=f"{session.name} disconnected.", **state))


class Connect4Server:
    """TCP acceptor: hands each connection to its own daemon worker thread."""

    def __init__(self, host: str = "127.0.0.1", port: int = 5000, rows: int = 6,
                 cols: int = 7, connect_n: int = 4,
                 scores_file: str = "scores.json") -> None:
        self.host = host
        self.port = port
        self.manager = MatchManager(rows, cols, connect_n, scores_file)
        self.shutdown_event = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._acceptor: Optional[threading.Thread] = None
        self._workers: List[threading.Thread] = []

    def start(self, background: bool = False) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        self.port = sock.getsockname()[1]  # the real port when started with port=0
        sock.listen()
        sock.settimeout(1.0)  # so the accept loop notices shutdown_event
        self._sock = sock
        if background:
            self._acceptor = threading.Thread(target=self._accept_loop,
                                              name="Acceptor", daemon=True)
            self._acceptor.start()
        else:
            self._accept_loop()

    def serve_forever(self) -> None:
        self.start(background=False)

    def _accept_loop(self) -> None:
        while not self.shutdown_event.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break  # listening socket closed by stop()
            conn.setblocking(True)
            session = self.manager.register(conn, addr)
            worker = threading.Thread(target=self._client_worker, args=(session,),
                                      name=f"ClientWorker-{session.client_id}",
                                      daemon=True)
            self._workers = [t for t in self._workers if t.is_alive()] + [worker]
            worker.start()

    def _client_worker(self, session: ClientSession) -> None:
        try:
            for msg in read_messages(session.sock):
                if msg.get("type") == QUIT or self.shutdown_event.is_set():
                    break
                try:
                    self.manager.handle(session, msg)
                except Exception as exc:  # one bad message must not kill the connection
                    print(f"[server] error handling {msg!r}: {exc!r}")
                    session.send(error_message("Internal server error."))
        finally:
            self.manager.handle_disconnect(session)
            session.close()

    def stop(self) -> None:
        self.shutdown_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._acceptor is not None:
            self._acceptor.join(timeout=2)
        for session in self.manager.all_sessions():
            session.close()
        for worker in list(self._workers):
            worker.join(timeout=1)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Concurrent Connect 4 server.")
    parser.add_argument("--host", default="127.0.0.1", help="address to bind (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5000, help="TCP port (default 5000)")
    parser.add_argument("--rows", type=int, default=6, help="board rows (default 6)")
    parser.add_argument("--cols", type=int, default=7, help="board columns (default 7)")
    parser.add_argument("--connect", type=int, default=4,
                        help="pieces in a row needed to win (default 4)")
    parser.add_argument("--scores-file", default="scores.json",
                        help="leaderboard file (default scores.json)")
    args = parser.parse_args(argv)
    if args.rows < 2 or args.cols < 2:
        parser.error("--rows and --cols must be at least 2")
    if args.connect < 2 or args.connect > max(args.rows, args.cols):
        parser.error("--connect must be between 2 and max(rows, cols)")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    return args


def main(argv=None) -> None:
    args = parse_args(argv)
    server = Connect4Server(args.host, args.port, args.rows, args.cols, args.connect,
                            args.scores_file)
    print(f"Connect 4 server on {args.host}:{args.port} "
          f"({args.rows}x{args.cols}, connect {args.connect}). Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.stop()


if __name__ == "__main__":
    main()
