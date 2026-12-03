"""Concurrency, race-condition and protocol tests against a real server on a free port.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""

import json
import os
import queue
import socket
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hint import suggest_best_move  # noqa: E402
from main import EMPTY, Board  # noqa: E402
from protocol import read_messages, send_json  # noqa: E402
from server import Connect4Server  # noqa: E402

TIMEOUT = 5


class TestClient:
    """Minimal protocol client: a reader thread puts every message into a queue."""

    def __init__(self, port, name, mode="pvp"):
        self.name = name
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=TIMEOUT)
        self.sock.settimeout(None)
        self.send_lock = threading.Lock()
        self.inbox = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        self.send(type="hello", name=name, mode=mode)
        self.welcome = self.expect("welcome")

    def _reader(self):
        for msg in read_messages(self.sock):
            self.inbox.put(msg)
        self.inbox.put(None)  # EOF marker

    def send(self, **payload):
        return send_json(self.sock, payload, self.send_lock)

    def expect(self, *types):
        """Return the next message whose type is in `types`, skipping others."""
        deadline = time.time() + TIMEOUT
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise AssertionError(f"{self.name}: timed out waiting for {types}")
            try:
                msg = self.inbox.get(timeout=remaining)
            except queue.Empty:
                continue
            if msg is None:
                raise AssertionError(f"{self.name}: connection closed waiting for {types}")
            if msg.get("type") in types:
                return msg

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def run_parallel(*funcs):
    """Run each function in its own thread; re-raise the first failure in the test thread."""
    errors = []

    def wrap(func):
        try:
            func()
        except BaseException as exc:  # noqa: BLE001 - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=wrap, args=(f,)) for f in funcs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=TIMEOUT * 4)
    if errors:
        raise errors[0]


def wait_until(condition, timeout=TIMEOUT):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def pieces_on(grid):
    return sum(cell != EMPTY for row in grid for cell in row)


class ConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.scores_file = os.path.join(self.tmp.name, "scores.json")
        self.server = Connect4Server(host="127.0.0.1", port=0, scores_file=self.scores_file)
        self.server.start(background=True)
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self.server.stop()
        self.tmp.cleanup()

    def connect(self, name, mode="pvp"):
        client = TestClient(self.server.port, name, mode)
        self.clients.append(client)
        return client

    def pvp_pair(self, name_x, name_o):
        """Connect two clients in order; the first waits and becomes X."""
        x = self.connect(name_x)
        x.expect("waiting")
        o = self.connect(name_o)
        start_x, start_o = x.expect("match_start"), o.expect("match_start")
        self.assertEqual((start_x["piece"], start_o["piece"]), ("X", "O"))
        self.assertEqual(start_x["room_id"], start_o["room_id"])
        return x, o

    def session_of(self, client):
        return self.server.manager.clients[client.welcome["client_id"]]

    def test_two_concurrent_pvp_rooms_and_leaderboard_persistence(self):
        names = ["Ann", "Ben", "Cat", "Dan"]
        clients = {}

        def join(name):
            clients[name] = self.connect(name)

        run_parallel(*[lambda n=n: join(n) for n in names])
        starts = {name: c.expect("match_start") for name, c in clients.items()}
        rooms = {}
        for name, start in starts.items():
            rooms.setdefault(start["room_id"], {})[start["piece"]] = clients[name]
        self.assertEqual(len(rooms), 2)
        self.assertTrue(all(set(r) == {"X", "O"} for r in rooms.values()))

        def play_to_x_win(room):
            x, o = room["X"], room["O"]
            for i, (mover, col) in enumerate([(x, 0), (o, 1)] * 3 + [(x, 0)]):
                mover.send(type="move", col=col)
                kind = "game_over" if i == 6 else "board_update"
                for client in (x, o):
                    msg = client.expect(kind, "error")
                    self.assertEqual(msg["type"], kind, msg)
            # both clients already consumed game_over above; check the winner via scores

        run_parallel(*[lambda r=r: play_to_x_win(r) for r in rooms.values()])

        winners = sorted(r["X"].name for r in rooms.values())
        losers = sorted(r["O"].name for r in rooms.values())
        with open(self.scores_file, encoding="utf-8") as f:
            saved = json.load(f)
        for name in winners:
            self.assertEqual(saved[name]["wins"], 1)
        for name in losers:
            self.assertEqual(saved[name]["losses"], 1)

        asker = clients[names[0]]
        asker.send(type="leaderboard")
        entries = asker.expect("leaderboard")["entries"]
        self.assertEqual(sorted(e["name"] for e in entries if e["wins"] == 1), winners)

    def test_concurrent_pvp_and_pvai_with_live_chat(self):
        a, b = self.pvp_pair("Alice", "Bob")

        def ai_game():
            guest = self.connect("Guest", mode="ai")
            self.assertEqual(guest.expect("match_start")["opponent"], "Computer")
            for i in range(21):
                guest.send(type="move", col=i % 7)
                msg = guest.expect("board_update", "game_over", "error")
                if msg["type"] == "game_over":
                    return
                if msg["type"] == "board_update":
                    self.assertIn("ai_col", msg)

        def pvp_chat():
            # it's X's (Alice's) turn, yet Bob can still chat and query the leaderboard
            b.send(type="chat", text="good luck!")
            chat = a.expect("chat")
            self.assertEqual((chat["sender"], chat["text"]), ("Bob", "good luck!"))
            b.send(type="leaderboard")
            self.assertIsInstance(b.expect("leaderboard")["entries"], list)
            a.send(type="move", col=3)
            self.assertEqual(a.expect("board_update")["turn"], "O")
            self.assertEqual(b.expect("board_update")["turn"], "O")

        run_parallel(ai_game, pvp_chat)

    def test_simultaneous_move_race_protection(self):
        a, b = self.pvp_pair("Racer1", "Racer2")
        session_a = self.session_of(a)
        barrier = threading.Barrier(2)

        def fire(col):
            barrier.wait()
            self.server.manager.handle(session_a, {"type": "move", "col": col})

        # two worker threads hit the same room at the same instant
        run_parallel(lambda: fire(2), lambda: fire(4))
        replies = sorted([a.expect("board_update", "error")["type"],
                          a.expect("board_update", "error")["type"]])
        self.assertEqual(replies, ["board_update", "error"])
        self.assertEqual(b.expect("board_update")["turn"], "O")
        room = self.server.manager.rooms[session_a.room_id]
        self.assertEqual(pieces_on(room.board.grid), 1)
        self.assertEqual(room.current_turn(), "O")

    def test_undo_in_pvp_and_pvai(self):
        a, b = self.pvp_pair("UndoX", "UndoO")
        b.send(type="undo")
        self.assertEqual(b.expect("error")["message"], "No moves to undo.")
        a.send(type="move", col=3)
        a.expect("board_update")
        b.expect("board_update")
        b.send(type="undo")  # not Bob's move to take back
        b.expect("error")
        a.send(type="undo")
        update = a.expect("board_update")
        b.expect("board_update")
        self.assertTrue(update["undo"])
        self.assertEqual(update["turn"], "X")
        self.assertEqual(update["grid"][-1][3], EMPTY)
        room = self.server.manager.rooms[self.session_of(a).room_id]
        self.assertTrue(room.board.history.is_empty())

        guest = self.connect("UndoGuest", mode="ai")
        guest.expect("match_start")
        guest.send(type="move", col=0)
        self.assertEqual(pieces_on(guest.expect("board_update")["grid"]), 2)
        guest.send(type="undo")  # removes the computer's reply and the player's move
        update = guest.expect("board_update")
        self.assertEqual(pieces_on(update["grid"]), 0)
        self.assertEqual(update["turn"], "X")
        guest.send(type="undo")
        self.assertEqual(guest.expect("error")["message"], "No moves to undo.")

    def test_minimax_hint_command_and_algorithm(self):
        board = Board()
        for col in (0, 1, 2):
            board.drop_piece(col, "X")
        self.assertEqual(suggest_best_move(board, "X", "O")[::2], (3, "winning move"))
        self.assertEqual(suggest_best_move(board, "O", "X")[::2], (3, "blocks opponent win"))
        before = [row[:] for row in board.grid]
        suggest_best_move(board, "O", "X")
        self.assertEqual(board.grid, before)  # live board never mutated

        self.assertEqual(suggest_best_move(Board(), "X", "O")[0], 3)  # centre opening
        full = Board(2, 2, 2)
        full.grid = [["X", "O"], ["O", "X"]]
        self.assertIsNone(suggest_best_move(full, "X", "O")[0])

        a, b = self.pvp_pair("HintX", "HintO")
        b.send(type="hint")
        self.assertEqual(b.expect("error")["message"], "Hints are only available on your turn.")
        a.send(type="hint")
        b.send(type="leaderboard")  # answered while the hint is computed
        b.expect("leaderboard")
        hint = a.expect("hint")
        self.assertEqual(hint["col"], 3)
        self.assertEqual(hint["column_1based"], 4)
        self.assertIn("reason", hint)

    def test_midgame_disconnect_notifies_opponent_and_waiting_cleanup(self):
        manager = self.server.manager
        waiter = self.connect("Leaver")
        waiter.expect("waiting")
        waiter.close()
        self.assertTrue(wait_until(lambda: not manager.waiting_queue))

        a, b = self.pvp_pair("Stayer", "Quitter")
        a.send(type="move", col=3)
        b.expect("board_update")
        b.close()  # abrupt disconnect mid-game
        over = a.expect("game_over")
        self.assertEqual(over["reason"], "disconnect")
        self.assertEqual(over["winner"], "X")
        self.assertTrue(wait_until(lambda: not manager.rooms))

        c, d = self.pvp_pair("Next1", "Next2")  # server still healthy
        c.send(type="move", col=0)
        self.assertEqual(d.expect("board_update")["turn"], "O")


if __name__ == "__main__":
    unittest.main()
