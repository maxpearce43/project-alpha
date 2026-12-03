"""Unit tests for the leaderboard tree and standings sort."""

from __future__ import annotations

import random
import unittest
from copy import deepcopy
from fractions import Fraction

from rankings import LeaderboardBST, merge_sort_standings, win_rate


def stats(wins: int, losses: int = 0, draws: int = 0) -> dict[str, int]:
    return {"wins": wins, "losses": losses, "draws": draws}


class WinRateTests(unittest.TestCase):
    def test_zero_games(self):
        self.assertEqual(win_rate(stats(0)), 0.0)
        self.assertEqual(win_rate({}), 0.0)

    def test_counts_wins_losses_and_draws(self):
        self.assertEqual(win_rate(stats(3, 2, 1)), 0.5)
        self.assertEqual(win_rate({"wins": 2, "draws": 6}), 0.25)


class LeaderboardBSTTests(unittest.TestCase):
    def setUp(self):
        self.tree = LeaderboardBST()

    def test_empty_tree(self):
        self.assertEqual(len(self.tree), 0)
        self.assertIsNone(self.tree.search("Alice"))
        self.assertFalse(self.tree.delete("Alice"))
        self.assertIsNone(self.tree.rank_of("Alice"))
        self.assertEqual(self.tree.top_n(3), [])
        self.assertEqual(self.tree.all_desc(), [])

    def test_insert_and_search(self):
        self.tree.insert("Alice", 4, 2, 1)
        self.tree.insert("Bob", 1, 3, 2)
        self.assertEqual(len(self.tree), 2)
        self.assertEqual(self.tree.search("Alice"), stats(4, 2, 1))
        self.assertEqual(self.tree.search("Bob"), stats(1, 3, 2))
        self.assertIsNone(self.tree.search("Carol"))

    def test_update_replaces_old_node_and_changes_rank(self):
        for name, wins in (("Bob", 4), ("Alice", 2), ("Carol", 6)):
            self.tree.insert(name, wins, 0, 0)
        self.assertEqual(self.tree.rank_of("Bob"), 2)

        self.tree.insert("Bob", 7, 2, 1)
        self.tree.insert("Bob", 7, 2, 1)

        self.assertEqual(len(self.tree), 3)
        self.assertEqual(self.tree.rank_of("Bob"), 1)
        self.assertEqual(self.tree.search("Bob"), stats(7, 2, 1))
        self.assertEqual(self.tree.all_desc(), [
            ("Bob", stats(7, 2, 1)), ("Carol", stats(6)), ("Alice", stats(2)),
        ])

    def test_top_n_and_rank_use_wins_losses_draws_and_name(self):
        self.tree.insert("Zoe", 4, 2, 0)
        self.tree.insert("Bob", 5, 1, 2)
        self.tree.insert("Carol", 5, 1, 1)
        self.tree.insert("Alice", 5, 1, 2)
        self.tree.insert("Dan", 5, 2, 3)
        expected = [
            ("Alice", stats(5, 1, 2)), ("Bob", stats(5, 1, 2)),
            ("Carol", stats(5, 1, 1)), ("Dan", stats(5, 2, 3)),
            ("Zoe", stats(4, 2)),
        ]

        self.assertEqual(self.tree.all_desc(), expected)
        for n in (-3, 0, 1, 2, 5, 10):
            with self.subTest(n=n):
                self.assertEqual(self.tree.top_n(n), expected[:max(0, n)])
        for rank, (name, _) in enumerate(expected, start=1):
            with self.subTest(name=name):
                self.assertEqual(self.tree.rank_of(name), rank)
        self.assertIsNone(self.tree.rank_of("Missing"))

    def test_returned_stats_do_not_alias_tree(self):
        self.tree.insert("Alice", 4, 2, 1)
        self.tree.search("Alice")["wins"] = 99
        self.tree.top_n(1)[0][1]["losses"] = 99
        self.tree.all_desc()[0][1]["draws"] = 99
        self.assertEqual(self.tree.search("Alice"), stats(4, 2, 1))

    def test_delete_leaf(self):
        self.tree.insert("Root", 5, 0, 0)
        self.tree.insert("Leaf", 3, 0, 0)

        self.assertTrue(self.tree.delete("Leaf"))
        self.assertFalse(self.tree.delete("Leaf"))
        self.assertIsNone(self.tree.search("Leaf"))
        self.assertIsNone(self.tree.rank_of("Leaf"))
        self.assertEqual(len(self.tree), 1)
        self.assertEqual(self.tree.all_desc(), [("Root", stats(5))])

    def test_delete_node_with_one_child(self):
        for child_wins in (3, 7):
            with self.subTest(child_wins=child_wins):
                tree = LeaderboardBST.from_players({
                    "Root": stats(10), "Parent": stats(5), "Child": stats(child_wins),
                })
                self.assertTrue(tree.delete("Parent"))
                self.assertIsNone(tree.search("Parent"))
                self.assertEqual(len(tree), 2)
                self.assertEqual(tree.all_desc(), [
                    ("Root", stats(10)), ("Child", stats(child_wins)),
                ])

    def test_delete_two_child_node_preserves_successor_right_child(self):
        tree = LeaderboardBST.from_players({
            "Root": stats(10), "Target": stats(5), "Low": stats(2),
            "High": stats(9), "Successor": stats(7), "Child": stats(8),
        })

        self.assertTrue(tree.delete("Target"))
        self.assertIsNone(tree.search("Target"))
        self.assertEqual(tree.search("Successor"), stats(7))
        self.assertEqual(tree.search("Child"), stats(8))
        self.assertEqual(len(tree), 5)
        self.assertEqual([name for name, _ in tree.all_desc()], [
            "Root", "High", "Child", "Successor", "Low",
        ])
        self.assertTrue(tree.delete("Successor"))
        self.assertEqual(tree.rank_of("Low"), 4)

    def test_delete_root(self):
        self.tree.insert("Root", 5, 0, 0)
        self.tree.insert("Left", 3, 0, 0)
        self.tree.insert("Right", 7, 0, 0)

        self.assertTrue(self.tree.delete("Root"))
        self.assertEqual(self.tree.all_desc(), [("Right", stats(7)), ("Left", stats(3))])
        self.assertTrue(self.tree.delete("Right"))
        self.assertEqual(self.tree.all_desc(), [("Left", stats(3))])
        self.assertTrue(self.tree.delete("Left"))
        self.assertEqual(len(self.tree), 0)
        self.assertEqual(self.tree.all_desc(), [])

    def test_from_players_copies_stats_and_defaults_missing_counts(self):
        players = {"Bob": stats(2, 3, 1), "Alice": {"wins": 4}}
        self.assertEqual(len(LeaderboardBST.from_players({})), 0)
        tree = LeaderboardBST.from_players(players)
        players["Bob"]["wins"] = 10

        self.assertEqual(tree.all_desc(), [("Alice", stats(4)), ("Bob", stats(2, 3, 1))])
        self.assertEqual(len(tree), 2)

    def test_skewed_tree_supports_deep_operations(self):
        tree = LeaderboardBST.from_players({str(n): stats(n) for n in range(1100)})

        self.assertEqual(tree.search("1099"), stats(1099))
        self.assertEqual(tree.top_n(1), [("1099", stats(1099))])
        self.assertEqual(tree.rank_of("0"), 1100)
        self.assertTrue(tree.delete("1098"))
        self.assertEqual(tree.top_n(2), [("1099", stats(1099)), ("1097", stats(1097))])


class MergeSortStandingsTests(unittest.TestCase):
    def setUp(self):
        self.entries = [
            ("Zed", stats(6, 4, 2)), ("Drew", stats(4, 1, 3)),
            ("Fay", stats(1)), ("Cal", stats(4, 2, 2)), ("New", stats(0)),
            ("Bea", stats(4)), ("Dev", stats(4, 1, 4)), ("Amy", stats(4, 1, 3)),
        ]

    def test_sort_by_wins(self):
        result = merge_sort_standings(self.entries)
        self.assertEqual([name for name, _ in result], [
            "Zed", "Bea", "Dev", "Amy", "Drew", "Cal", "Fay", "New",
        ])

    def test_sort_by_winrate(self):
        result = merge_sort_standings(self.entries, "winrate")
        self.assertEqual([name for name, _ in result], [
            "Bea", "Fay", "Zed", "Amy", "Drew", "Cal", "Dev", "New",
        ])

    def test_empty_returns_new_list(self):
        entries = []
        result = merge_sort_standings(entries)
        self.assertEqual(result, [])
        self.assertIsNot(result, entries)

    def test_single_item_returns_copy(self):
        entries = [("Alice", stats(3, 2, 1))]
        result = merge_sort_standings(entries)
        self.assertEqual(result, entries)
        self.assertIsNot(result, entries)
        result[0][1]["wins"] = 99
        self.assertEqual(entries, [("Alice", stats(3, 2, 1))])

    def test_exact_ties_preserve_input_order(self):
        entries = [("Bob", stats(3)), ("Alice", stats(2)), ("Bob", stats(3))]
        entries[0][1]["marker"] = 1
        entries[2][1]["marker"] = 2
        for sort_by in ("wins", "winrate"):
            with self.subTest(sort_by=sort_by):
                self.assertEqual(merge_sort_standings(entries, sort_by), [
                    entries[0], entries[2], entries[1],
                ])

    def test_invalid_sort_raises_even_for_empty_input(self):
        with self.assertRaises(ValueError):
            merge_sort_standings([], "losses")

    def test_large_unsorted_inputs_match_reference_without_mutation(self):
        rng = random.Random(42)
        entries = [(f"Player {n:03}", stats(rng.randrange(8), rng.randrange(6), rng.randrange(4)))
                   for n in range(257)]
        rng.shuffle(entries)
        original = deepcopy(entries)

        def by_wins(entry):
            name, counts = entry
            return -counts["wins"], counts["losses"], -counts["draws"], name

        def by_winrate(entry):
            _, counts = entry
            return (-Fraction(counts["wins"], sum(counts.values()) or 1), *by_wins(entry))

        for sort_by, key in (("wins", by_wins), ("winrate", by_winrate)):
            with self.subTest(sort_by=sort_by):
                result = merge_sort_standings(entries, sort_by)
                self.assertEqual(result, sorted(original, key=key))
                self.assertEqual(entries, original)
                original_stats = dict(entries)
                for name, counts in result:
                    self.assertIsNot(counts, original_stats[name])


if __name__ == "__main__":
    unittest.main()
