import collections
import itertools

import shapely as s


def measure(c, dev, pair):
    L = collections.defaultdict(list)
    for p in c.get_polygons():
        L[p.layer, p.datatype].append(
            s.make_valid(s.set_precision(s.Polygon(p.points), 0.001))
        )
    if L[71, 44] or L[72, 20] or L[72, 44] or L[76, 20]:
        raise ValueError("routing above M4 is unsupported")

    def U(k):
        return s.union_all(L[k, 20])

    def parts(g):
        return [x for x in s.get_parts(g) if x.area > 0]

    poly = U(66)
    act = U(65)
    ch = parts(act & poly)
    regions = {
        65: parts(act - poly),
        66: parts(poly),
        **{i: parts(U(i)) for i in range(67, 72)},
    }
    regions[89] = parts(s.union_all(L[89, 44]))
    regions[165] = parts(s.union_all(L[65, 44]) - poly)
    T = {k: s.STRtree(v) for k, v in regions.items()}

    def hits(k, g):
        return [(k, int(i)) for i in T[k].query(g, predicate="intersects")]

    parent = {}

    def root(x):
        if x not in parent:
            parent[x] = x
        if parent[x] != x:
            parent[x] = root(parent[x])
        return parent[x]

    for i in range(66, 71):
        for g in L[i, 44]:
            low = [
                v
                for k in (
                    [65, 66, 165]
                    if i == 66
                    else ([89] if i == 70 and hits(89, g) else [i])
                )
                for v in hits(k, g)
                if (regions[k][v[1]] & g).area > 0
            ]
            high = [a for a in hits(i + 1, g) if (regions[i + 1][a[1]] & g).area > 0]
            for a in low:
                for b in high:
                    parent[root(a)] = root(b)

    names = collections.defaultdict(set)
    labels = c.get_labels()
    for t in labels:
        if t.layer in T:
            for a in hits(t.layer, s.set_precision(s.Point(t.origin), 0.001)):
                names[root(a)].add(t.text)

    def one(values):
        unique = set(values)
        if len(unique) != 1:
            raise ValueError("missing/ambiguous connectivity")
        return unique.pop()

    # Bind branch letters to the selected source roles before sorting by position.
    gates = [
        one(n for n, values in names.items() if g in values) for g in pair["gates"]
    ]
    if len(set(gates)) != 2:
        raise ValueError("input short")
    selected = []
    for g in ch:
        gate = root(one(hits(66, g.centroid)))
        if gate not in gates:
            continue
        x, y, X, Y = g.bounds
        if X - x >= Y - y or not g.equals(g.envelope):
            raise ValueError("expected rectangular vertical input gate")
        cx, cy = round((x + X) * 500), round((y + Y) * 500)
        left, right = [
            one(hits(65, s.Point(u, cy / 1000))) for u in (x - 0.01, X + 0.01)
        ]
        selected.append(
            (
                gates.index(gate),
                cx,
                cy,
                round((Y - y) * 1000),
                round((X - x) * 1000),
                left,
                right,
            )
        )

    # Compare conductor roots for electrical identity, raw regions for sharing.
    sides = [set(), set()]
    for i, _, _, _, _, left, right in selected:
        if root(left) != root(right):
            sides[i].update([root(left), root(right)])
    common = one(sides[0] & sides[1])
    for side, net in zip(sides, pair["drains"], strict=True):
        actual = one(side - {common})
        if net.split("/")[-1] not in names[actual]:
            raise ValueError("drain mismatch")

    rows = collections.defaultdict(list)
    points = [[], []]
    for i, device in enumerate(pair["pair"]):
        (branch,) = [d for d in dev if d["id"] == device]
        expected = collections.Counter()
        for d in dev:
            dummy = d["g"] == branch["g"] and d["d"] == d["s"] == pair["common"]
            if d is branch or (
                dummy and d["model"] == branch["model"] and d["b"] == branch["b"]
            ):
                expected[
                    dummy, round(d["w"] * 1000 / d["nf"]), round(d["l"] * 1000)
                ] += d["nf"] * d["m"]
        observed = collections.Counter()
        for idx, x, y, w, length, left, right in selected:
            if idx != i:
                continue
            dummy = root(left) == root(right)
            if dummy and root(left) != common:
                raise ValueError("dummy not tied to common")
            observed[dummy, w, length] += 1
            role = "AB"[i]
            if not dummy:
                points[i].append([x / 1000, y / 1000])
            rows[y].append((x, role.lower() if dummy else role, left, right))
        if expected != observed:
            raise ValueError("input or dummy inventory mismatch")
        points[i].sort()
    if len(points[0]) != len(points[1]) or not points[0]:
        raise ValueError("unbalanced input pair")
    order = []
    runs = []
    for y in sorted(rows, reverse=True):
        row = sorted(rows[y])
        order.extend(pair["pair"]["AB".index(t)] for _, t, _, _ in row if t.isupper())
        runs.append(
            {
                "roles": "".join(t[1] for t in row),
                "pitch_nm": [b[0] - a[0] for a, b in itertools.pairwise(row)],
                "shared_diffusion": [a[3] == b[2] for a, b in itertools.pairwise(row)],
            }
        )
    mirror, axis, gap, centroid = matching(points)
    return {
        "points": points,
        "order": order,
        "mirror": mirror,
        "axis": axis,
        "centroid_gap": gap,
        "relations": {
            "roles": dict(zip("AB", pair["pair"], strict=True)),
            "rows": runs,
            "common_centroid": centroid,
            "mirror_x": mirror,
        },
    }


def matching(points):
    """Equal-weight active centers in micrometres, compared on a 1 nm grid."""
    a, b = [
        sorted((round(x * 1000), round(y * 1000)) for x, y in group) for group in points
    ]
    twice_axis = a[0][0] + b[-1][0]
    mirror = sorted((twice_axis - x, y) for x, y in a) == b
    dx, dy = [sum(p[i] for p in a) - sum(p[i] for p in b) for i in (0, 1)]
    return (
        mirror,
        twice_axis / 2000 if mirror else None,
        round(abs(dx) / len(a) / 1000, 6),
        dx == dy == 0,
    )
