"""Two-layer maze router on a 0.1 mm grid that rips up and reroutes nets in conflict."""
import heapq, math
from array import array

STEP, CLEAR = 0.1, 0.16
VIA_R = 0.3


class Router:
    def __init__(self, width, height, limit_x, edge=0.35):
        self.nx, self.ny = round(width / STEP) + 1, round(height / STEP) + 1
        self.n = self.nx * self.ny
        self.radii = (0.1, 0.15, 0.2, 0.25, VIA_R)
        self.fixed = {r: array("h", [0]) * (2 * self.n) for r in self.radii}
        self.routes, self.history, self.discs = {}, {}, {}
        for r, grid in self.fixed.items():
            for i in range(self.n):
                x, y = (i % self.nx) * STEP, (i // self.nx) * STEP
                if min(x, y, height - y) < edge + r or x > limit_x - r:
                    grid[i] = grid[i + self.n] = -1

    def cell(self, x, y):
        return round(y / STEP) * self.nx + round(x / STEP)

    def xy(self, i):
        i %= self.n
        return round((i % self.nx) * STEP, 3), round((i // self.nx) * STEP, 3)

    def block(self, x, y, hx, hy, layers, net, radii=None, clear=CLEAR, round_=False):
        """Reserve a rectangle (or a circle of radius hx) for a net; -1 is nobody's."""
        for r in radii or self.radii:
            reach, grid = r + clear, self.fixed[r]
            for cy in range(max(0, int((y - hy - reach) / STEP)), min(self.ny, int((y + hy + reach) / STEP) + 2)):
                for cx in range(max(0, int((x - hx - reach) / STEP)), min(self.nx, int((x + hx + reach) / STEP) + 2)):
                    dx, dy = abs(cx * STEP - x), abs(cy * STEP - y)
                    d = math.hypot(dx, dy) - hx if round_ else math.hypot(max(dx - hx, 0), max(dy - hy, 0))
                    if d < reach - 1e-6:
                        for layer in layers:
                            i = layer * self.n + cy * self.nx + cx
                            grid[i] = net if grid[i] in (0, net) else -1

    def disc(self, reach):
        if reach not in self.discs:
            k = int(reach / STEP) + 1
            self.discs[reach] = [dy * self.nx + dx for dy in range(-k, k + 1) for dx in range(-k, k + 1)
                                 if math.hypot(dx, dy) * STEP < reach - 1e-6]
        return self.discs[reach]

    def stamp(self, paths, vias, half):
        out = {}
        for r in self.radii:
            s = out[r] = set()
            for off in self.disc(half + CLEAR + r):
                s.update(i + off for path in paths for i in path)
            for off in self.disc(VIA_R + CLEAR + r):
                for v in vias:
                    s.add(v + off)
                    s.add(v + off + self.n)
        return out

    def search(self, net, sources, goal, half, others, vias):
        """Cheapest path from the source cells to a goal cell, or to any via site when goal is None."""
        n, nx = self.n, self.nx
        fixed, via_fixed = self.fixed[half], self.fixed[VIA_R]
        pen, via_pen = {}, {}
        for name, route in others.items():
            p = 60 + self.history.get(name, 0)
            for i in route["stamp"][half]:
                pen[i] = pen.get(i, 0) + p
            for i in route["stamp"][VIA_R]:
                via_pen[i] = via_pen.get(i, 0) + p
        moves = [(1, 10), (-1, 10), (nx, 10), (-nx, 10), (nx + 1, 14), (nx - 1, 14), (1 - nx, 14), (-nx - 1, 14)]
        if goal is not None:
            gx, gy = goal[0] % nx, goal[0] // nx % self.ny
            goals = set(goal)

        def h(i):
            if goal is None:
                return 0
            i %= n
            dx, dy = abs(i % nx - gx), abs(i // nx - gy)
            return 10 * max(dx, dy) + 4 * min(dx, dy)

        def site(i):
            a = i % n
            return (via_fixed[a] in (0, net) and via_fixed[a + n] in (0, net))

        best, came = {s: 0 for s in sources}, {s: (None, 0) for s in sources}
        heap = [(h(s), s) for s in sources]
        heapq.heapify(heap)
        done = set()
        while heap:
            _, i = heapq.heappop(heap)
            if i in done:
                continue
            done.add(i)
            if goal is not None and i in goals or goal is None and i < n and site(i) and i % n not in via_pen \
                    and i + n not in via_pen and all(math.dist(self.xy(i), self.xy(v)) > 0.9 for v in vias):
                path = [i]
                while came[path[-1]][0] is not None:
                    path.append(came[path[-1]][0])
                return path[::-1]
            g, last = best[i], came[i][1]
            for d, c in moves:
                j = i + d
                if fixed[j] != 0 and fixed[j] != net or j in done:
                    continue
                c = g + (c if j < n else c * 1.6) + (6 if last and last != d else 0) + pen.get(j, 0)
                if c < best.get(j, 1e18):
                    best[j], came[j] = c, (i, d)
                    heapq.heappush(heap, (c + h(j), j))
            j = (i + n) % (2 * n)
            if j not in done and site(i) and fixed[j] in (0, net):
                c = g + 120 + via_pen.get(i, 0) + via_pen.get(j, 0)
                if c < best.get(j, 1e18):
                    best[j], came[j] = c, (i, 0)
                    heapq.heappush(heap, (c + h(j), j))
        return None

    def route(self, name, job):
        net, half, pads = job["net"], job["half"], job["pads"]
        others = {k: v for k, v in self.routes.items() if self.routes[k]["net"] != net}
        all_vias = [v for r in self.routes.values() for v in r["vias"]]
        ends = [[self.cell(x, y) + l * self.n for l in layers] for x, y, layers in pads]
        tree, todo, paths, vias = set(ends[0]), ends[1:], [], []
        if job["drop"]:
            path = self.search(net, tree, None, half, others, all_vias)
            if path is None:
                raise SystemExit(f"no ground via for {name}")
            paths, vias = [path], [path[-1]]
        while todo:
            near = min(todo, key=lambda e: min(math.dist(self.xy(e[0]), self.xy(t)) for t in tree))
            todo.remove(near)
            path = self.search(net, tree, near, half, others, all_vias)
            if path is None:
                raise SystemExit(f"no path for {name}")
            run = [path[0]]
            for i in path[1:]:
                if abs(i - run[-1]) == self.n:
                    vias.append(i % self.n)
                    paths.append(run)
                    run = []
                run.append(i)
            paths.append(run)
            tree.update(path)
            tree.update(near)
        stamp = self.stamp(paths, vias, half)
        mine = {"net": net, "half": half, "paths": paths, "vias": vias, "stamp": stamp}
        copper = {i for p in paths for i in p}
        holes = {v + l * self.n for v in vias for l in (0, 1)}
        hit = [k for k, o in others.items() if copper & o["stamp"][half] or holes & o["stamp"][VIA_R]]
        for k in hit:
            self.history[k] = self.history.get(k, 0) + 40
            del self.routes[k]
        self.routes[name] = mine
        return hit

    def run(self, jobs):
        queue, rounds = list(jobs), 0
        while queue:
            rounds += 1
            if rounds > 600:
                raise SystemExit(f"unrouted after {rounds} rounds: {queue}")
            name = queue.pop(0)
            queue += self.route(name, jobs[name])
        return rounds

    def segments(self):
        for route in self.routes.values():
            for path in route["paths"]:
                start = 0
                for k in range(1, len(path)):
                    if k + 1 == len(path) or path[k + 1] - path[k] != path[k] - path[k - 1]:
                        yield route, path[start] // self.n, self.xy(path[start]), self.xy(path[k])
                        start = k

    def free_via(self, x, y, net):
        i = self.cell(x, y)
        if any(self.fixed[VIA_R][i + l * self.n] not in (0, net) for l in (0, 1)):
            return False
        return not any(r["net"] != net and ({i, i + self.n} & r["stamp"][VIA_R]) for r in self.routes.values()) \
            and all(math.dist((x, y), self.xy(v)) > 1.2 for r in self.routes.values() for v in r["vias"])
