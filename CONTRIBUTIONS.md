# Contributions

This file records **what each member personally contributed**: the slice they own, and the
commit that proves they did each topic at each milestone. It is how your team proves the
per-student topic rule in [`MILESTONES.md`](MILESTONES.md), and it is what the TA reads at
every checkpoint.

Update it **before every checkpoint** (Weeks 4, 8, 12). Keep every milestone table in this
one file - do not delete the earlier ones; the history matters.

Use each member's full name as it appears in the team table in [`README.md`](README.md),
which is where GitHub usernames are recorded.

---

## Slices

Each member owns **one comparable feature**, built end to end across the term; every
milestone adds its new topics to *each* slice. Agree on these at Milestone 0 and fill them
in - the rest of this file is one row per member, per milestone, against their slice.

| Student | Slice (the feature they own) |
|---------|------------------------------|
| Zain Saleem | <feature> |
| Vincent Hung | <feature> |
| Max Pearce | Board & rules; concurrent multiplayer server/client, socket protocol, matchmaking/turn queues, minimax move hint |
| Priye Ikiriko | Move history stack, greedy AI opponent, and leaderboard |


---

## How to fill in the milestone tables

In each cell, put a **commit hash** (e.g. `a1b2c3d`) - or, if your team is using them, a
**merged pull request** (e.g. `#14`) - **authored by that student** that demonstrates that
topic **in their own slice**.

- One commit or PR can fill two cells if it genuinely covers both topics (a function that
  also holds the feature's state, say).
- A **blank cell** means that student did not demonstrate that topic for that milestone,
  and loses **those individual marks** only - it does not drag down the rest of the team.
- Get a commit hash with `git log --oneline`, and check what a hash actually contains with
  `git show a1b2c3d`. The TA will.

Worked example:

| Student | Planning | Control flow | Collections | Functions |
|---------|----------|--------------|-------------|-----------|
| Alice   | a1b2c3d  | e4f5a6b      | e4f5a6b     | 9f8e7d6   |
| Bob     | b2c3d4e  | 1c2d3e4      | 1c2d3e4     | 7a6b5c4   |

---

## Milestone 1 - Core Prototype (Units 01-02)

| Student | Planning | Control flow | Collections | Functions |
|---------|----------|--------------|-------------|-----------|
| <name>  |          |              |             |           |
| <name>  |          |              |             |           |
| <name>  |          |              |             |           |
| <name>  |          |              |             |           |
| <name>  |          |              |             |           |

<!-- Optional but recommended: a line per member saying which function or file to look at. -->

## Milestone 2 - Practical Application (Unit 03)

| Student | OOP | File I/O | Recursion | Command-line args | Interface (TUI/GUI) |
|---------|-----|----------|-----------|-------------------|---------------------|
| Zain Saleem |     |          |           |                   |                     |
| Vincent Hung |     |          |           |                   |                     |
| Max Pearce | fe85ff8 | fe85ff8 | fe85ff8 | fe85ff8 | fe85ff8 |
| Priye Ikiriko |     |          |           |                   |                     |

<!-- Max: all in `main.py` - `Board` class (OOP); `Board.save`/`load`/`to_dict`/`from_dict` (File I/O);
     `Board.count_direction` (Recursion); `--rows/--cols/--connect/--board-file` in `parse_args` (args);
     `menu`/`play` (Interface). -->

## Milestone 3 - Final Product (Units 04-05)

| Student | Data structure | Algorithm strategy | Sockets | Concurrency |
|---------|----------------|--------------------|---------|-------------|
| Zain Saleem |                |                    |         |             |
| Vincent Hung |                |                    |         |             |
| Priye Ikiriko | 8f8b5c9 | 8f8b5c9, 092337e |         |             |
| Max Pearce | 764996f | 1643a09 | 60e4a06, 764996f | 764996f, 9161cda |

<!-- Max:
     Data structure - 764996f: `server.py` FIFO `MatchManager.waiting_queue` (collections.deque,
       append/popleft) for matchmaking; per-room `GameRoom.turn_queue` deque rotated by
       `advance_turn`/`rewind_turn`; undo pops the `MoveHistory` stack via `Board.undo_move`.
     Algorithm strategy - 1643a09: `hint.py` `suggest_best_move` + `_minimax` (depth-limited
       minimax backtracking with alpha-beta pruning, centre-first ordering), `score_board`
       heuristic; Big-O in the module docstring and README "Big-O note".
     Sockets - 60e4a06: `protocol.py` `send_json`/`read_messages` (NDJSON over TCP);
       764996f: `server.py` `Connect4Server.start`/`_accept_loop` (bind/listen/accept),
       `client.py` `Connect4Client.connect`/`send`/`_listen_loop`.
     Concurrency - 764996f: `server.py` one `_client_worker` thread per client, `state_lock`,
       per-room `GameRoom.lock`, `leaderboard_lock`, per-session `send_lock`, `shutdown_event`,
       unlocked hint snapshot in `_on_hint`; `client.py` receiver thread + `print_lock`;
       9161cda: `tests/test_concurrency.py` (concurrent rooms, Barrier move race, disconnects). -->
