# Connect 4 Online

## The application

A networked, multi-user **Connect 4**: a concurrent TCP server hosts many games at once,
and players connect from their own terminals to be matched against another person (PvP)
or the computer (PvAI). Players can chat mid-game, undo moves, ask for a minimax move hint
and check a persistent leaderboard. The original single-machine game (two players at one
keyboard, or versus the computer) still runs from `main.py`.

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

**Local game** (two players at one keyboard, or versus the computer; menu option 5 joins
an online server):

```
python3 main.py                       # options: --rows --cols --connect --scores-file --board-file
```

**Online play** - start the server once, then connect two or more clients, each in its
own terminal (or on another machine with `--host <server-ip>`; start the server with
`--host 0.0.0.0` to accept remote players):

```
python3 server.py --port 5000          # options: --host --rows --cols --connect --scores-file
python3 client.py --name Max --mode pvp
python3 client.py --name Alex --mode pvp     # paired with Max (first come, first served)
python3 client.py --name Guest --mode ai     # plays the computer at the same time
```

In-game commands (type one, then Enter):

| Command | Action |
|---------|--------|
| `1`-`7` | drop a piece in that column |
| `u` | undo your last move (versus the computer: your move and its reply) |
| `h` | hint - the minimax search suggests a column |
| `l` | show the leaderboard |
| `c <msg>` | chat with your opponent (works on either player's turn) |
| `q` | quit (your opponent is told immediately) |

**Tests** (start a real server on a free port; nothing is written to the repository):

```
python3 -m unittest discover -s tests -v
```

## Design

### How the pieces fit together

| Piece | File | Job |
|-------|------|-----|
| Client | `client.py` | two threads: the main thread reads commands, a daemon receiver prints server messages as they arrive |
| Protocol | `protocol.py` | newline-delimited JSON over TCP: one JSON object per line, every message has a `type` |
| Server | `server.py` | `Connect4Server` accepts connections and starts one worker thread per client; `MatchManager` holds matchmaking, rooms and the leaderboard |
| Engine | `main.py` | `Board` (rules, win check, undo), `MoveHistory`, greedy computer player, `Leaderboard` |
| Hints | `hint.py` | depth-limited minimax with alpha-beta pruning, run on a copy of the board |
| Storage | `scores.json` | the leaderboard, written by the server after every finished game |

Client to server messages: `hello`, `move`, `undo`, `hint`, `leaderboard`, `chat`, `quit`.
Server to client: `welcome`, `waiting`, `match_start`, `board_update`, `game_over`, `hint`,
`leaderboard`, `chat`, `error`. Bad input (malformed JSON, a full column, moving out of
turn) gets an `error` reply and never crashes the server.

```mermaid
flowchart TD
    subgraph Clients["Concurrent clients · client.py"]
        C["Client 1 (Max), Client 2 (Alex), and more"]
        C --> I["Main thread · input loop<br/>1–7 move · u undo · h hint · l leaderboard · c chat · q quit"]
        C --> R["Daemon receiver · _listen_loop<br/>Renders live via print_lock while input continues"]
    end

    I -->|"client send_lock · send_json"| TCP["protocol.py · TCP (AF_INET / SOCK_STREAM)<br/>One full-duplex NDJSON connection per client"]
    TCP -->|"new connection"| A["Connect4Server · main acceptor<br/>accept() uses a 1 s timeout and checks shutdown_event"]
    A -->|"starts one daemon ClientWorker per connection"| W["Worker Threads #1, #2, … #N"]
    TCP -->|"client NDJSON · read_messages"| W
    W -->|"commands / disconnect"| S

    subgraph MM["MatchManager"]
        S["state_lock · clients, rooms, FIFO waiting_queue"]
        S -->|"PvP pairs two clients and releases state_lock"| P["Room #1 · room.lock<br/>Board, turn_queue deque, MoveHistory stack"]
        S -->|"More PvP pairs or immediate mode=ai room"| Q["Room #2 / PvAI · independent room.lock<br/>PvAI runs choose_computer_move; hints run unlocked on snapshot"]
        P -->|"release room.lock · game ends"| L["leaderboard_lock<br/>Leaderboard updates and scores.json writes"]
        Q -->|"release room.lock · game ends"| L
        S -->|"after disconnect cleanup"| B["Live events · each recipient's send_lock"]
        P -->|"after room update"| B
        Q -->|"after room update"| B
        L -->|"game-over events"| B
    end

    B -->|"send_json"| TCP
    TCP -->|"read_messages · match_start, board_update,<br/>hint, chat, leaderboard, game_over"| R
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
| Dicts | clients, rooms, leaderboard | look up a session or room by id, a player by name | O(1) average |

### Big-O note

Let R be rows, C columns (6 x 7 by default) and d the search depth.

- **Greedy computer opponent** (`Board.choose_computer_move`, Priye): for each column it
  drops a piece and checks for a win, then undoes it - first for its own win, then to block
  the opponent's, else it plays closest to the centre. Each win check walks the 4
  directions out from one cell, O(max(R, C)), so a move costs **O(C * max(R, C))** -
  O(n^2) with n = max(R, C). About 2 x 7 x 4 short walks per move: instant.
- **Minimax move hint** (`hint.suggest_best_move`, Max): a backtracking search - try a
  move, recurse on the opponent's best reply, undo, try the next - to depth d = 4, scoring
  each leaf by scanning every connect-4 window. Worst case **O(C^d * R * C)** time and
  **O(d)** extra space (the recursion stack; the board is changed in place and undone).
  Alpha-beta pruning with centre-first column ordering skips lines that cannot change the
  answer, cutting the work to roughly O(C^(d/2) * R * C). On 6 x 7 at d = 4 that is at most
  7^4 = 2401 leaf positions, and a hint returns in milliseconds. Immediate wins and blocks
  are found first by the greedy check without searching.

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
