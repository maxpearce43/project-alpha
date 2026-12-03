"""Optional local game menu with AI difficulty, BST scores, and online setup."""

import sys

from ai_levels import VALID_DIFFICULTIES, choose_ai_move
from client import run_client
from main import Board, Leaderboard, parse_args, play
from rankings import LeaderboardBST


class ComputerBoard(Board):
    """Use the selected opponent strategy in the shared local game loop."""

    def __init__(self, rows=6, cols=7, connect_n=4, *, difficulty="medium"):
        super().__init__(rows, cols, connect_n)
        self.difficulty = difficulty

    def choose_computer_move(self, computer_piece, opponent_piece):
        if self.difficulty == "medium":
            return super().choose_computer_move(computer_piece, opponent_piece)
        return choose_ai_move(self, computer_piece, opponent_piece, difficulty=self.difficulty)


class ComputerLeaderboard(Leaderboard):
    """Record computer games under the same names for either finishing move."""

    def record_result(self, name, result):
        score_name = {"X": "Player", "O": "Computer"}.get(name, name)
        super().record_result(score_name, result)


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
            board = Board(args.rows, args.cols, args.connect)
            play(board, args.board_file, leaderboard, args.scores_file)
        elif choice == "2":
            board = Board.load(args.board_file)
            if board is None:
                print(f"No valid board in {args.board_file}.")
            else:
                play(board, args.board_file, leaderboard, args.scores_file)
        elif choice == "3":
            for name, stats in LeaderboardBST.from_players(leaderboard.players).top_n(10):
                print(f"{name}: {stats['wins']} wins, {stats['losses']} losses, {stats['draws']} draws")
        elif choice == "4":
            print("Starting computer game...")
            board = ComputerBoard(args.rows, args.cols, args.connect, difficulty=args.difficulty)
            scores = ComputerLeaderboard(leaderboard.players)
            play(board, args.board_file, scores, args.scores_file, vs_computer=True)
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
    mode = input("Mode - pvp, ai, or spectate [pvp]: ").strip().lower() or "pvp"
    if mode not in ("pvp", "ai", "spectate"):
        print("Mode must be 'pvp', 'ai', or 'spectate'.")
        return

    difficulty, room_id = "medium", None
    if mode == "ai":
        difficulty = input("Difficulty - easy, medium, or hard [medium]: ").strip().lower() or "medium"
        if difficulty not in VALID_DIFFICULTIES:
            print("Difficulty must be 'easy', 'medium', or 'hard'.")
            return
    elif mode == "spectate":
        room_text = input("Room ID [list live rooms]: ").strip()
        if room_text:
            if not room_text.isdecimal() or int(room_text) <= 0:
                print("Room ID must be a positive integer.")
                return
            room_id = int(room_text)
    run_client(host, int(port_text), name, mode, difficulty=difficulty, room_id=room_id)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    menu(parse_args(["--difficulty", "medium", *args]))


if __name__ == "__main__":
    main()
