"""THE route solver: the cheapest open path from a start through every stop, with some stops fixed to a slot.

Pure: a distance matrix in, a path of matrix indices out. No database, no provider, no Flask. The route service
(`RouteOptimizationService`) builds the matrix and calls `solve`; nothing else sequences stops.

A matrix is `{(i, j): {"distance_km": .., "duration_minutes": ..}}` over indices 0..n-1 and may be asymmetric (one-way
streets: i->j is not j->i). The path starts at `start` and never returns to it. `pins` fix a node to a slot among the
DELIVERY nodes (start excluded): slot 0 is the first stop after the start.

- Up to `exact_max` deliveries the answer is exact (`exact`): a Held-Karp dynamic programme in which a pinned slot can
  only be filled by its node. Pins are constraints of the search, not stops spliced in afterwards, so the stops after
  a pinned first stop are sequenced from that stop, not from the start (route audit 2026-12-12, B10), and a pin in
  the middle costs what it really costs.
- Above it (`heuristic`): nearest-neighbour seeds (the plain one, restarts whose first free stop is the 2nd and
  3rd nearest, and seeded random ones), each improved by Or-opt (move a run of 1-3 stops, direction kept), 2-opt
  (reverse a run) and swaps, never moving a pinned slot; the cheapest result wins.

Deterministic: equal inputs give equal paths (ties go to the lower index / the earlier candidate).
"""

from __future__ import annotations

import random
from functools import partial
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

Matrix = Mapping[Tuple[int, int], Mapping[str, float]]
Table = List[List[float]]

# Seeds of the heuristic: the first free stop is the k-th nearest to the start, for k in this range ...
HEURISTIC_RESTARTS = 3
# ... and up to this many more that each time take one of the RANDOM_PICK nearest at random, from a fixed seed (so a
# solve is still deterministic). On asymmetric test matrices of 13 stops, 20 of them reach the optimum in nearly
# every case. A seed's local search grows with the cube of the stop count, so above RANDOM_RESTARTS_FULL_UP_TO stops
# there are fewer (40 stops: 2), which keeps a 40-stop solve under a second on a dev Mac even with a pin mid-route.
RANDOM_RESTARTS = 20
RANDOM_RESTARTS_FULL_UP_TO = 20
RANDOM_PICK = 3
# The most work one heuristic solve does, over all its seeds, in priced moves: one O(1) move counts 1, one move over
# the free stops of a route pinned mid-way (`FreeChain`, ~6x slower) counts CHAIN_MOVE_WEIGHT. ~1.3 s on a dev Mac
# either way. Routes up to ~50 stops never reach it; a longer one stops improving there (seeds after the first are
# dropped first), which bounds a solve on any machine without making it depend on the machine's speed.
MOVE_EVALUATION_BUDGET = 6_000_000
CHAIN_MOVE_WEIGHT = 6
RANDOM_SEED = 0
# Or-opt moves runs of up to this many consecutive stops.
OR_OPT_MAX_RUN = 3
# Local-search passes per seed; each pass applies the single best improving move.
MAX_PASSES = 200
_EPS = 1e-9


def node_count(matrix: Matrix) -> int:
    return max(i for i, _ in matrix.keys()) + 1 if matrix else 0


def cost_table(matrix: Matrix, n: int, weight: str) -> Table:
    """The matrix as rows of `weight`, read once per solve (a dict lookup per step is the solver's hot spot). A cell
    the matrix lacks (a partial fetch may leave out the column back to the start, which no open path uses) is
    infinite, so no path is ever priced on it."""
    inf = float("inf")
    rows: Table = []
    for i in range(n):
        row = []
        for j in range(n):
            cell = matrix.get((i, j)) if i != j else None
            row.append(0.0 if i == j else (inf if cell is None else float(cell[weight])))
        rows.append(row)
    return rows


def path_cost(cost: Table, path: Sequence[int]) -> float:
    return sum(cost[path[k]][path[k + 1]] for k in range(len(path) - 1))


def effective_slots(n: int, start: int, pins: Optional[Mapping[int, int]]) -> Dict[int, int]:
    """Each pinned node's slot as the solve will honour it: pins on the start or outside the matrix are ignored;
    a slot beyond the end, or one two pins share, resolves as splicing the pins into the free stops in slot order
    would (lowest slot first, then lowest node; a later pin on a taken slot takes it and pushes the earlier one a
    slot back; a slot past the end goes last)."""
    valid = sorted(
        ((int(slot), int(node)) for node, slot in (pins or {}).items() if int(node) != start and 0 <= int(node) < n),
        key=lambda pair: (pair[0], pair[1]),
    )
    free = (n - 1) - len(valid)
    sequence: List[Optional[int]] = [None] * max(free, 0)
    for slot, node in valid:
        sequence.insert(max(0, min(slot, len(sequence))), node)
    return {node: index for index, node in enumerate(sequence) if node is not None}


def solve(
    matrix: Matrix,
    *,
    pins: Optional[Mapping[int, int]] = None,
    start: int = 0,
    weight: str = "duration_minutes",
    exact_max: int,
) -> List[int]:
    """The cheapest path from `start` through every node, each pinned node at its slot (see the module docstring)."""
    n = node_count(matrix)
    if n <= 1:
        return [start] if n == 1 else []
    cost = cost_table(matrix, n, weight)
    fixed = effective_slots(n, start, pins)
    if n - 1 <= exact_max:
        return exact(cost, start=start, fixed=fixed)
    return heuristic(cost, start=start, fixed=fixed)


# ----- exact ------------------------------------------------------------------------------------------------------


def exact(cost: Table, *, start: int = 0, fixed: Optional[Mapping[int, int]] = None) -> List[int]:
    """Held-Karp over the delivery nodes with fixed slots.

    `dp[mask][v]`: the cheapest path from `start` through exactly the nodes in `mask`, ending at `v`. The slot a node
    takes is the number of nodes already visited, so a node pinned to slot s is only ever appended to a mask of s
    nodes, and at that slot only it may be appended. Masks grow in numeric order, so every predecessor is final
    before it is extended."""
    n = len(cost)
    others = [v for v in range(n) if v != start]
    m = len(others)
    if m == 0:
        return [start]
    fixed = dict(fixed or {})
    bit = {v: k for k, v in enumerate(others)}
    pinned_at = {slot: node for node, slot in fixed.items()}
    free_bits = [bit[v] for v in others if v not in fixed]

    inf = float("inf")
    size = 1 << m
    dp = [None] * size  # type: List[Optional[List[float]]]
    parent = [None] * size  # type: List[Optional[List[int]]]

    def allowed(slot: int) -> List[int]:
        return [bit[pinned_at[slot]]] if slot in pinned_at else free_bits

    for b in allowed(0):
        mask = 1 << b
        row = [inf] * m
        row[b] = cost[start][others[b]]
        dp[mask], parent[mask] = row, [-1] * m

    popcount = [0] * size
    for mask in range(1, size):
        popcount[mask] = popcount[mask >> 1] + (mask & 1)

    for mask in range(1, size):
        row = dp[mask]
        if row is None:
            continue
        candidates = [b for b in allowed(popcount[mask]) if not (mask >> b) & 1]
        if not candidates:
            continue
        for u in range(m):
            base = row[u]
            if base == inf:
                continue
            from_row = cost[others[u]]
            for b in candidates:
                nxt = mask | (1 << b)
                target = dp[nxt]
                if target is None:
                    target = dp[nxt] = [inf] * m
                    parent[nxt] = [-1] * m
                value = base + from_row[others[b]]
                if value < target[b] - _EPS:
                    target[b] = value
                    parent[nxt][b] = u

    full = size - 1
    row = dp[full]
    if row is None:  # unreachable for consistent pins; fall back rather than fail a route
        return heuristic(cost, start=start, fixed=fixed)
    end = min(range(m), key=lambda b: (row[b], b))
    reversed_path: List[int] = []
    mask, b = full, end
    while b != -1:
        reversed_path.append(others[b])
        previous = parent[mask][b]
        mask ^= 1 << b
        b = previous
    return [start] + reversed_path[::-1]


# ----- heuristic --------------------------------------------------------------------------------------------------


def heuristic(cost: Table, *, start: int = 0, fixed: Optional[Mapping[int, int]] = None) -> List[int]:
    """Nearest-neighbour seeds, each improved by `improve`; the cheapest wins (the first on a tie)."""
    n = len(cost)
    if n <= 1:
        return [start] if n == 1 else []
    fixed = dict(fixed or {})
    frozen = {slot + 1 for slot in fixed.values()}
    rng = random.Random(RANDOM_SEED)
    seeds = [_nearest_neighbour(cost, start, fixed, first_rank=rank) for rank in range(HEURISTIC_RESTARTS)]
    seeds += [_nearest_neighbour(cost, start, fixed, rng=rng) for _ in range(random_restarts(n - 1))]
    best: Optional[List[int]] = None
    best_cost = float("inf")
    budget = [MOVE_EVALUATION_BUDGET]
    for seed in seeds:
        if seed is None:
            continue
        if best is not None and budget[0] <= 0:
            break
        improved = improve(cost, seed, frozen=frozen, budget=budget)
        value = path_cost(cost, improved)
        if value < best_cost - _EPS:
            best, best_cost = improved, value
    return best


def random_restarts(stops: int) -> int:
    """How many random seeds a heuristic solve of `stops` stops tries (see RANDOM_RESTARTS)."""
    scale = (RANDOM_RESTARTS_FULL_UP_TO / max(stops, 1)) ** 3
    return max(2, min(RANDOM_RESTARTS, int(RANDOM_RESTARTS * scale)))


def _nearest_neighbour(
    cost: Table,
    start: int,
    fixed: Mapping[int, int],
    *,
    first_rank: int = 0,
    rng: Optional[random.Random] = None,
) -> Optional[List[int]]:
    """Fill slot after slot: a pinned slot takes its node, any other the nearest free node. The first free choice
    takes the `first_rank`-th nearest instead (a restart; None when there is no such node). With `rng`, every free
    choice is one of the RANDOM_PICK nearest at random."""
    n = len(cost)
    pinned_at = {slot: node for node, slot in fixed.items()}
    free = sorted(v for v in range(n) if v != start and v not in fixed)
    path, current, ranked = [start], start, False
    for slot in range(n - 1):
        if slot in pinned_at:
            nxt = pinned_at[slot]
        else:
            order = sorted(free, key=lambda v: (cost[current][v], v))
            if rng is not None:
                nxt = rng.choice(order[:RANDOM_PICK])
            elif not ranked:
                ranked = True
                if first_rank >= len(order):
                    return None
                nxt = order[first_rank]
            else:
                nxt = order[0]
            free.remove(nxt)
        path.append(nxt)
        current = nxt
    return path


def improve(
    cost: Table, path: Sequence[int], *, frozen: Optional[set] = None, budget: Optional[List[int]] = None
) -> List[int]:
    """Best-improvement local search: each pass applies the single cheapest move among Or-opt, 2-opt and swap, until
    none improves. `frozen` are indices into `path` (0, the start, always is) whose node never moves.

    Pins that only fix the head leave a free tail, where every move is priced in O(1) (`_best_move`). A pin further
    down splits the free stops; the moves then run over the free stops alone (`FreeChain`), so a free stop can move
    past a pinned one, priced in O(pins).

    `budget`: a one-item list of move evaluations left, shared by the caller's seeds; a pass is the last once it is
    spent. Counting evaluations rather than seconds keeps a solve deterministic and bounds it on any machine."""
    path = list(path)
    frozen = set(frozen or ()) | {0}
    chain = None if frozen == set(range(max(frozen) + 1)) else FreeChain(cost, path, frozen)
    for _ in range(MAX_PASSES):
        if budget is not None and budget[0] <= 0:
            break
        if chain is None:
            moved, evaluated = _best_move(cost, path, frozen)
            if moved is not None:
                path = moved
        else:
            moved, evaluated = chain.apply_best_move()
            evaluated *= CHAIN_MOVE_WEIGHT
        if budget is not None:
            budget[0] -= evaluated
        if not moved:
            break
    return path if chain is None else chain.path()


class FreeChain:
    """A path seen as its free stops L[0..m-1] in the free positions, between fixed nodes (the start and the pins).

    The path's cost is a constant (edges between two fixed nodes) plus, for each free index k, the edge from a fixed
    node just before its position and the edge to a fixed node just after it (`_ends`, only at the few indices next
    to a fixed node: `touching`), plus the edge L[k] -> L[k+1] wherever their positions are adjacent (a "plain"
    link; `gapped` are the links with fixed nodes between them).

    A move rearranges L[a..b] as a few blocks, each a run of the current L placed at new indices, forwards or
    reversed. It is priced from prefix sums over the current L (every link forwards, every link backwards, the plain
    links, the end edges) plus a correction at each touching index and gapped link inside the range: O(pins) per
    move, so a pass is O(m^2) with or without pins."""

    def __init__(self, cost: Table, path: List[int], frozen: set):
        self.cost = cost
        self.base = list(path)
        n = len(path)
        self.slots = [t for t in range(1, n) if t not in frozen]
        self.free = [path[t] for t in self.slots]
        m = len(self.slots)
        self.left: List[Optional[int]] = []
        self.right: List[Optional[int]] = []
        for slot in self.slots:
            self.left.append(path[slot - 1] if slot - 1 in frozen else None)
            self.right.append(path[slot + 1] if slot + 1 < n and slot + 1 in frozen else None)
        self.plain = [self.slots[k + 1] == self.slots[k] + 1 for k in range(m - 1)]
        self.touching = [k for k in range(m) if self.left[k] is not None or self.right[k] is not None]
        self.gapped = [k for k in range(m - 1) if not self.plain[k]]

    def path(self) -> List[int]:
        out = list(self.base)
        for slot, node in zip(self.slots, self.free):
            out[slot] = node
        return out

    def _ends(self, k: int, node: int) -> float:
        value = 0.0
        if self.left[k] is not None:
            value += self.cost[self.left[k]][node]
        if self.right[k] is not None:
            value += self.cost[node][self.right[k]]
        return value

    def _prefixes(self) -> None:
        cost, L, m = self.cost, self.free, len(self.free)
        forward, backward, plain, ends = [0.0] * m, [0.0] * m, [0.0] * m, [0.0] * (m + 1)
        for k in range(1, m):
            step = cost[L[k - 1]][L[k]]
            forward[k] = forward[k - 1] + step
            backward[k] = backward[k - 1] + cost[L[k]][L[k - 1]]
            plain[k] = plain[k - 1] + (step if self.plain[k - 1] else 0.0)
        for k in self.touching:
            ends[k + 1] = self._ends(k, L[k])
        for k in range(m):
            ends[k + 1] += ends[k]
        self.forward, self.backward, self.plain_sum, self.ends_sum = forward, backward, plain, ends

    def _gain(self, a: int, b: int, blocks: List[Tuple[int, int, bool]]) -> float:
        """Saving of filling L[a..b] with `blocks` [(u, v, reversed)]: L[u..v], reversed or not, one after another
        from index a. Old and new are priced over the same edges: the end edges of indices a..b and the links
        a-1 -> a .. b -> b+1 that exist."""
        cost, L, m, plain = self.cost, self.free, len(self.free), self.plain
        lo, hi = max(a - 1, 0), min(b, m - 2)  # link indices k -> k+1 in play
        old = self.ends_sum[b + 1] - self.ends_sum[a]
        if hi >= lo:
            old += self.plain_sum[hi + 1] - self.plain_sum[lo]
        new = 0.0
        w = a
        previous = L[a - 1] if a >= 1 else -1
        for u, v, rev in blocks:
            last = w + v - u  # the block's last new index
            first_node = L[v] if rev else L[u]
            if previous >= 0 and plain[w - 1]:
                new += cost[previous][first_node]
            new += (self.backward[v] - self.backward[u]) if rev else (self.forward[v] - self.forward[u])
            for k in self.gapped:  # a link inside the block that is not plain costs nothing as a link
                if w <= k < last:
                    x, y = (L[v - (k - w)], L[v - (k - w) - 1]) if rev else (L[u + (k - w)], L[u + (k - w) + 1])
                    new -= cost[x][y]
            for k in self.touching:
                if w <= k <= last:
                    new += self._ends(k, L[v - (k - w)] if rev else L[u + (k - w)])
            previous = L[u] if rev else L[v]
            w = last + 1
        if b + 1 < m and plain[b]:
            new += cost[previous][L[b + 1]]
        return old - new

    def _moves(self):
        m = len(self.free)
        for r in range(1, OR_OPT_MAX_RUN + 1):
            for i in range(m - r + 1):
                for j in range(m - r + 1):
                    if j < i:  # the run goes in front of L[j..i-1]
                        yield j, i + r - 1, [(i, i + r - 1, False), (j, i - 1, False)]
                    elif j > i:  # L[i+r..j+r-1] closes up, the run goes after it
                        yield i, j + r - 1, [(i + r, j + r - 1, False), (i, i + r - 1, False)]
        for i in range(m - 1):
            for k in range(i + 1, m):
                yield i, k, [(i, k, True)]
        for i in range(m):
            for k in range(i + 2, m):
                yield i, k, [(k, k, False), (i + 1, k - 1, False), (i, i, False)]

    def apply_best_move(self) -> Tuple[bool, int]:
        """Apply the move that saves the most (the first found on a tie). Whether one did, and how many moves were
        priced."""
        if len(self.free) < 2:
            return False, 0
        self._prefixes()
        best_gain, best, evaluated = _EPS, None, 0
        for a, b, blocks in self._moves():
            evaluated += 1
            gain = self._gain(a, b, blocks)
            if gain > best_gain:
                best_gain, best = gain, (a, blocks)
        if best is None:
            return False, evaluated
        a, blocks = best
        chunk: List[int] = []
        for u, v, rev in blocks:
            run = self.free[u : v + 1]
            chunk += run[::-1] if rev else run
        self.free[a : a + len(chunk)] = chunk
        return True, evaluated


def _best_move(cost: Table, p: List[int], frozen: set) -> Tuple[Optional[List[int]], int]:
    """The path one move away that saves the most (the first found on a tie), or None when no move saves anything;
    and how many moves were priced. For a path whose frozen indices are only its head (see `improve`).

    Or-opt takes the run p[i..i+r-1] out and puts it back, direction kept, between two other neighbours; 2-opt
    reverses p[i..k] (an asymmetric matrix prices the reversed run on its backward edges); a swap exchanges two
    non-adjacent stops, so free stops can trade places across a pinned one."""
    n = len(p)
    best_gain, best = _EPS, None
    frozen_prefix = [0] * (n + 1)  # frozen indices below t
    for t in range(n):
        frozen_prefix[t + 1] = frozen_prefix[t] + (1 if t in frozen else 0)

    def clear(lo: int, hi: int) -> bool:
        return frozen_prefix[hi + 1] - frozen_prefix[lo] == 0

    forward = [0.0] * n  # forward[t]: cost of p[0..t] walked forwards
    backward = [0.0] * n  # backward[t]: the same edges walked backwards
    for t in range(1, n):
        forward[t] = forward[t - 1] + cost[p[t - 1]][p[t]]
        backward[t] = backward[t - 1] + cost[p[t]][p[t - 1]]

    def edge(a: int, b: Optional[int]) -> float:
        return 0.0 if b is None else cost[a][b]

    def at(t: int) -> Optional[int]:
        return p[t] if t < n else None

    # Or-opt.
    for r in range(1, OR_OPT_MAX_RUN + 1):
        for i in range(1, n - r + 1):
            head, tail = p[i], p[i + r - 1]
            before, after = p[i - 1], at(i + r)
            removed = cost[before][head] + edge(tail, after) - edge(before, after)
            for j in range(1, n - r + 1):  # j: the run's first index in the new path
                if j == i:
                    continue
                if j < i:
                    lo, hi, x, y = j, i + r - 1, p[j - 1], p[j]
                else:
                    lo, hi, x, y = i, j + r - 1, p[j + r - 1], at(j + r)
                if not clear(lo, hi):
                    continue
                gain = removed + edge(x, y) - cost[x][head] - edge(tail, y)
                if gain > best_gain:
                    best_gain = gain
                    best = partial(_relocate, p, i, r, j)
    # 2-opt.
    for i in range(1, n - 1):
        for k in range(i + 1, n):
            if not clear(i, k):
                break  # a longer run from i still covers the frozen index
            after = at(k + 1)
            old = cost[p[i - 1]][p[i]] + (forward[k] - forward[i]) + edge(p[k], after)
            new = cost[p[i - 1]][p[k]] + (backward[k] - backward[i]) + edge(p[i], after)
            gain = old - new
            if gain > best_gain:
                best_gain = gain
                best = partial(_reversed, p, i, k)
    # Swap.
    for i in range(1, n):
        if i in frozen:
            continue
        for k in range(i + 2, n):
            if k in frozen:
                continue
            a, b = p[i], p[k]
            after = at(k + 1)
            old = cost[p[i - 1]][a] + cost[a][p[i + 1]] + cost[p[k - 1]][b] + edge(b, after)
            new = cost[p[i - 1]][b] + cost[b][p[i + 1]] + cost[p[k - 1]][a] + edge(a, after)
            gain = old - new
            if gain > best_gain:
                best_gain = gain
                best = partial(_swapped, p, i, k)
    return (best() if best is not None else None), n * n * (OR_OPT_MAX_RUN + 2)


def _reversed(p: List[int], i: int, k: int) -> List[int]:
    return p[:i] + p[i : k + 1][::-1] + p[k + 1 :]


def _relocate(p: List[int], i: int, r: int, j: int) -> List[int]:
    run = p[i : i + r]
    rest = p[:i] + p[i + r :]
    return rest[:j] + run + rest[j:]


def _swapped(p: List[int], i: int, k: int) -> List[int]:
    q = list(p)
    q[i], q[k] = q[k], q[i]
    return q
