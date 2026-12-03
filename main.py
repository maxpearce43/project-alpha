"""Connect 4 - Milestone 2 (Board and rules slice).

Run `python main.py --help` for options. Game/save-resume and high-score features
(other team slices) plug into the menu in `menu()`.
"""

import argparse
import json

from client import run_client

EMPTY = "-"
DIRECTIONS = [(0, 1), (1, 0), (1, 1), (-1, 1)]  # horizontal, vertical, two diagonals


class MoveHistory:
    """A stack that stores the moves made during a game."""

    def __init__(self):
        self.moves = []

    def push(self, move):
        self.moves.append(move)

    def pop(self):
        if len(self.moves) == 0:
            return None
        return self.moves.pop()

    def is_empty(self):
        return len(self.moves) == 0

    def display_history(self):
        if self.is_empty():
            print("No moves have been made yet.")
            return

        for number, move in enumerate(self.moves, start=1):
            row, col, piece = move
            print(f"Move {number}: Player {piece}, "
                  f"Row {row + 1}, Column {col + 1}")
            
class Board:
    """A Connect-N board: grid state plus the rules for dropping pieces and winning."""

    def __init__(self, rows=6, cols=7, connect_n=4):
        self.rows = rows
        self.cols = cols
        self.connect_n = connect_n
        self.grid = [[EMPTY] * cols for _ in range(rows)]
        self.history = MoveHistory()

    def drop_piece(self, col, piece):
        """Drop `piece` into column `col` (0-based). Return the row used, or None if full/invalid."""
        if col < 0 or col >= self.cols:
            return None
        for row in range(self.rows - 1, -1, -1):
            if self.grid[row][col] == EMPTY:
                self.grid[row][col] = piece
                self.history.push((row, col, piece))
                return row
        return None
    def undo_move(self):
        move = self.history.pop()

        if move is None:
            return False

        row, col, piece = move
        self.grid[row][col] = EMPTY

        return True

    def find_winning_move(self, piece):
        """Return a column that lets the given piece win immediately."""
        for col in range(self.cols):
            row = self.drop_piece(col, piece)

            if row is not None:
                if self.check_winner(row, col):
                    self.undo_move()
                    return col

                self.undo_move()

        return None
    def choose_computer_move(self, computer_piece, opponent_piece):
        """Choose a move using a greedy strategy."""

        winning_move = self.find_winning_move(computer_piece)
        if winning_move is not None:
            return winning_move

        blocking_move = self.find_winning_move(opponent_piece)
        if blocking_move is not None:
            return blocking_move

        center = self.cols // 2
        available_columns = [
            col for col in range(self.cols)
            if self.grid[0][col] == EMPTY
        ]

        if not available_columns:
            return None

        return min(available_columns, key=lambda col: abs(col - center))

    def is_full(self):
        return all(cell != EMPTY for cell in self.grid[0])

    def count_direction(self, row, col, d_row, d_col, piece):
        """Recursively count consecutive `piece` cells starting at (row, col) going (d_row, d_col)."""
        if not (0 <= row < self.rows and 0 <= col < self.cols):
            return 0  # base case: off the board
        if self.grid[row][col] != piece:
            return 0  # base case: run ended
        return 1 + self.count_direction(row + d_row, col + d_col, d_row, d_col, piece)

    def check_winner(self, row, col):
        """True if the piece at (row, col) is part of a line of `connect_n` or more."""
        piece = self.grid[row][col]
        if piece == EMPTY:
            return False
        for d_row, d_col in DIRECTIONS:
            # count the piece itself once, then each side of it
            forward = self.count_direction(row + d_row, col + d_col, d_row, d_col, piece)
            backward = self.count_direction(row - d_row, col - d_col, -d_row, -d_col, piece)
            if 1 + forward + backward >= self.connect_n:
                return True
        return False

    def __str__(self):
        header = " ".join(str(c + 1) for c in range(self.cols))
        return header + "\n" + "\n".join(" ".join(row) for row in self.grid)

    def to_dict(self):
        return {
            "rows": self.rows,
            "cols": self.cols,
            "connect_n": self.connect_n,
            "grid": self.grid,
        }

    @classmethod
    def from_dict(cls, data):
        board = cls(data["rows"], data["cols"], data["connect_n"])
        board.grid = [list(row) for row in data["grid"]]
        return board

    def save(self, path):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)

    @classmethod
    def load(cls, path):
        """Load a board from JSON. Return None if the file is missing or invalid."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                return cls.from_dict(json.load(f))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    

class Leaderboard:
    """stores each player's win losses and draws"""
    def __init__(self, players=None):
        if players == None:
            players = {}
        self.players = players

    
    def record_result(self, name, result):
        if name not in self.players:
            self.players[name] = {
                "wins": 0, 
                "losses":0, 
                "draws":0
                }

            
        if result == "win":
            self.players[name]["wins"] += 1
        elif result == "loss":
            self.players[name]["losses"] += 1
        elif result == "draw":
            self.players[name]["draws"] += 1


    def top(self, n):
        sorted_players = list(self.players.items())
        for i in range(len(sorted_players)):
            for j in range(i+1, len(sorted_players)):
                if sorted_players[j][1]["wins"] > sorted_players[i][1]["wins"]:
                    sorted_players[i], sorted_players[j] = sorted_players[j], sorted_players[i]
                    
                    
                    
        return sorted_players[:n]

    def save(self, filename):
        with open(filename, "w") as file:
            json.dump(self.players, file, indent=3)

   

    @classmethod
    def load(cls, filename):
        try:
            with open(filename, "r") as file:
                players = json.load(file)
            return cls(players)
        except (FileNotFoundError, json.JSONDecodeError):
            return cls()

    

def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Connect 4 (configurable board size).")
    parser.add_argument("--rows", type=int, default=6, help="board rows (default 6)")
    parser.add_argument("--cols", type=int, default=7, help="board columns (default 7)")
    parser.add_argument("--connect", type=int, default=4,
                        help="pieces in a row needed to win (default 4)")
    parser.add_argument( "--scores-file", default="scores.json", help="file used to save leaderboard scores")
    parser.add_argument("--difficulty", choices=["easy", "medium", "hard"], default="easy", help="computer difficulty")
    parser.add_argument("--board-file", default="board.json",
                        help="file used by 'Save/Load board' (default board.json)")
    args = parser.parse_args(argv)
    if args.rows < 2 or args.cols < 2:
        parser.error("--rows and --cols must be at least 2")
    if args.connect < 2 or args.connect > max(args.rows, args.cols):
        parser.error("--connect must be between 2 and max(rows, cols)")
    return args
    


def ask_column(board, player):
    """Prompt until a valid column (1-N) is entered. Returns 0-based column, or None for 'q'/'s'."""
    while True:
        text = input(f"Player {player}, column (1-{board.cols}), 's' save, 'q' menu: ").strip().lower()
        if text in ("q", "s"):
            return text
        if text.isdigit() and 1 <= int(text) <= board.cols:
            return int(text) - 1
        print(f"Enter a number from 1 to {board.cols}.")


def play(board, board_file, leaderboard, scores_file, player="X", vs_computer=False):
    """Run one game loop on `board`. Returns when the game ends or the player leaves."""
    while True:
        print()
        print(board)
        choice = ask_column(board, player)
        if choice == "q":
            return
        if choice == "s":
            board.save(board_file)
            print(f"Board saved to {board_file}.")
            continue
        row = board.drop_piece(choice, player)
        if row is None:
            print("That column is full.")
            continue
        if board.check_winner(row, choice):
            print()
            print(board)
            print(f"Player {player} wins!")

            winner = player
            loser = "O" if player == "X" else "X"

            leaderboard.record_result(winner, "win")
            leaderboard.record_result(loser, "loss")

            leaderboard.save(scores_file)
            return
        if board.is_full():
            print()
            print(board)
            print("It's a draw.")
            leaderboard.record_result("X", "draw")
            leaderboard.record_result("O", "draw")
            leaderboard.save(scores_file)
            return
        
        if vs_computer:
            computer_move = board.choose_computer_move("O", "X")

            if computer_move is None:
                continue

            print(f"Computer chooses column {computer_move + 1}.")

            row = board.drop_piece(computer_move, "O")

            if board.check_winner(row, computer_move):
                print()
                print(board)
                print("Computer wins!")

                leaderboard.record_result("Computer", "win")
                leaderboard.record_result("Player", "loss")
                leaderboard.save(scores_file)
                return

            if board.is_full():
                print()
                print(board)
                print("It's a draw.")
                leaderboard.record_result("Player", "draw")
                leaderboard.record_result("Computer", "draw")
                leaderboard.save(scores_file)
                return
        else:
            player = "O" if player == "X" else "X"



def menu(args):
    leaderboard = Leaderboard.load(args.scores_file)
    
    while True:
        print("\n=== CONNECT 4 ===")
        print("1. New game (2 players)")
        print("2. Load board from file")
        print("3. High scores")
        print("4. Play against computer")
        print("5. Play online (multiplayer)")
        print("6. Quit")

        choice = input("> ").strip()
        if choice == "1":
            play(Board(args.rows, args.cols, args.connect),
                args.board_file, leaderboard, args.scores_file)
        elif choice == "2":
            board = Board.load(args.board_file)
            if board is None:
                print(f"No valid board in {args.board_file}.")
            else:
                play(board, args.board_file, leaderboard, args.scores_file)
        elif choice == "3":
            scores = leaderboard.top(10)
            for name, stats in scores:
                print(f"{name}: {stats['wins']} wins, {stats['losses']} losses, {stats['draws']} draws")
        elif choice == "4":
            print("Starting computer game...")
            play(
                Board(args.rows, args.cols, args.connect),
                args.board_file, leaderboard, args.scores_file,
                vs_computer=True        
    )
        elif choice == "5":
            play_online()
        elif choice == "6":
            return
        else:
            print("Choose 1, 2, 3, 4, 5 or 6")


def play_online():
    """Ask for server details, then hand over to the network client (client.py)."""
    host = input("Server host [127.0.0.1]: ").strip() or "127.0.0.1"
    port_text = input("Server port [5000]: ").strip() or "5000"
    if not port_text.isdigit():
        print("Port must be a number.")
        return
    name = input("Your name [Player]: ").strip() or "Player"
    mode = input("Mode - pvp or ai [pvp]: ").strip().lower() or "pvp"
    if mode not in ("pvp", "ai"):
        print("Mode must be 'pvp' or 'ai'.")
        return
    run_client(host, int(port_text), name, mode)


def main():
    menu(parse_args())


if __name__ == "__main__":
    main()
