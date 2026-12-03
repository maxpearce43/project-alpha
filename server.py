"""Concurrent Connect 4 server: one worker thread per client, many games at once.

Run `python3 server.py --help` for options. Clients speak the NDJSON protocol in
protocol.py. Run `python3 client.py --help` for client options.

State, board, and leaderboard locks are acquired separately and released before
network writes. The rematch lock serializes game-over and rematch notifications.
Spectator setup takes the viewer's send lock before attaching so live updates
follow the snapshot. Slow hint and hard AI searches use unlocked board copies.
"""

from __future__ import annotations

import argparse
import collections
import socket
import threading
import time
from typing import Dict, List, Optional, Set, Tuple

from ai_levels import VALID_DIFFICULTIES, choose_ai_move
from hint import suggest_best_move
from main import Board, Leaderboard
from protocol import (BOARD_UPDATE, CHAT, GAME_OVER, HELLO, HINT, HISTORY, LEADERBOARD,
                      MATCH_START, MOVE, QUIT, REMATCH, REMATCH_OFFERED, ROOMS, SPECTATE,
                      SPECTATE_START, STATS, TIMER_WARNING, UNDO, WAITING, WELCOME,
                      error_message, make_message, read_messages, send_json)
from rankings import LeaderboardBST, merge_sort_standings, win_rate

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
        self.last_room_id: Optional[int] = None
        self.spectating_room_id: Optional[int] = None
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
                 player_o: Optional[ClientSession], difficulty: str = "medium") -> None:
        self.room_id = room_id
        self.board = Board(rows, cols, connect_n)
        self.mode = mode  # "pvp" or "ai"
        self.difficulty = difficulty
        self.players: Dict[str, Optional[ClientSession]] = {"X": player_x, "O": player_o}
        self.spectators: List[ClientSession] = []
        self.chat_history = collections.deque(maxlen=20)
        self.rematch_votes: Set[str] = set()
        # A departing player can cancel a finished room before registry cleanup.
        self.rematch_cancelled = False
        self.turn_queue = collections.deque(["X", "O"])  # front = player to move
        self.finished = False
        self.turn_started_at: float = time.monotonic()
        self.warned_turn: bool = False
        self.last_move_pos: Optional[dict] = None
        self.lock = threading.Lock()
        self.rematch_lock = threading.Lock()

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

    def all_recipients(self) -> List[ClientSession]:
        return self.sessions() + list(self.spectators)

    def reset_for_rematch(self, swap_players: bool = False) -> None:
        if swap_players:
            self.players["X"], self.players["O"] = self.players["O"], self.players["X"]
        self.board = Board(self.board.rows, self.board.cols, self.board.connect_n)
        self.turn_queue = collections.deque(["X", "O"])
        self.finished = False
        self.rematch_votes.clear()
        self.rematch_cancelled = False
        self.turn_started_at = time.monotonic()
        self.warned_turn = False
        self.last_move_pos = None

    def state(self) -> dict:
        """Board fields shared by every update. Call with self.lock held."""
        return {
            "room_id": self.room_id,
            "turn": self.current_turn(),
            "board": str(self.board),
            "grid": [row[:] for row in self.board.grid],
        }

    def spectate_start(self, **fields) -> dict:
        """Capture the full spectator view with self.lock held."""
        return make_message(
            SPECTATE_START, mode=self.mode, difficulty=self.difficulty,
            player_x=self.name_of("X"), player_o=self.name_of("O"),
            rows=self.board.rows, cols=self.board.cols, connect_n=self.board.connect_n,
            finished=self.finished, chat_history=list(self.chat_history),
            last_move=self.last_move_pos, moves=len(self.board.history.moves),
            **fields, **self.state())


class MatchManager:
    """Shared server state: clients, rooms, the matchmaking queue and the leaderboard."""

    def __init__(self, rows: int = 6, cols: int = 7, connect_n: int = 4,
                 scores_file: str = "scores.json", turn_timeout: float = 0.0) -> None:
        self.rows, self.cols, self.connect_n = rows, cols, connect_n
        self.state_lock = threading.Lock()  # guards matchmaking and session membership
        self.clients: Dict[int, ClientSession] = {}
        self.rooms: Dict[int, GameRoom] = {}
        self.finished_rooms: Dict[int, GameRoom] = {}
        self.games_completed: int = 0
        self.turn_timeout: float = float(turn_timeout)
        self.waiting_queue = collections.deque()  # FIFO of sessions waiting for PvP
        self._next_client_id = 1
        self._next_room_id = 1
        self.leaderboard_lock = threading.Lock()  # guards leaderboard and scores_file
        self.scores_file = scores_file
        self.leaderboard = Leaderboard.load(scores_file)
        self.leaderboard_bst = LeaderboardBST.from_players(self.leaderboard.players)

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
        """Resolve a player authorized to act in an active game."""
        with self.state_lock:
            return self.rooms.get(session.room_id), session.piece

    def _target_room_for_viewer(self, session: ClientSession) -> Optional[GameRoom]:
        with self.state_lock:
            return (self.rooms.get(session.room_id)
                    or self.rooms.get(session.spectating_room_id)
                    or self.finished_rooms.get(session.spectating_room_id)
                    or self.finished_rooms.get(session.last_room_id))

    def _create_room_locked(self, mode: str, player_x: ClientSession,
                            player_o: Optional[ClientSession],
                            difficulty: str = "medium") -> GameRoom:
        """Create and register a room. Caller holds state_lock."""
        room = GameRoom(self._next_room_id, self.rows, self.cols, self.connect_n,
                        mode, player_x, player_o, difficulty)
        self._next_room_id += 1
        self.rooms[room.room_id] = room
        for piece, session in room.players.items():
            if session is not None:
                session.room_id, session.piece = room.room_id, piece
        return room

    def _forget_finished_room_locked(self, room_id: int, players: List[ClientSession]) -> None:
        """Clear the registry and session references. Caller holds state_lock."""
        self.finished_rooms.pop(room_id, None)
        for player in players:
            if player.last_room_id == room_id:
                player.last_room_id = None
                if player.room_id is None:
                    player.piece = None
        for spectator in self.clients.values():
            if spectator.spectating_room_id == room_id:
                spectator.spectating_room_id = None

    def _close_room(self, room: GameRoom, allow_rematch: bool = False) -> None:
        with room.lock:
            players = room.sessions()
        with self.state_lock:
            self.rooms.pop(room.room_id, None)
            for session in players:
                if session.room_id == room.room_id:
                    session.room_id, session.piece = None, None
            if allow_rematch and all(s.client_id in self.clients and not s.closed.is_set()
                                     for s in players):
                self.finished_rooms[room.room_id] = room
                for session in players:
                    session.last_room_id = room.room_id
            else:
                self._forget_finished_room_locked(room.room_id, players)
                allow_rematch = False
        if not allow_rematch:
            with room.lock:
                room.rematch_cancelled = True
                room.spectators.clear()

    def _leave_finished_room(self, session: ClientSession) -> None:
        with self.state_lock:
            room = self.finished_rooms.get(session.last_room_id)
        if room is None:
            return
        with room.rematch_lock:
            with self.state_lock:
                if self.finished_rooms.get(room.room_id) is not room:
                    return
                still_watching = session.spectating_room_id == room.room_id
            with room.lock:
                players = room.sessions()
                notify = [player for player in players if player is not session and room.rematch_votes]
                room.rematch_cancelled = True
                room.rematch_votes.clear()
            if not still_watching:
                with self.state_lock:
                    self._forget_finished_room_locked(room.room_id, players)
                with room.lock:
                    room.spectators.clear()
            action = "switched to watching" if still_watching else "left the room"
            self._broadcast(notify, make_message(REMATCH, status="cancelled", room_id=room.room_id,
                                                message=f"{session.name} {action}."))

    def _detach_spectator(self, session: ClientSession) -> None:
        with self.state_lock:
            room_id = session.spectating_room_id
            room = self.rooms.get(room_id) or self.finished_rooms.get(room_id)
            session.spectating_room_id = None
        if room is not None:
            with room.lock:
                if session in room.spectators:
                    room.spectators.remove(session)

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
            HISTORY: self._on_history, ROOMS: self._on_rooms, SPECTATE: self._on_spectate,
            REMATCH: self._on_rematch, STATS: self._on_stats,
        }
        handler = handlers.get(msg.get("type"))
        if handler is None:
            session.send(error_message(f"Unknown message type: {msg.get('type')!r}"))
        else:
            handler(session, msg)

    def _on_hello(self, session: ClientSession, msg: dict) -> None:
        mode = msg.get("mode", "pvp")
        if mode not in ("pvp", "ai", "spectate"):
            session.send(error_message("mode must be 'pvp', 'ai', or 'spectate'."))
            return
        difficulty = msg.get("difficulty", "medium")
        if difficulty not in VALID_DIFFICULTIES:
            session.send(error_message("difficulty must be 'easy', 'medium', or 'hard'."))
            return
        with self.state_lock:
            busy = (session.room_id is not None or session.spectating_room_id is not None
                    or session in self.waiting_queue)
        if busy:
            session.send(error_message("You are already in a game or waiting for one."))
            return
        if mode != "spectate":
            self._leave_finished_room(session)
        with self.state_lock:
            # A rematch may have become active while hello was abandoning the old room.
            busy = session.room_id is not None
            if not busy:
                name = str(msg.get("name") or "").strip()[:32]
                session.name = name or session.name
        if busy:
            session.send(error_message("You are already in a game or waiting for one."))
            return
        session.send(make_message(WELCOME, client_id=session.client_id, name=session.name))

        if mode == "spectate":
            if msg.get("room_id") is None:
                self._on_rooms(session, msg)
            else:
                self._on_spectate(session, msg)
            return
        if mode == "ai":
            with self.state_lock:
                room = self._create_room_locked("ai", session, None, difficulty)
        else:
            room = self._pair_or_enqueue(session, enqueue=False)
            if room is None:
                # announce before joining the queue so "waiting" can never arrive
                # after a "match_start" sent by the worker that pairs us
                session.send(make_message(WAITING, message="Waiting for an opponent..."))
                room = self._pair_or_enqueue(session, enqueue=True)
        if room is not None:
            self._send_match_start(room)

    def _send_match_start(self, room: GameRoom, rematch: bool = False) -> None:
        extra = {"rematch": True} if rematch else {}
        with room.lock:
            state = room.state()
            starts = [
                (session, make_message(
                    MATCH_START, mode=room.mode, piece=piece, difficulty=room.difficulty,
                    opponent=room.name_of(room.opponent_of(piece)), rows=room.board.rows,
                    cols=room.board.cols, connect_n=room.board.connect_n, **extra, **state))
                for piece, session in room.players.items() if session is not None
            ]
            spectators = list(room.spectators) if rematch else []
            spectate_start = room.spectate_start(**extra) if spectators else None
        for session, payload in starts:
            session.send(payload)
        if spectate_start is not None:
            self._broadcast(spectators, spectate_start)

    def _play_locked(self, room: GameRoom, col: int, piece: str) -> Tuple[bool, Optional[str]]:
        """Drop a piece and update turn/finished. Caller holds room.lock.

        Returns (accepted, outcome) where outcome is None, "win" or "draw".
        """
        row = room.board.drop_piece(col, piece)
        if row is None:
            return False, None
        room.last_move_pos = {"row": row, "col": col, "piece": piece}
        room.turn_started_at = time.monotonic()
        room.warned_turn = False
        if room.board.check_winner(row, col):
            room.finished = True
            return True, "win"
        if room.board.is_full():
            room.finished = True
            return True, "draw"
        room.advance_turn()
        return True, None

    def _move_payload_locked(self, room: GameRoom, outcome: Optional[str],
                             winner: Optional[str], ai_col: Optional[int]) -> dict:
        fields = room.state()
        fields["last_move"] = room.last_move_pos
        if ai_col is not None:
            fields["ai_col"] = ai_col
        if outcome is None:
            return make_message(BOARD_UPDATE, **fields)
        return make_message(GAME_OVER, reason=outcome, winner=winner,
                            winner_name=room.name_of(winner), **fields)

    def _on_move(self, session: ClientSession, msg: dict) -> None:
        room, piece = self._room_of(session)
        if room is None:
            session.send(error_message("You are not in a game."))
            return
        col = msg.get("col")
        if not isinstance(col, int) or isinstance(col, bool):
            session.send(error_message("move needs an integer 'col'."))
            return

        error, outcome, winner = None, None, None
        snapshot, ai_col = None, None
        with room.lock:
            if room.finished:
                error = "The game is over."
            elif room.current_turn() != piece or room.players.get(piece) is not session:
                error = "Not your turn."
            else:
                accepted, outcome = self._play_locked(room, col, piece)
                if not accepted:
                    error = f"Column {col + 1} is full or does not exist."
                else:
                    winner = piece if outcome == "win" else None
                    if room.mode == "ai" and outcome is None:
                        if room.difficulty == "hard":
                            snapshot = Board.from_dict(room.board.to_dict())
                        else:
                            ai_col = choose_ai_move(room.board, "O", "X",
                                                    difficulty=room.difficulty)
                            if ai_col is not None:
                                _, outcome = self._play_locked(room, ai_col, "O")
                                winner = "O" if outcome == "win" else None
            if error is None and snapshot is None:
                payload = self._move_payload_locked(room, outcome, winner, ai_col)
                recipients = room.all_recipients()
        if error is not None:
            session.send(error_message(error))
            return
        if snapshot is not None:
            ai_col = choose_ai_move(snapshot, "O", "X", difficulty="hard")
            with room.lock:
                if room.finished or room.current_turn() != "O":
                    return
                if ai_col is not None:
                    _, outcome = self._play_locked(room, ai_col, "O")
                    winner = "O" if outcome == "win" else None
                payload = self._move_payload_locked(room, outcome, winner, ai_col)
                recipients = room.all_recipients()
        if outcome is None:
            self._broadcast(recipients, payload)
        else:
            self._finish(room, outcome, winner, payload, recipients, allow_rematch=True)

    def _finish(self, room: GameRoom, outcome: str, winner: Optional[str],
                payload: dict, recipients: List[ClientSession],
                allow_rematch: bool = False) -> None:
        """Record a completed game and retain it for rematches where possible."""
        with room.lock:
            names = {piece: room.name_of(piece) for piece in ("X", "O")}
        with self.state_lock:
            self.games_completed += 1
        with self.leaderboard_lock:
            if outcome in ("win", "timeout"):
                self.leaderboard.record_result(names[winner], "win")
                self.leaderboard.record_result(names[room.opponent_of(winner)], "loss")
            else:
                self.leaderboard.record_result(names["X"], "draw")
                self.leaderboard.record_result(names["O"], "draw")
            for name in set(names.values()):
                stats = self.leaderboard.players[name]
                self.leaderboard_bst.insert(name, stats["wins"], stats["losses"], stats["draws"])
            try:
                self.leaderboard.save(self.scores_file)
            except OSError as exc:
                print(f"[server] could not save {self.scores_file}: {exc}")
        with room.rematch_lock:
            self._close_room(room, allow_rematch=allow_rematch)
            self._broadcast(recipients, payload)

    def _broadcast(self, recipients: List[ClientSession], payload: dict) -> None:
        for session in dict.fromkeys(recipients):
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
            elif room.mode == "ai" and room.current_turn() != piece:
                error = "Not your turn."
            elif room.mode == "pvp" and moves[-1][2] != piece:
                error = "You can only undo your own last move."
            else:
                for _ in range(undo_count):
                    room.board.undo_move()  # pops the MoveHistory stack
                    room.rewind_turn()
                room.turn_started_at = time.monotonic()
                room.warned_turn = False
                room.last_move_pos = None
                if moves:
                    row, col, last_piece = moves[-1]
                    room.last_move_pos = {"row": row, "col": col, "piece": last_piece}
                payload = make_message(BOARD_UPDATE, undo=True, last_move=room.last_move_pos,
                                       **room.state())
                recipients = room.all_recipients()
        if error is not None:
            session.send(error_message(error))
        else:
            self._broadcast(recipients, payload)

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
        room = self._target_room_for_viewer(session)
        if room is None:
            session.send(error_message("You are not in a game."))
            return
        with room.lock:
            is_spectator = session in room.spectators
            room.chat_history.append({"sender": session.name, "text": text,
                                      "spectator": is_spectator})
            recipients = [s for s in room.all_recipients() if s is not session]
        if room.mode == "ai" and not recipients:
            session.send(make_message(CHAT, sender=COMPUTER,
                                      text="Beep boop. I only speak Connect 4."))
        else:
            extra = {"spectator": True} if is_spectator else {}
            self._broadcast(recipients, make_message(CHAT, sender=session.name, text=text, **extra))

    def _on_history(self, session: ClientSession, msg: dict) -> None:
        room = self._target_room_for_viewer(session)
        if room is None:
            session.send(error_message("You are not in a game."))
            return
        with room.lock:
            moves = [
                {"move": i, "piece": piece, "row": row, "col": col,
                 "row_1based": row + 1, "col_1based": col + 1}
                for i, (row, col, piece) in enumerate(room.board.history.moves, start=1)
            ]
        session.send(make_message(HISTORY, room_id=room.room_id, moves=moves))

    def _on_rooms(self, session: ClientSession, msg: dict) -> None:
        with self.state_lock:
            rooms = list(self.rooms.values())
        summaries = []
        for room in rooms:
            with room.lock:
                if not room.finished:
                    summaries.append({
                        "room_id": room.room_id, "mode": room.mode,
                        "difficulty": room.difficulty, "player_x": room.name_of("X"),
                        "player_o": room.name_of("O"), "turn": room.current_turn(),
                        "moves": len(room.board.history.moves), "spectators": len(room.spectators),
                    })
        session.send(make_message(ROOMS, rooms=summaries))

    def _on_spectate(self, session: ClientSession, msg: dict) -> None:
        room_id = msg.get("room_id")
        if not isinstance(room_id, int) or isinstance(room_id, bool):
            session.send(error_message("spectate needs an integer 'room_id'."))
            return
        with self.state_lock:
            busy = session.room_id is not None
            room = self.rooms.get(room_id) or self.finished_rooms.get(room_id)
            previous = session.spectating_room_id
            if not busy and room is not None and session in self.waiting_queue:
                self.waiting_queue.remove(session)
        if busy:
            session.send(error_message("You cannot spectate while playing a game."))
            return
        if room is None:
            session.send(error_message("Room not found."))
            return
        if previous != room_id:
            self._detach_spectator(session)
        # Queue live updates behind the snapshot for this socket only.
        with session.send_lock:
            with room.lock:
                if session not in room.spectators:
                    room.spectators.append(session)
                payload = room.spectate_start()
            with self.state_lock:
                attached = (self.rooms.get(room_id) is room or self.finished_rooms.get(room_id) is room)
                attached = attached and session.room_id is None and session.client_id in self.clients
                if attached:
                    session.spectating_room_id = room_id
            if not attached:
                with room.lock:
                    if session in room.spectators:
                        room.spectators.remove(session)
                payload = error_message("Room is no longer available to spectate.")
            send_json(session.sock, payload)
        if attached:
            self._leave_finished_room(session)

    def _on_rematch(self, session: ClientSession, msg: dict) -> None:
        with self.state_lock:
            room = self.finished_rooms.get(session.last_room_id)
        if room is None:
            session.send(error_message("You do not have a finished game available for a rematch."))
            return
        with room.rematch_lock:
            self._request_rematch(session, room)

    def _request_rematch(self, session: ClientSession, room: GameRoom) -> None:
        with self.state_lock:
            busy = session.room_id is not None or session.spectating_room_id is not None
            retained = self.finished_rooms.get(session.last_room_id) is room
            unavailable = {s for s in self.clients.values() if s.spectating_room_id is not None}
        if busy or not retained:
            session.send(error_message("You do not have a finished game available for a rematch."))
            return

        error, pending = None, False
        with room.lock:
            if room.rematch_cancelled:
                error = "The finished game is no longer available for a rematch."
            elif not room.finished:
                error = "A rematch is already starting."
            elif room.mode == "pvp":
                my_piece = "X" if room.players["X"] is session else "O"
                opponent = room.players[room.opponent_of(my_piece)]
                if opponent is None or opponent.closed.is_set() or opponent in unavailable:
                    error = "Your opponent is unavailable for a rematch."
                else:
                    room.rematch_votes.add(my_piece)
                    pending = len(room.rematch_votes) < 2
            if error is None and not pending:
                room.reset_for_rematch(swap_players=room.mode == "pvp")
                players = list(room.players.items())

        if error is not None:
            session.send(error_message(error))
        elif pending:
            session.send(make_message(REMATCH, status="pending", room_id=room.room_id))
            opponent.send(make_message(REMATCH_OFFERED, room_id=room.room_id,
                                       from_name=session.name))
        else:
            with self.state_lock:
                available = self.finished_rooms.get(room.room_id) is room and all(
                    s.client_id in self.clients and not s.closed.is_set()
                    and s.spectating_room_id is None for _, s in players if s is not None)
                if available:
                    self.finished_rooms.pop(room.room_id)
                    self.rooms[room.room_id] = room
                    for piece, player in players:
                        if player is not None:
                            player.room_id, player.piece = room.room_id, piece
                            player.last_room_id = None
            if available:
                self._send_match_start(room, rematch=True)
            else:
                self._close_room(room)
                session.send(error_message("Your opponent is unavailable for a rematch."))

    def _on_leaderboard(self, session: ClientSession, msg: dict) -> None:
        sort_by = msg.get("sort_by", "wins")
        if sort_by not in ("wins", "winrate"):
            session.send(error_message("sort_by must be 'wins' or 'winrate'."))
            return
        with self.leaderboard_lock:
            if sort_by == "wins":
                top = self.leaderboard_bst.top_n(10)
            else:
                top = merge_sort_standings(self.leaderboard_bst.all_desc(), sort_by="winrate")[:10]
            entries = [{"name": name, "wins": s["wins"], "losses": s["losses"],
                        "draws": s["draws"], "win_rate": round(win_rate(s), 4)} for name, s in top]
        session.send(make_message(LEADERBOARD, entries=entries, sort_by=sort_by))

    def _on_stats(self, session: ClientSession, msg: dict) -> None:
        with self.state_lock:
            rooms = list(self.rooms.values())
            connected_clients = len(self.clients)
            waiting_players = len(self.waiting_queue)
            games_completed = self.games_completed
        spectators = 0
        for room in rooms:
            with room.lock:
                spectators += len(room.spectators)
        session.send(make_message(STATS, connected_clients=connected_clients, active_rooms=len(rooms),
                                  waiting_players=waiting_players, spectators=spectators,
                                  games_completed=games_completed,
                                  active_threads=threading.active_count()))

    def handle_disconnect(self, session: ClientSession) -> None:
        """Forget a client; if it left mid-game, end the game and tell the opponent."""
        with self.state_lock:
            self.clients.pop(session.client_id, None)
            try:
                self.waiting_queue.remove(session)
            except ValueError:
                pass
            room, piece = self.rooms.get(session.room_id), session.piece
        self._detach_spectator(session)
        if room is None:
            self._leave_finished_room(session)
            return
        with room.lock:
            if room.finished:
                return  # The worker finishing the game owns its cleanup.
            room.finished = True
            room.rematch_cancelled = True
            winner = room.opponent_of(piece)
            recipients = [s for s in room.all_recipients() if s is not session]
            payload = make_message(
                GAME_OVER, reason="disconnect", winner=winner, winner_name=room.name_of(winner),
                message=f"{session.name} disconnected.", **room.state())
        self._close_room(room)
        self._broadcast(recipients, payload)

    def check_turn_timeouts(self) -> None:
        if self.turn_timeout <= 0:
            return
        warn_at = max(0.0, self.turn_timeout - min(10.0, self.turn_timeout / 3.0))
        with self.state_lock:
            rooms = list(self.rooms.values())
        for room in rooms:
            with room.lock:
                if room.finished or room.mode != "pvp":
                    continue
                turn = room.current_turn()
                elapsed = time.monotonic() - room.turn_started_at
                expired = elapsed >= self.turn_timeout
                if expired:
                    room.finished = True
                    winner = room.opponent_of(turn)
                    payload = make_message(
                        GAME_OVER, reason="timeout", winner=winner, winner_name=room.name_of(winner),
                        message=f"{room.name_of(turn)} ran out of time.", **room.state())
                elif elapsed >= warn_at and not room.warned_turn:
                    room.warned_turn = True
                    payload = make_message(
                        TIMER_WARNING, room_id=room.room_id, turn=turn,
                        seconds_left=round(max(0.1, self.turn_timeout - elapsed), 1))
                else:
                    continue
                recipients = room.all_recipients()
            if expired:
                self._finish(room, "timeout", winner, payload, recipients, allow_rematch=True)
            else:
                self._broadcast(recipients, payload)


class Connect4Server:
    """TCP acceptor: hands each connection to its own daemon worker thread."""

    def __init__(self, host: str = "127.0.0.1", port: int = 5000, rows: int = 6,
                 cols: int = 7, connect_n: int = 4,
                 scores_file: str = "scores.json", turn_timeout: float = 0.0) -> None:
        self.host = host
        self.port = port
        self.manager = MatchManager(rows, cols, connect_n, scores_file, turn_timeout)
        self.turn_timeout = self.manager.turn_timeout
        self.shutdown_event = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._acceptor: Optional[threading.Thread] = None
        self._turn_timer: Optional[threading.Thread] = None
        self._workers: List[threading.Thread] = []

    def start(self, background: bool = False) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        self.port = sock.getsockname()[1]  # the real port when started with port=0
        sock.listen()
        sock.settimeout(1.0)  # so the accept loop notices shutdown_event
        self._sock = sock
        if self.turn_timeout > 0:
            self._turn_timer = threading.Thread(target=self._check_turns, name="TurnTimer", daemon=True)
            self._turn_timer.start()
        if background:
            self._acceptor = threading.Thread(target=self._accept_loop,
                                              name="Acceptor", daemon=True)
            self._acceptor.start()
        else:
            self._accept_loop()

    def serve_forever(self) -> None:
        self.start(background=False)

    def _check_turns(self) -> None:
        interval = min(0.15, max(0.02, self.turn_timeout / 10.0))
        while not self.shutdown_event.wait(interval):
            self.manager.check_turn_timeouts()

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
            session.close()
            self.manager.handle_disconnect(session)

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
        if self._turn_timer is not None:
            self._turn_timer.join(timeout=2)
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
    parser.add_argument("--turn-timeout", type=float, default=0.0,
                        help="seconds per PvP turn (default 0, disabled)")
    args = parser.parse_args(argv)
    if args.rows < 2 or args.cols < 2:
        parser.error("--rows and --cols must be at least 2")
    if args.connect < 2 or args.connect > max(args.rows, args.cols):
        parser.error("--connect must be between 2 and max(rows, cols)")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if not args.turn_timeout >= 0:
        parser.error("--turn-timeout must be at least 0")
    return args


def main(argv=None) -> None:
    args = parse_args(argv)
    server = Connect4Server(args.host, args.port, args.rows, args.cols, args.connect,
                            args.scores_file, args.turn_timeout)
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
