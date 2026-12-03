"""Socket integration and terminal rendering tests for the extended game commands."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import random
import socket
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import hint
from client import Connect4Client, parse_args
from local_extras import ComputerBoard, ComputerLeaderboard
from main import EMPTY, Leaderboard, play
from protocol import make_message, read_messages, send_json
from rankings import LeaderboardBST
from server import Connect4Server

TIMEOUT = 5


class SocketClient:
    """Read the next message in order so extra or misplaced replies fail the test."""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=TIMEOUT)
        self.messages = read_messages(self.sock)

    def close(self):
        self.messages.close()
        self.sock.close()


class ExtendedFeaturesTests(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.scores_file = Path(temp_dir.name) / "scores.json"

    def start_server(self, **options):
        self.server = Connect4Server(port=0, scores_file=str(self.scores_file), **options)
        self.addCleanup(self.server.stop)
        self.server.start(background=True)

    def connect(self, name, mode="pvp", **fields):
        client = SocketClient(self.server.port)
        self.addCleanup(client.close)
        client.name = name
        welcome = self.request(client, "hello", "welcome", name=name, mode=mode, **fields)
        self.assertEqual(welcome["name"], name)
        client.client_id = welcome["client_id"]
        return client

    def send(self, client, kind, **fields):
        self.assertTrue(send_json(client.sock, make_message(kind, **fields)))

    def expect(self, client, kind):
        message = next(client.messages, None)
        self.assertIsNotNone(message, f"{client.name}: connection closed or timed out expecting {kind}")
        self.assertEqual(message["type"], kind, f"{client.name}: {message}")
        return message

    def request(self, client, kind, reply=None, **fields):
        self.send(client, kind, **fields)
        return self.expect(client, reply or kind)

    def fan_out(self, recipients, kind):
        messages = [self.expect(client, kind) for client in recipients]
        for message in messages[1:]:
            self.assertEqual(message, messages[0])
        return messages[0]

    def pvp_pair(self):
        x = self.connect("Alex")
        self.expect(x, "waiting")
        o = self.connect("Blair")
        start_x, start_o = self.expect(x, "match_start"), self.expect(o, "match_start")
        self.assertEqual((start_x["piece"], start_o["piece"]), ("X", "O"))
        self.assertEqual(start_x["room_id"], start_o["room_id"])
        return x, o, start_x["room_id"]

    def move(self, mover, col, recipients, kind="board_update"):
        self.send(mover, "move", col=col)
        return self.fan_out(recipients, kind)

    def win_as_x(self, x, o, *spectators):
        recipients = (x, o, *spectators)
        for _ in range(3):
            self.move(x, 0, recipients)
            self.move(o, 1, recipients)
        over = self.move(x, 0, recipients, "game_over")
        self.assertEqual((over["reason"], over["winner"], over["winner_name"]), ("win", "X", x.name))
        return over

    def assert_history(self, client, room_id, *positions):
        reply = self.request(client, "history")
        self.assertEqual(reply["room_id"], room_id)
        self.assertEqual(reply["moves"], [
            {"move": i, "piece": piece, "row": row, "col": col,
             "row_1based": row + 1, "col_1based": col + 1}
            for i, (row, col, piece) in enumerate(positions, start=1)
        ])

    def assert_ai_reply(self, message, human_col):
        ai_col = message["ai_col"]
        self.assertIn(ai_col, range(7))
        grid = message["grid"]
        self.assertEqual(grid[5][human_col], "X")
        self.assertEqual(grid[4 if ai_col == human_col else 5][ai_col], "O")
        self.assertEqual(sum(cell != EMPTY for row in grid for cell in row), 2)
        self.assertEqual(message["turn"], "X")
        return ai_col

    def test_pvp_and_spectator_history_after_undo(self):
        self.start_server()
        x, o, room_id = self.pvp_pair()
        viewer = self.connect("Viewer", mode="spectate", room_id=room_id)
        self.expect(viewer, "spectate_start")
        self.assert_history(x, room_id)
        recipients = (x, o, viewer)
        self.move(x, 3, recipients)
        self.move(o, 3, recipients)
        for client in recipients:
            self.assert_history(client, room_id, (5, 3, "X"), (4, 3, "O"))

        self.send(o, "undo")
        update = self.fan_out(recipients, "board_update")
        self.assertTrue(update["undo"])
        self.assertEqual(update["last_move"], {"row": 5, "col": 3, "piece": "X"})
        for client in recipients:
            self.assert_history(client, room_id, (5, 3, "X"))

    def test_pvai_history_includes_computer_and_undo_removes_both_moves(self):
        self.start_server()
        guest = self.connect("Guest", mode="ai", difficulty="medium")
        room_id = self.expect(guest, "match_start")["room_id"]
        self.assert_history(guest, room_id)
        update = self.move(guest, 3, (guest,))
        self.assertEqual(self.assert_ai_reply(update, 3), 3)
        self.assert_history(guest, room_id, (5, 3, "X"), (4, 3, "O"))
        update = self.request(guest, "undo", "board_update")
        self.assertTrue(update["undo"])
        self.assertIsNone(update["last_move"])
        self.assert_history(guest, room_id)

    def test_rooms_and_live_fan_out_to_two_spectators(self):
        self.start_server()
        x, o, room_id = self.pvp_pair()
        recent = []
        for index in range(21):
            text = f"Message {index}"
            self.send(x, "chat", text=text)
            self.assertEqual(self.expect(o, "chat")["text"], text)
            recent.append({"sender": x.name, "text": text, "spectator": False})

        first = self.connect("First", mode="spectate")
        rooms = self.expect(first, "rooms")["rooms"]
        self.assertEqual([(room["room_id"], room["mode"], room["spectators"]) for room in rooms],
                         [(room_id, "pvp", 0)])
        second = self.connect("Second")
        self.expect(second, "waiting")
        for viewer in (first, second):
            start = self.request(viewer, "spectate", "spectate_start", room_id=room_id)
            self.assertEqual((start["room_id"], start["player_x"], start["player_o"]),
                             (room_id, x.name, o.name))
            self.assertEqual(start["chat_history"], recent[1:])
            self.assertEqual(start["moves"], 0)
            self.assertFalse(start["finished"])
        self.assertEqual(self.request(first, "stats")["waiting_players"], 0)
        rooms = self.request(first, "rooms")["rooms"]
        self.assertEqual(rooms[0]["spectators"], 2)
        update = self.move(x, 3, (x, o, first, second))
        self.assertEqual((update["turn"], update["grid"][5][3]), ("O", "X"))

        self.send(first, "chat", text="Good luck!")
        chat = self.fan_out((x, o, second), "chat")
        self.assertEqual(chat, {"type": "chat", "sender": first.name, "text": "Good luck!",
                                "spectator": True})
        for command, fields in (("move", {"col": 0}), ("undo", {}), ("hint", {})):
            with self.subTest(command=command):
                self.assertEqual(self.request(second, command, "error", **fields)["message"],
                                 "You are not in a game.")
        self.assert_history(second, room_id, (5, 3, "X"))

        worker = next(t for t in self.server._workers if t.name == f"ClientWorker-{first.client_id}")
        first.close()
        worker.join(TIMEOUT)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.request(second, "rooms")["rooms"][0]["spectators"], 1)
        update = self.move(o, 2, (x, o, second))
        self.assertEqual(update["turn"], "X")
        first = self.connect("First", mode="spectate", room_id=room_id)
        start = self.expect(first, "spectate_start")
        self.assertEqual(start["grid"], update["grid"])
        self.assertEqual(start["chat_history"][-1], {"sender": "First", "text": "Good luck!",
                                                     "spectator": True})
        self.win_as_x(x, o, first, second)
        self.assertEqual(self.request(second, "rooms")["rooms"], [])
        self.assertEqual(len(self.request(second, "history")["moves"]), 9)

    def test_rematch_swaps_pieces_and_keeps_two_spectators(self):
        self.start_server()
        x, o, room_id = self.pvp_pair()
        viewers = [self.connect(name, mode="spectate", room_id=room_id) for name in ("V1", "V2")]
        self.fan_out(viewers, "spectate_start")
        self.win_as_x(x, o, *viewers)

        offer_handled = threading.Event()

        def delay_offer_return(sock, payload, lock=None):
            sent = send_json(sock, payload, lock)
            if payload["type"] == "rematch_offered":
                offer_handled.wait(TIMEOUT * 2)
            return sent

        with patch("server.send_json", side_effect=delay_offer_return):
            self.send(x, "rematch")
            try:
                offer = self.expect(o, "rematch_offered")
                self.assertEqual((offer["room_id"], offer["from_name"]), (room_id, x.name))
                self.send(o, "rematch")
                self.assertEqual(self.expect(x, "rematch")["status"], "pending")
            finally:
                offer_handled.set()
        for player, piece, opponent in ((x, "O", o.name), (o, "X", x.name)):
            start = self.expect(player, "match_start")
            self.assertTrue(start["rematch"])
            self.assertEqual((start["piece"], start["opponent"], start["turn"]), (piece, opponent, "X"))
            self.assertEqual(start["room_id"], room_id)
            self.assertEqual(start["grid"], [[EMPTY] * 7 for _ in range(6)])
        start = self.fan_out(viewers, "spectate_start")
        self.assertTrue(start["rematch"])
        self.assertEqual((start["room_id"], start["player_x"], start["player_o"]),
                         (room_id, o.name, x.name))
        self.assertEqual(start["moves"], 0)
        self.assertFalse(start["finished"])
        self.assert_history(viewers[0], room_id)
        self.assertEqual(self.request(x, "move", "error", col=2)["message"], "Not your turn.")
        self.assertEqual(self.move(o, 2, (x, o, *viewers))["grid"][5][2], "X")

    def test_pending_rematch_cancelled_when_offer_recipient_disconnects(self):
        self.start_server()
        x, o, room_id = self.pvp_pair()
        self.win_as_x(x, o)
        self.assertEqual(self.request(x, "rematch")["status"], "pending")
        self.expect(o, "rematch_offered")
        o.close()

        cancelled = self.expect(x, "rematch")
        self.assertEqual((cancelled["status"], cancelled["room_id"]), ("cancelled", room_id))
        self.assertIn(o.name, cancelled["message"])
        self.assertEqual(self.request(x, "rematch", "error")["message"],
                         "You do not have a finished game available for a rematch.")

    def test_pending_rematch_cancelled_when_offerer_disconnects(self):
        self.start_server()
        x, o, room_id = self.pvp_pair()
        self.win_as_x(x, o)
        self.assertEqual(self.request(x, "rematch")["status"], "pending")
        self.expect(o, "rematch_offered")
        x.close()

        cancelled = self.expect(o, "rematch")
        self.assertEqual((cancelled["status"], cancelled["room_id"]), ("cancelled", room_id))
        self.assertIn(x.name, cancelled["message"])

    def test_pending_rematch_cancelled_when_opponent_watches_another_room(self):
        self.start_server()
        x, o, room_id = self.pvp_pair()
        self.win_as_x(x, o)
        guest = self.connect("Guest", mode="ai")
        watch_id = self.expect(guest, "match_start")["room_id"]
        self.assertEqual(self.request(x, "rematch")["status"], "pending")
        self.expect(o, "rematch_offered")

        self.request(o, "spectate", "spectate_start", room_id=watch_id)
        cancelled = self.expect(x, "rematch")
        self.assertEqual((cancelled["status"], cancelled["room_id"]), ("cancelled", room_id))
        self.assertIn(o.name, cancelled["message"])

    def test_spectator_receives_snapshot_before_a_concurrent_move(self):
        self.start_server()
        x, o, room_id = self.pvp_pair()
        viewer = self.connect("Viewer", mode="spectate")
        self.expect(viewer, "rooms")
        with self.server.manager.state_lock:
            viewer_sock = self.server.manager.clients[viewer.client_id].sock
        snapshot_started, update_started = threading.Event(), threading.Event()

        def overlap_sends(sock, payload, lock=None):
            if sock is not viewer_sock:
                return send_json(sock, payload, lock)
            if payload["type"] == "spectate_start":
                snapshot_started.set()
                if not update_started.wait(TIMEOUT * 2):
                    return False
            elif payload["type"] == "board_update":
                # If the live update can write now, send it before releasing the snapshot.
                if lock.acquire(blocking=False):
                    try:
                        return send_json(sock, payload)
                    finally:
                        lock.release()
                        update_started.set()
                update_started.set()
            return send_json(sock, payload, lock)

        with patch("server.send_json", side_effect=overlap_sends):
            try:
                self.send(viewer, "spectate", room_id=room_id)
                self.assertTrue(snapshot_started.wait(TIMEOUT))
                self.move(x, 0, (x, o))
                self.assertEqual(self.expect(viewer, "spectate_start")["moves"], 0)
                self.assertEqual(self.expect(viewer, "board_update")["grid"][5][0], "X")
            finally:
                update_started.set()

    def test_pvai_rematch_starts_immediately_with_same_difficulty(self):
        self.start_server(connect_n=2)
        guest = self.connect("Guest", mode="ai", difficulty="medium")
        start = self.expect(guest, "match_start")
        self.move(guest, 0, (guest,))
        over = self.move(guest, 1, (guest,), "game_over")
        self.assertEqual((over["reason"], over["winner"], over["winner_name"]), ("win", "X", guest.name))

        fresh = self.request(guest, "rematch", "match_start")
        self.assertTrue(fresh.pop("rematch"))
        self.assertEqual(fresh, start)
        self.assert_history(guest, start["room_id"])
        self.assertEqual(self.assert_ai_reply(self.move(guest, 1, (guest,)), 1), 0)

    def test_easy_medium_and_other_commands_respond_during_hard_minimax(self):
        self.start_server()
        clients = {}
        rooms = {}
        for difficulty in ("easy", "medium", "hard"):
            client = self.connect(difficulty, mode="ai", difficulty=difficulty)
            start = self.expect(client, "match_start")
            self.assertEqual((start["mode"], start["difficulty"], start["opponent"]),
                             ("ai", difficulty, "Computer"))
            clients[difficulty] = client
            rooms[difficulty] = start["room_id"]
        x, o, _ = self.pvp_pair()
        search_started, release_search = threading.Event(), threading.Event()
        real_minimax = hint._minimax

        def pause_minimax(board, depth, *args):
            if not search_started.is_set():
                self.assertEqual(depth, 3)  # one candidate move has already been played
                search_started.set()
                self.assertTrue(release_search.wait(3 * TIMEOUT))
            return real_minimax(board, depth, *args)

        with patch("hint._minimax", side_effect=pause_minimax), patch("ai_levels.random", random.Random(0)):
            self.send(clients["hard"], "move", col=0)
            try:
                self.assertTrue(search_started.wait(TIMEOUT), "hard AI never entered minimax")
                for difficulty in ("easy", "medium"):
                    self.send(clients[difficulty], "move", col=0)
                for difficulty in ("easy", "medium"):
                    update = self.expect(clients[difficulty], "board_update")
                    self.assertEqual(update["room_id"], rooms[difficulty])
                    self.assertEqual(self.assert_ai_reply(update, 0), {"easy": 6, "medium": 3}[difficulty])
                self.assertEqual(self.move(x, 0, (x, o))["turn"], "O")
                stats = self.request(o, "stats")
                self.assertEqual((stats["connected_clients"], stats["active_rooms"]), (5, 4))
                summaries = self.request(o, "rooms")["rooms"]
                hard_room = next(room for room in summaries if room["room_id"] == rooms["hard"])
                self.assertEqual((hard_room["turn"], hard_room["moves"]), ("O", 1))
            finally:
                release_search.set()
            update = self.expect(clients["hard"], "board_update")
            self.assertEqual(update["room_id"], rooms["hard"])
            self.assert_ai_reply(update, 0)

    def test_turn_timer_warns_expires_persists_scores_and_joins(self):
        # Advance only the match clock while the real daemon runs its regular polling loop.
        clock = Mock()
        clock.monotonic.return_value = 100.0
        with patch("server.time", clock):
            self.start_server(turn_timeout=0.5)
            timer = self.server._turn_timer
            self.assertEqual(timer.name, "TurnTimer")
            self.assertTrue(timer.daemon and timer.is_alive())
            x, o, room_id = self.pvp_pair()
            viewer = self.connect("Viewer", mode="spectate", room_id=room_id)
            self.expect(viewer, "spectate_start")
            recipients = (x, o, viewer)

            clock.monotonic.return_value = 100.375
            warning = self.fan_out(recipients, "timer_warning")
            self.assertEqual((warning["room_id"], warning["turn"], warning["seconds_left"]),
                             (room_id, "X", 0.1))
            clock.monotonic.return_value = 100.5
            over = self.fan_out(recipients, "game_over")
            self.assertEqual((over["room_id"], over["reason"], over["winner"], over["winner_name"]),
                             (room_id, "timeout", "O", o.name))
            self.assertIn(x.name, over["message"])

            scores = Leaderboard.load(str(self.scores_file)).players
            self.assertEqual(scores, {x.name: {"wins": 0, "losses": 1, "draws": 0},
                                      o.name: {"wins": 1, "losses": 0, "draws": 0}})
            tree = self.server.manager.leaderboard_bst
            self.assertIsInstance(tree, LeaderboardBST)
            self.assertEqual(tree.top_n(2), [(o.name, scores[o.name]), (x.name, scores[x.name])])
            stats = self.request(x, "stats")
            self.assertEqual((stats["active_rooms"], stats["games_completed"]), (0, 1))

            threads = [timer, self.server._acceptor, *self.server._workers]
            self.server.stop()
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertNotIn(timer, threading.enumerate())

    def test_live_stats_and_leaderboard_sorting(self):
        Leaderboard({"Bulk": {"wins": 3, "losses": 3, "draws": 0},
                     "Perfect": {"wins": 2, "losses": 0, "draws": 0},
                     "Steady": {"wins": 2, "losses": 0, "draws": 1}}).save(str(self.scores_file))
        threads_before = threading.active_count()
        self.start_server()
        x, o, room_id = self.pvp_pair()
        guest = self.connect("Guest", mode="ai")
        self.expect(guest, "match_start")
        viewer = self.connect("Viewer", mode="spectate", room_id=room_id)
        self.expect(viewer, "spectate_start")
        waiter = self.connect("Waiter")
        self.expect(waiter, "waiting")
        stats = self.request(waiter, "stats")
        self.assertEqual({key: stats[key] for key in (
            "connected_clients", "active_rooms", "waiting_players", "spectators", "games_completed"
        )}, {"connected_clients": 5, "active_rooms": 2, "waiting_players": 1,
             "spectators": 1, "games_completed": 0})
        self.assertGreaterEqual(stats["active_threads"], threads_before + 6)

        for sort_by, order, win_rates in (
            ("wins", ["Bulk", "Steady", "Perfect"], [0.5, 0.6667, 1.0]),
            ("winrate", ["Perfect", "Steady", "Bulk"], [1.0, 0.6667, 0.5]),
        ):
            with self.subTest(sort_by=sort_by):
                standings = self.request(guest, "leaderboard", sort_by=sort_by)
                self.assertEqual(standings["sort_by"], sort_by)
                self.assertEqual([entry["name"] for entry in standings["entries"]], order)
                self.assertEqual([entry["win_rate"] for entry in standings["entries"]], win_rates)
        error = self.request(x, "leaderboard", "error", sort_by="losses")
        self.assertEqual(error["message"], "sort_by must be 'wins' or 'winrate'.")
        self.win_as_x(x, o, viewer)
        stats = self.request(waiter, "stats")
        self.assertEqual((stats["active_rooms"], stats["spectators"], stats["games_completed"]), (1, 0, 1))


class ClientRenderingTests(unittest.TestCase):
    def test_extended_messages_with_color_and_no_color(self):
        grid = [[EMPTY, EMPTY], ["X", EMPTY]]
        cases = [
            ("spectate_start", {"room_id": 2, "player_x": "Alex", "player_o": "Blair",
                                "grid": grid, "turn": "O", "cols": 2, "rematch": True,
                                "chat_history": [{"sender": "Alex", "text": "Ready"}]},
             ("Spectating Room #2", "Rematch started", "[Alex] Ready", "Current turn: O")),
            ("rematch_offered", {"from_name": "Alex"}, ("Alex wants a rematch",)),
            ("rematch", {"status": "pending"}, ("waiting for opponent",)),
            ("rematch", {"status": "cancelled", "message": "Blair left the room."},
             ("[Rematch cancelled]", "Blair left the room.")),
            ("rematch", {"status": "cancelled"}, ("[Rematch cancelled]",)),
            ("history", {"moves": [{"piece": "X", "row": 1, "col": 0}]},
             ("Move 1: Player X", "Row 2, Column 1")),
            ("rooms", {"rooms": [{"room_id": 2, "player_x": "Alex", "player_o": "Blair",
                                   "mode": "pvp", "difficulty": "medium", "turn": "O",
                                   "moves": 1, "spectators": 2}]}, ("Room #2 [pvp]", "2 watching")),
            ("stats", {"connected_clients": 4, "active_rooms": 1, "waiting_players": 0,
                       "spectators": 2, "active_threads": 6, "games_completed": 1},
             ("[Server stats]", "Connected clients: 4", "Games completed: 1")),
            ("timer_warning", {"seconds_left": 0.1, "turn": "O"}, ("[0.1s left for O!]",)),
            ("leaderboard", {"sort_by": "winrate", "entries": [
                {"name": "Alex", "wins": 3, "losses": 0, "draws": 1, "win_rate": 0.75}]},
             ("Leaderboard by winrate", "Alex: 3W / 0L / 1D | 75.0% wins")),
            ("chat", {"sender": "Viewer", "text": "Nice move!", "spectator": True},
             ("[Spectator]", "Viewer: Nice move!")),
            ("game_over", {"reason": "timeout", "winner": "X", "winner_name": "Alex",
                           "message": "Blair ran out of time.", "grid": grid},
             ("Game over", "Blair ran out of time.", "Alex wins.")),
        ]
        for cli_args in ([], ["--no-color"]):
            output = io.StringIO()
            output.isatty = lambda: True
            no_color = parse_args(cli_args).no_color
            with patch.dict(os.environ, {"NO_COLOR": ""}), redirect_stdout(output):
                client = Connect4Client("127.0.0.1", 0, "Viewer", no_color=no_color)
                for kind, fields, expected in cases:
                    with self.subTest(kind=kind, fields=fields, no_color=no_color):
                        start = output.tell()
                        client._render(make_message(kind, **fields))
                        for text in expected:
                            self.assertIn(text, output.getvalue()[start:])
            self.assertTrue(client.spectating)
            self.assertIsNone(client.piece)
            self.assertEqual(client.cols, 2)
            self.assertEqual("\x1b[" in output.getvalue(), not no_color)

    def test_disconnect_prompts_for_rooms_without_rematch(self):
        client = Connect4Client("127.0.0.1", 0, "Alex", no_color=True)
        client.piece = "X"
        output = io.StringIO()
        with redirect_stdout(output):
            client._render(make_message("game_over", reason="disconnect", winner="X",
                                        winner_name="Alex", message="Blair disconnected."))
        self.assertIn("Blair disconnected.", output.getvalue())
        self.assertIn("'r' for rooms", output.getvalue())
        self.assertNotIn("'n' for rematch", output.getvalue())


class LocalAiTests(unittest.TestCase):
    def test_human_finishing_move_uses_local_pvai_score_names(self):
        draw = {"wins": 0, "losses": 0, "draws": 1}
        win = {"wins": 1, "losses": 0, "draws": 0}
        loss = {"wins": 0, "losses": 1, "draws": 0}
        for grid, result, expected in (
            (("-OX", "XOO", "OXX"), "It's a draw.", {"Player": draw, "Computer": draw}),
            (("---", "XO-", "XO-"), "Player X wins!", {"Player": win, "Computer": loss}),
        ):
            with self.subTest(result=result), tempfile.TemporaryDirectory() as tmp:
                board = ComputerBoard(3, 3, 3, difficulty="hard")
                board.grid = [list(row) for row in grid]
                scores_file = str(Path(tmp) / "scores.json")
                output = io.StringIO()
                with patch("builtins.input", return_value="1"), redirect_stdout(output):
                    play(board, None, ComputerLeaderboard(), scores_file, vs_computer=True)
                self.assertIn(result, output.getvalue())
                self.assertEqual(Leaderboard.load(scores_file).players, expected)


if __name__ == "__main__":
    unittest.main()
