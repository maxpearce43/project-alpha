# Connect 4 Online

## The application

A concurrent TCP server hosts many **Connect 4** games at once. From your terminal, you
can play against another person (PvP), play the computer (PvAI), or watch a live game.
Players can undo moves, ask for a minimax hint, and request rematches. Players and
spectators can chat, review move history, and check the persistent leaderboard. Local
two-player and computer games run from `main.py`.

## The team

| Full name | GitHub username |
|-----------|-----------------|
| Zain Saleem | @zainsaleem1-rgb |
| Vincent Hung | @vincenth933 |
| Max Pearce | @maxpearce43 |
| Priye Ikiriko | @dakeipriyeikiriko |

Note:  Be sure to [add all of the group members to as collaborators on this repository](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/repository-access-and-collaboration/inviting-collaborators-to-a-personal-repository).

<!-- Fill this in at Milestone 0. Teams of four: delete the fifth row.
     The GitHub username must be the one that authors your commits, so your work in the
     history can be matched to you - check yours with:  git log --format='%an <%ae>'
     Who owns which slice, and what each member contributed, go in CONTRIBUTIONS.md. -->

## Running it

Python 3.9+, standard library only. Run everything from the repository root.

**Local game.** Run `main.py` for the standard menu. The optional `local_extras.py`
menu adds BST high scores, AI difficulty, and online setup.

```
python3 main.py
python3 local_extras.py --difficulty medium
```

Both launchers accept `--rows`, `--cols`, `--connect`, `--scores-file`, and `--board-file`.

**Online play.** Start the server once and run each client in its own terminal. To
accept players on other machines, start the server with `--host 0.0.0.0` and connect
clients with `--host <server-ip>`.

```
python3 server.py --port 5000 --turn-timeout 30
python3 client.py --name Max --mode pvp
python3 client.py --name Alex --mode pvp     # paired with Max (first come, first served)
python3 client.py --name Guest --mode ai --difficulty hard
python3 client.py --name Viewer --mode spectate --room 1 --no-color
```

The server's `--turn-timeout` sets the time per PvP turn in seconds. It defaults to
`0` (disabled). Board and storage options include `--rows`, `--cols`, `--connect`, and
`--scores-file`.

Set `--difficulty {easy,medium,hard}` in `local_extras.py` or in the online client.
Both default to `medium`. In `--mode spectate`, use `--room <id>` to watch a specific
room, or skip it to list live rooms on connect. `--no-color` disables ANSI colors, as
do `NO_COLOR` and output redirected from a terminal.

Type an in-game command and press Enter.

| Command | Action |
|---------|--------|
| `1`-`N` | drop a piece in that column (default `N` is 7) |
| `u` | undo your last move (versus the computer: your move and its reply) |
| `h` | hint - the minimax search suggests a column |
| `m` | show the room's move history |
| `l` | show the leaderboard by wins |
| `lw` | show the leaderboard by win rate |
| `c <msg>` | chat with players and spectators on either player's turn |
| `r` | list live rooms |
| `w <id>` | watch a room (also accepts `w<id>`) |
| `n` | request or accept a rematch after a game |
| `s` | show live server statistics |
| `q` | quit (leaving an active game notifies your opponent and spectators) |

**Tests.** The concurrency tests start a real server on a free port and save scores
in a temporary directory.

```
python3 -m unittest discover -s tests -v
```

## Design

### How the pieces fit together

| Piece | File | Job |
|-------|------|-----|
| Client | `client.py` | the main thread reads commands while a daemon receiver prints server messages |
| Terminal UI | `ansi_ui.py` | Unicode box-drawn boards, last-move highlights, badges, and banners with a plain fallback for non-TTY output |
| Protocol | `protocol.py` | newline-delimited JSON over TCP: one JSON object per line, every message has a `type` |
| Server | `server.py` | `Connect4Server` accepts connections and starts one worker thread per client; `MatchManager` holds matchmaking, rooms and the leaderboard |
| Engine | `main.py` | `Board` (rules, win check, undo), `MoveHistory`, and persistent `Leaderboard` |
| Local extras | `local_extras.py` | menu for AI difficulty, BST high scores, and online setup built on the local engine |
| Computer opponent | `ai_levels.py` | easy takes immediate wins or plays randomly, medium plays greedily, and hard uses depth-limited alpha-beta minimax |
| Hints | `hint.py` | depth-limited minimax with alpha-beta pruning, run on a copy of the board |
| Rankings | `rankings.py` | `LeaderboardBST` ranks by wins and recursive `merge_sort_standings` supports sorting by win rate |
| Storage | `scores.json` | player names mapped to wins, losses, and draws |

Clients send `hello`, `move`, `undo`, `hint`, `history`, `leaderboard`, `chat`, `rooms`,
`spectate`, `rematch`, `stats`, and `quit`. The server sends `welcome`, `waiting`,
`match_start`, `spectate_start`, `board_update`, `game_over`, `hint`, `history`,
`leaderboard`, `chat`, `rooms`, `rematch`, `rematch_offered`, `stats`, `timer_warning`,
and `error`. Invalid inputs such as moving out of turn get an `error` reply.

```mermaid
flowchart TD
    subgraph Clients["Concurrent clients · client.py"]
        C["Players and spectators"]
        C --> I["Main thread · input loop"]
        C --> R["Daemon receiver · _listen_loop<br/>Renders live via print_lock while input continues"]
    end

    I -->|"client send_lock · send_json"| TCP["protocol.py · TCP (AF_INET / SOCK_STREAM)<br/>One full-duplex NDJSON connection per client"]
    TCP -->|"new connection"| A["Connect4Server · main acceptor<br/>accept() uses a 1 s timeout and checks shutdown_event"]
    A -->|"starts one daemon ClientWorker per connection"| W["Worker Threads #1, #2, … #N"]
    TCP -->|"client NDJSON · read_messages"| W
    W -->|"commands / disconnect"| S
    T["TurnTimer daemon"] -->|"checks PvP turn deadlines when enabled"| P

    subgraph MM["MatchManager"]
        S["state_lock · clients, rooms, FIFO waiting_queue"]
        S -->|"PvP matchmaking"| P["PvP room · room.lock<br/>Board, turn queue, move history, spectators, recent chat"]
        S -->|"Immediate computer game"| Q["PvAI room · independent room.lock<br/>AI uses the room's selected difficulty"]
        P -->|"release room.lock · game ends"| L["leaderboard_lock<br/>Leaderboard updates and scores.json writes"]
        Q -->|"release room.lock · game ends"| L
        S -->|"after disconnect cleanup"| B["Live events to players and spectators<br/>Each recipient has its own send_lock"]
        P -->|"after room update"| B
        Q -->|"after room update"| B
        L -->|"game-over events"| B
    end

    B -->|"send_json"| TCP
    TCP -->|"read_messages · room updates and command replies"| R
    MM -.-> O["Strict order · state_lock → release → room.lock<br/>→ release → leaderboard_lock → per-client send_lock"]
```

### Concurrency model

- **One thread per client.** The acceptor thread starts a daemon worker for every
  connection, so a slow or idle player never blocks anyone else. `accept()` uses a 1 s
  timeout and checks `shutdown_event`, so `stop()` / Ctrl+C shuts down cleanly.
- **`state_lock`** guards the shared registry: connected clients, the rooms dict and the
  FIFO `waiting_queue`. It is held only for dictionary/queue updates, never for game logic.
- **`room.lock`** (one per game) makes "check the turn, drop the piece, rotate the turn"
  atomic, so two moves arriving at the same instant can never both be accepted. Rooms are
  independent: games in different rooms run in parallel.
- **Hints run unlocked.** The worker holds `room.lock` only long enough to copy the board,
  then runs the minimax search on the copy, so a hint never stalls the game or the server.
- **Spectator fan-out.** A room worker captures the recipients and game state under
  `room.lock` and releases it before sending live board, chat, and game-over events to
  players and spectators. New spectators receive the current board and up to 20 recent
  chat messages.
- **Rematches.** A finished PvP room restarts when both players request a rematch.
  The players swap pieces, the board resets, and spectators stay in the room.
  A PvAI rematch starts on the player's request with the same difficulty.
- **Turn timer.** When enabled, the `TurnTimer` daemon checks active PvP rooms for
  warnings and expired turns. It uses `shutdown_event.wait(...)` between checks so
  it can wake promptly at shutdown.
- **`leaderboard_lock`** serializes leaderboard updates and `scores.json` writes when two
  games finish at once.
- **Per-client `send_lock`** stops two threads (say, a chat and a move update) from
  interleaving bytes on one socket.
- **Deadlock-free ordering.** Locks are always taken in the order state_lock, room.lock,
  leaderboard_lock, send_lock - and each is released before the next is taken - so no two
  threads can ever wait on each other in a cycle.
- **Disconnects.** When a socket closes, its worker removes the player from the waiting
  queue, or ends their game and immediately sends the opponent `game_over` with
  `reason="disconnect"`.
- **Client.** The receiver thread prints updates and chat the moment they arrive while the
  main thread waits for input; a `print_lock` keeps their output from mixing.

### Data structures

| Structure | Where | Why | Cost |
|-----------|-------|-----|------|
| Stack (`MoveHistory`) | `Board.history` | undo pops the most recent move first | push/pop O(1) |
| FIFO queue (`collections.deque`) | `MatchManager.waiting_queue` | players are paired first come, first served | append/popleft O(1) |
| Turn queue (`collections.deque(["X", "O"])`) | `GameRoom.turn_queue` | front is whose turn it is; `rotate(-1)` advances, `rotate(1)` rewinds on undo | rotate O(1) |
| Bounded deque (`collections.deque(maxlen=20)`) | `GameRoom.chat_history` | keeps the latest 20 messages for new spectators | append O(1) |
| Dicts | clients, rooms, leaderboard | look up a session or room by id, a player by name | O(1) average |
| Ordered binary search tree (`LeaderboardBST`) | `rankings.py` | keeps standings ordered by wins and supports score updates | insert/search/delete O(h), full traversal O(n) |

### Big-O note

Let R be the number of rows, C the number of columns, and d the search depth.
For standings, let n be the number of players and h the height of the tree.

- **Easy AI.** Checks columns for an immediate win, then picks randomly among playable
  columns if there is no winning move. Dropping a test piece and checking its four
  directions costs O(max(R, C)), for **O(C × max(R, C))** time per move. Medium uses
  Priye's greedy opponent, described in the original Big-O Analysis below.
- **Hard AI and hints.** Both use depth-limited alpha-beta minimax. On a copy of the
  board, the search tries each move, recurses on possible replies, and undoes each move.
  At depth d it examines at most C^d leaf positions. Scoring scans the board's windows,
  giving **O(C^d × R × C)** worst-case time for a fixed connect target. Alpha-beta pruning
  can reduce the number of positions visited, and trying the centre columns first helps
  cut off branches earlier.
- **Wins leaderboard.** Insert, search, and delete take **O(h)** in
  `LeaderboardBST`. A full reverse in-order traversal returns all n standings in
  **O(n)** time. In a skewed tree, h can grow to n.
- **Win-rate leaderboard.** The recursive `merge_sort_standings` splits the standings
  in half, sorts each half, and merges the results. It guarantees **O(n log n)** time
  with **O(n)** auxiliary space.

## Required Files

| File | What it is |
|------|------------|
| [`MILESTONES.md`](MILESTONES.md) | **the project requirements** - all four milestones, what's due when |
| [`CONTRIBUTIONS.md`](CONTRIBUTIONS.md) | who owns which slice, and which commit proves each member did each topic |
| [`AI-USAGE.md`](AI-USAGE.md) | the AI policy, and your team's disclosure |

> **This file is yours.** The sections above are part of your Milestone 0 write-up - fill
> them in together, and fill in the slices table in `CONTRIBUTIONS.md` at the same time.
> From Milestone 1 on, grow "The application" and "Running it" into a real README for your
> project, and keep the team table, the tech plan, and these pointers.

Big-O Analysis

Let n represent the number of columns or rows being checked.

The algorithm checks each available column for a possible winning move. Each simulated move checks the board in a fixed number of directions, taking O(n) time.

Since the algorithm checks up to n columns, the overall time complexity is O(n²).