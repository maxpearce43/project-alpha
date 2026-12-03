"""Binary search tree rankings and merge-sorted standings."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
from typing import Dict, Iterator, List, Optional, Tuple


def win_rate(stats: Dict[str, int]) -> float:
    """Return the fraction of games won, or 0.0 when no games were played."""
    wins = stats.get("wins", 0)
    total = wins + stats.get("losses", 0) + stats.get("draws", 0)
    return wins / total if total > 0 else 0.0


@dataclass
class BSTNode:
    """A player and its children in the leaderboard tree."""

    key: Tuple[int, int, int, str]
    name: str
    stats: Dict[str, int]
    left: Optional[BSTNode] = None
    right: Optional[BSTNode] = None


def _key_is_less(a: Tuple[int, int, int, str], b: Tuple[int, int, int, str]) -> bool:
    a_score, b_score = a[:3], b[:3]
    if a_score == b_score:
        # Earlier names go to the right so reverse in-order visits them first.
        return a[3] > b[3]
    return a_score < b_score


class LeaderboardBST:
    """Store players by wins, fewer losses, more draws, then alphabetical name.

    Insert, search, and delete take O(h) time for tree height h, typically
    O(log n) with well-distributed insertions and O(n) in a skewed tree.
    """

    def __init__(self) -> None:
        self._root: Optional[BSTNode] = None
        self._index: Dict[str, Tuple[int, int, int, str]] = {}

    def _locate(self, key: Tuple[int, int, int, str]) -> Tuple[Optional[BSTNode], Optional[BSTNode]]:
        """Return the parent and matching node, or the parent of an open slot."""
        parent, node = None, self._root
        while node is not None and node.key != key:
            parent = node
            node = node.left if _key_is_less(key, node.key) else node.right
        return parent, node

    def insert(self, name: str, wins: int, losses: int, draws: int) -> None:
        """Insert or replace a player's scores in O(h) time."""
        self.delete(name)
        key = (wins, -losses, draws, name)
        node = BSTNode(key, name, {"wins": wins, "losses": losses, "draws": draws})
        parent, _ = self._locate(key)
        if parent is None:
            self._root = node
        elif _key_is_less(key, parent.key):
            parent.left = node
        else:
            parent.right = node
        self._index[name] = key

    def delete(self, name: str) -> bool:
        """Remove a player in O(h) time and report whether it was found."""
        key = self._index.get(name)
        if key is None:
            return False
        parent, node = self._locate(key)
        assert node is not None

        if node.left is not None and node.right is not None:
            parent, successor = node, node.right
            while successor.left is not None:
                parent, successor = successor, successor.left
            node.key, node.name, node.stats = successor.key, successor.name, successor.stats
            node = successor

        child = node.left if node.left is not None else node.right
        if parent is None:
            self._root = child
        elif node is parent.left:
            parent.left = child
        else:
            parent.right = child
        del self._index[name]
        return True

    def search(self, name: str) -> Optional[Dict[str, int]]:
        """Find a player in O(h) time and return a copy of its scores."""
        key = self._index.get(name)
        if key is None:
            return None
        _, node = self._locate(key)
        assert node is not None
        return node.stats.copy()

    def _descending_nodes(self) -> Iterator[BSTNode]:
        """Yield nodes in reverse in-order using O(h) stack space."""
        stack: List[BSTNode] = []
        node = self._root
        while node is not None or stack:
            while node is not None:
                stack.append(node)
                node = node.right
            node = stack.pop()
            yield node
            node = node.left

    def top_n(self, n: int) -> List[Tuple[str, Dict[str, int]]]:
        """Return the best k players, visiting only O(h + k) nodes."""
        if n <= 0:
            return []
        return [(node.name, node.stats.copy())
                for node in islice(self._descending_nodes(), min(n, len(self)))]

    def all_desc(self) -> List[Tuple[str, Dict[str, int]]]:
        """Return every player in descending rank order in O(n) time."""
        return self.top_n(len(self))

    def rank_of(self, name: str) -> Optional[int]:
        """Return a player's 1-based rank, visiting O(h + rank) nodes if present."""
        if name in self._index:
            for rank, node in enumerate(self._descending_nodes(), start=1):
                if node.name == name:
                    return rank
        return None

    def __len__(self) -> int:
        """Return the number of distinct players in O(1) time."""
        return len(self._index)

    @classmethod
    def from_players(cls, players: Dict[str, Dict[str, int]]) -> "LeaderboardBST":
        """Build a tree from player scores, with a default of zero per count."""
        tree = cls()
        for name, stats in players.items():
            tree.insert(name, stats.get("wins", 0), stats.get("losses", 0), stats.get("draws", 0))
        return tree


def merge_sort_standings(
    entries: List[Tuple[str, Dict[str, int]]], sort_by: str = "wins"
) -> List[Tuple[str, Dict[str, int]]]:
    """Return copies ordered by wins or win rate using recursive merge sort.

    The sort guarantees O(n log n) time and uses O(n) auxiliary space.
    """
    if sort_by not in ("wins", "winrate"):
        raise ValueError("sort_by must be 'wins' or 'winrate'")

    def sort_key(entry: Tuple[str, Dict[str, int]]) -> Tuple[float, int, int, int, str]:
        name, stats = entry
        rate = win_rate(stats) if sort_by == "winrate" else 0.0
        return -rate, -stats.get("wins", 0), stats.get("losses", 0), -stats.get("draws", 0), name

    def merge_sort(items: List[Tuple[str, Dict[str, int]]]) -> List[Tuple[str, Dict[str, int]]]:
        if len(items) <= 1:
            return items
        mid = len(items) // 2
        left = merge_sort(items[:mid])
        right = merge_sort(items[mid:])
        merged = []
        i = j = 0
        while i < len(left) and j < len(right):
            if sort_key(left[i]) <= sort_key(right[j]):
                merged.append(left[i])
                i += 1
            else:
                merged.append(right[j])
                j += 1
        merged.extend(left[i:])
        merged.extend(right[j:])
        return merged

    return [(name, dict(stats)) for name, stats in merge_sort(entries)]
