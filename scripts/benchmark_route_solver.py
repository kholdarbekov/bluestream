"""How long THE route solver takes on this machine, to choose ROUTE_EXACT_SOLVER_MAX_STOPS.

Read-only: no database, no network, no settings changed. Run it on the production host (the Pi):

    docker compose exec -T business_app python - < scripts/benchmark_route_solver.py

The exact solver's time roughly doubles with each extra stop. A pool offer runs two solves per candidate driver
inside a 50 s task limit, and the re-plan task has the same limit, so the recommended cutoff is the largest stop
count whose SLOWEST exact solve stays within BUDGET_SECONDS. Set it in the environment as
ROUTE_EXACT_SOLVER_MAX_STOPS (shared/business_config.py) and restart business_app and celery_worker. Above the cutoff
the heuristic's work is capped by a fixed count of priced moves (route_solver.MOVE_EVALUATION_BUDGET); its rows show
what that cap costs on this machine.
"""

import random
import statistics
import time

from business_app.services import route_solver

BUDGET_SECONDS = 0.5
EXACT_STOPS = range(10, 17)
HEURISTIC_STOPS = (15, 20, 30, 40, 60, 80)
TRIALS = 5


def matrix(rng, n):
    points = [(rng.uniform(0, 20), rng.uniform(0, 20)) for _ in range(n)]
    cells = {}
    for a in range(n):
        for b in range(n):
            if a != b:
                km = ((points[a][0] - points[b][0]) ** 2 + (points[a][1] - points[b][1]) ** 2) ** 0.5
                cells[(a, b)] = {"distance_km": km, "duration_minutes": km * 2 * rng.uniform(0.8, 1.3)}
    return cells


def timed(fn):
    started = time.perf_counter()
    fn()
    return time.perf_counter() - started


def run():
    print(f"exact solver (budget {BUDGET_SECONDS:.2f} s per solve)")
    recommended = None
    for stops in EXACT_STOPS:
        times = []
        for trial in range(TRIALS):
            rng = random.Random(100 * stops + trial)
            cells = matrix(rng, stops + 1)
            pins = {} if trial % 2 == 0 else {1: 0}  # an anchored solve pins the committed stop first
            times.append(timed(lambda: route_solver.solve(cells, pins=pins, exact_max=stops)))
        worst = max(times)
        print(f"  {stops:>2} stops: median {statistics.median(times):6.3f} s, worst {worst:6.3f} s")
        if worst <= BUDGET_SECONDS:
            recommended = stops
        else:
            break
    print("heuristic (above the cutoff; capped by route_solver.MOVE_EVALUATION_BUDGET)")
    for stops in HEURISTIC_STOPS:
        rng = random.Random(stops)
        cells = matrix(rng, stops + 1)
        head = timed(lambda: route_solver.solve(cells, pins={1: 0}, exact_max=0))
        mid = timed(lambda: route_solver.solve(cells, pins={1: 0, 2: stops // 2}, exact_max=0))
        print(f"  {stops:>2} stops: first stop pinned {head:6.3f} s, and a pin mid-route {mid:6.3f} s")
    print(f"recommended ROUTE_EXACT_SOLVER_MAX_STOPS = {recommended}")


run()
