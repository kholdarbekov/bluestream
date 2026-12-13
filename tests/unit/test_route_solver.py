"""THE route solver (`business_app/services/route_solver.py`) against brute force.

Matrices are asymmetric, as road matrices are (one-way streets, turns): each direction of a pair gets its own
factor, and some pairs a one-way detour. The oracle is plain enumeration of every order that honours the pins, so
nothing here re-implements the solver's own logic.
"""

import itertools
import random

import pytest

from business_app.services import route_solver
from business_app.services.route_optimization_service import RouteOptimizationService
from shared.business_config import ROUTE_EXACT_SOLVER_MAX_STOPS


def asymmetric_matrix(rng, n):
    points = [(rng.uniform(0, 20), rng.uniform(0, 20)) for _ in range(n)]
    matrix = {}
    for a in range(n):
        for b in range(n):
            if a == b:
                continue
            km = ((points[a][0] - points[b][0]) ** 2 + (points[a][1] - points[b][1]) ** 2) ** 0.5
            minutes = km * 2 * rng.uniform(0.8, 1.3)
            if rng.random() < 0.15:
                minutes += rng.uniform(5, 15)  # a one-way street sends this direction round the block
            matrix[(a, b)] = {"distance_km": km, "duration_minutes": minutes}
    return matrix


def minutes(matrix, path):
    return sum(matrix[(path[k], path[k + 1])]["duration_minutes"] for k in range(len(path) - 1))


def brute_force(matrix, n, pins=None):
    """The cheapest cost over every order of the stops with each pinned node at its slot."""
    pins = pins or {}
    best = None
    for perm in itertools.permutations(range(1, n)):
        if any(perm[slot] != node for node, slot in pins.items()):
            continue
        cost = minutes(matrix, (0,) + perm)
        best = cost if best is None or cost < best else best
    return best


def assert_valid(path, n, pins=None):
    assert path[0] == 0
    assert sorted(path) == list(range(n))
    for node, slot in (pins or {}).items():
        assert path[slot + 1] == node, f"node {node} pinned to slot {slot}, path {path}"


@pytest.mark.unit
class TestExactIsOptimal:
    @pytest.mark.parametrize("seed", range(8))
    @pytest.mark.parametrize("stops", [6, 7, 8])
    def test_no_pins(self, seed, stops):
        rng = random.Random(1000 * stops + seed)
        n = stops + 1
        matrix = asymmetric_matrix(rng, n)
        path = RouteOptimizationService._solve(matrix)
        assert_valid(path, n)
        assert minutes(matrix, path) == pytest.approx(brute_force(matrix, n), abs=1e-9)

    @pytest.mark.parametrize("seed", range(8))
    @pytest.mark.parametrize("stops", [6, 7, 8])
    def test_one_or_two_pins_anywhere(self, seed, stops):
        rng = random.Random(7000 + 1000 * stops + seed)
        n = stops + 1
        matrix = asymmetric_matrix(rng, n)
        nodes = rng.sample(range(1, n), 1 + seed % 2)
        slots = rng.sample(range(stops), len(nodes))
        pins = dict(zip(nodes, slots))
        path = RouteOptimizationService._solve(matrix, pins)
        assert_valid(path, n, pins)
        assert minutes(matrix, path) == pytest.approx(brute_force(matrix, n, pins), abs=1e-9)

    @pytest.mark.parametrize("seed", range(10))
    def test_a_pinned_first_stop_sequences_the_rest_from_that_stop(self, seed):
        """Route audit B10: the stops after a pinned first stop used to be sequenced from the start (the driver's
        position) and the pinned one spliced in front, which is not the cheapest route through that stop."""
        rng = random.Random(500 + seed)
        n = 9
        matrix = asymmetric_matrix(rng, n)
        head = 1 + seed % (n - 1)
        path = RouteOptimizationService._solve(matrix, {head: 0})
        assert_valid(path, n, {head: 0})
        assert minutes(matrix, path) == pytest.approx(brute_force(matrix, n, {head: 0}), abs=1e-9)

    def test_the_rest_follows_the_pinned_stop_not_the_start(self):
        """From the start, stop 3 is nearest; from the pinned first stop, stop 2 is."""
        # 0 start at x=0; 1 pinned first at x=10; 2 at x=11, 3 at x=-1 (near the start, far from the pin).
        coords = [0, 10, 11, -1]
        matrix = {
            (a, b): {"distance_km": abs(coords[a] - coords[b]), "duration_minutes": abs(coords[a] - coords[b])}
            for a in range(4)
            for b in range(4)
            if a != b
        }
        path = RouteOptimizationService._solve(matrix, {1: 0})
        assert path == [0, 1, 2, 3]  # 10 + 1 + 12 = 23, against 0,1,3,2 = 10 + 11 + 12 = 33


@pytest.mark.unit
class TestPinSlots:
    def test_two_pins_on_one_slot_the_later_takes_it(self):
        """As splicing them into the free stops in (slot, node) order does: node 3 goes in last and takes slot 1."""
        assert route_solver.effective_slots(5, 0, {3: 1, 2: 1}) == {3: 1, 2: 2}

    def test_a_slot_past_the_end_is_the_last_slot(self):
        assert route_solver.effective_slots(4, 0, {1: 99}) == {1: 2}

    def test_the_start_and_unknown_nodes_are_not_pins(self):
        assert route_solver.effective_slots(4, 0, {0: 1, 7: 0, -1: 2, 2: 0}) == {2: 0}

    def test_every_stop_pinned_is_that_order(self):
        rng = random.Random(3)
        matrix = asymmetric_matrix(rng, 5)
        assert RouteOptimizationService._solve(matrix, {4: 0, 2: 1, 1: 2, 3: 3}) == [0, 4, 2, 1, 3]


@pytest.mark.unit
class TestHeuristic:
    @pytest.mark.parametrize("pins_count", [0, 1, 2])
    def test_close_to_exact_at_the_cutoff(self, pins_count):
        """The heuristic must stay near the optimum where it takes over, with and without pins (audit: the old
        NN + 2-opt was 4% off on average at 12 stops and up to 21%, and 13-81% under pins)."""
        gaps = []
        for seed in range(12):
            rng = random.Random(90_000 + 100 * pins_count + seed)
            n = 13
            matrix = asymmetric_matrix(rng, n)
            nodes = rng.sample(range(1, n), pins_count)
            pins = dict(zip(nodes, rng.sample(range(n - 1), pins_count)))
            cost = route_solver.cost_table(matrix, n, "duration_minutes")
            fixed = route_solver.effective_slots(n, 0, pins)
            optimum = minutes(matrix, route_solver.exact(cost, fixed=fixed))
            path = route_solver.heuristic(cost, fixed=fixed)
            assert_valid(path, n, pins)
            gaps.append(minutes(matrix, path) / optimum - 1)
        assert max(gaps) < 0.05, gaps
        assert sum(gaps) / len(gaps) < 0.005, gaps

    def test_above_the_cutoff_the_heuristic_runs_and_honours_pins(self):
        rng = random.Random(42)
        n = ROUTE_EXACT_SOLVER_MAX_STOPS + 9
        matrix = asymmetric_matrix(rng, n)
        pins = {5: 0, 9: 7, 2: n - 2}
        path = RouteOptimizationService._solve(matrix, pins)
        assert_valid(path, n, pins)
        nn = route_solver._nearest_neighbour(
            route_solver.cost_table(matrix, n, "duration_minutes"), 0, pins, first_rank=0
        )
        assert minutes(matrix, path) < minutes(matrix, nn)

    def test_deterministic(self):
        rng = random.Random(8)
        n = ROUTE_EXACT_SOLVER_MAX_STOPS + 6
        matrix = asymmetric_matrix(rng, n)
        assert RouteOptimizationService._solve(matrix, {3: 2}) == RouteOptimizationService._solve(matrix, {3: 2})

    def test_local_search_untangles_a_one_way_street(self):
        """Every step backwards costs ten times a step forwards: the local search must move stop 4 from the front
        to its place, which no reversal does without driving the stretch in between backwards."""
        coords = [0, 1, 2, 3, 4, 5]
        matrix = {}
        for a in range(6):
            for b in range(6):
                if a != b:
                    forward = coords[b] - coords[a]
                    matrix[(a, b)] = {"distance_km": 1, "duration_minutes": forward if forward > 0 else 10 * -forward}
        cost = route_solver.cost_table(matrix, 6, "duration_minutes")
        assert route_solver.improve(cost, [0, 4, 1, 2, 3, 5]) == [0, 1, 2, 3, 4, 5]


@pytest.mark.unit
class TestLocalSearchAlone:
    """`improve` from one nearest-neighbour seed, without the restarts that would hide a weak move set. Measured
    on these 60 instances: 38-39 reach the optimum, mean gap 1.3-1.8%. Without Or-opt: 17-22, 4.3-5.4%; with a pin
    mid-route and moves that cannot carry a stop past it: 29, 3.6%."""

    @pytest.mark.parametrize("mid_pin", [False, True])
    def test_reaches_the_optimum_mostly(self, mid_pin):
        gaps = []
        for seed in range(60):
            rng = random.Random(seed)
            n = 10
            points = [(rng.uniform(0, 20), rng.uniform(0, 20)) for _ in range(n)]
            matrix = {}
            for a in range(n):
                for b in range(n):
                    if a != b:
                        km = ((points[a][0] - points[b][0]) ** 2 + (points[a][1] - points[b][1]) ** 2) ** 0.5
                        extra = rng.uniform(5, 15) if rng.random() < 0.15 else 0.0
                        matrix[(a, b)] = {"distance_km": km, "duration_minutes": km * 2 * rng.uniform(0.8, 1.3) + extra}
            pins = {rng.randrange(1, n): rng.randrange(2, n - 2)} if mid_pin else {}
            cost = route_solver.cost_table(matrix, n, "duration_minutes")
            fixed = route_solver.effective_slots(n, 0, pins)
            seed_path = route_solver._nearest_neighbour(cost, 0, fixed)
            path = route_solver.improve(cost, seed_path, frozen={slot + 1 for slot in fixed.values()})
            assert_valid(path, n, pins)
            gaps.append(minutes(matrix, path) / minutes(matrix, route_solver.exact(cost, fixed=fixed)) - 1)
        assert sum(gap < 1e-9 for gap in gaps) >= 34, gaps
        assert sum(gaps) / len(gaps) < 0.025, gaps


@pytest.mark.unit
class TestFreeChainPricing:
    def test_every_move_is_priced_at_what_it_really_saves_and_never_moves_a_pin(self):
        """The O(pins) pricing over the free stops against the plain cost of the path each move produces."""
        rng = random.Random(11)
        checked = 0
        for _ in range(150):
            n = rng.randint(3, 10)
            cost = [[0.0 if i == j else rng.uniform(1, 20) for j in range(n)] for i in range(n)]
            path = [0] + rng.sample(range(1, n), n - 1)
            frozen = {0} | set(rng.sample(range(1, n), rng.randint(0, n - 3)))
            chain = route_solver.FreeChain(cost, path, frozen)
            chain._prefixes()
            before = route_solver.path_cost(cost, path)
            for a, b, blocks in chain._moves():
                chunk = []
                for u, v, rev in blocks:
                    run = chain.free[u : v + 1]
                    chunk += run[::-1] if rev else run
                free = list(chain.free)
                free[a : a + len(chunk)] = chunk
                moved = list(path)
                for slot, node in zip(chain.slots, free):
                    moved[slot] = node
                assert sorted(moved) == sorted(path)
                assert all(moved[t] == path[t] for t in frozen)
                saving = before - route_solver.path_cost(cost, moved)
                assert chain._gain(a, b, blocks) == pytest.approx(saving, abs=1e-9)
                checked += 1
        assert checked > 3000


@pytest.mark.unit
class TestWorkBudget:
    def test_a_spent_budget_still_returns_a_valid_route_that_honours_the_pins(self, monkeypatch):
        rng = random.Random(4)
        n = 31
        matrix = asymmetric_matrix(rng, n)
        pins = {7: 0, 11: 14}
        monkeypatch.setattr(route_solver, "MOVE_EVALUATION_BUDGET", 1)
        path = route_solver.solve(matrix, pins=pins, exact_max=0)
        assert_valid(path, n, pins)

    def test_the_budget_bounds_the_work_of_a_long_route_with_a_pin_mid_way(self, monkeypatch):
        """Counted in priced moves, not seconds, so a solve stays deterministic; the count is what bounds it."""
        rng = random.Random(5)
        n = 61
        matrix = asymmetric_matrix(rng, n)
        priced = []
        real = route_solver.FreeChain.apply_best_move

        def counting(self):
            moved, evaluated = real(self)
            priced.append(evaluated)
            return moved, evaluated

        monkeypatch.setattr(route_solver.FreeChain, "apply_best_move", counting)
        route_solver.solve(matrix, pins={2: 30}, exact_max=0)
        largest_pass = max(priced)
        assert sum(priced) * route_solver.CHAIN_MOVE_WEIGHT <= route_solver.MOVE_EVALUATION_BUDGET + (
            largest_pass * route_solver.CHAIN_MOVE_WEIGHT
        )
