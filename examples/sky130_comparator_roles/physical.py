import collections

import shapely as s


def measure(c, dev, pair):
    L = collections.defaultdict(list)
    for p in c.get_polygons():
        L[p.layer, p.datatype].append(
            s.make_valid(s.set_precision(s.Polygon(p.points), 0.001))
        )
    U = lambda k: s.union_all(L[k, 20])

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

    cuts = []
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
            cuts.append((i, g, low, high))
    names = collections.defaultdict(set)
    for t in c.get_labels():
        if t.layer in T:
            for a in hits(t.layer, s.Point(t.origin)):
                names[root(a)].add(t.text)

    def name(a):
        return "/".join(sorted(names[root(a)])) or str(root(a))

    C = []
    for g in ch:
        x, y, X, Y = g.bounds
        cx = round((x + X) / 2, 4)
        cy = round((y + Y) / 2, 4)

        v = X - x < Y - y
        P = [(x - 0.01, cy), (X + 0.01, cy)] if v else [(cx, y - 0.01), (cx, Y + 0.01)]
        a, b = [hits(65, s.Point(q))[0] for q in P]
        gate = hits(66, g.centroid)[0]
        C.append(
            [
                cx,
                cy,
                round(X - x, 4),
                round(Y - y, 4),
                name(gate),
                name(a),
                name(b),
                a,
                b,
                g,
                gate,
            ]
        )

    def one(v):
        vs = set(v)
        if len(vs) != 1:
            raise ValueError("missing/ambiguous connectivity")
        return vs.pop()

    sides = []
    out = []
    for id, gate in zip(pair["pair"], pair["gates"]):
        z = next(d for d in dev if d["id"] == id)
        key = one(
            root(a)
            for t in c.labels
            if t.text == gate and t.layer in T
            for a in hits(t.layer, s.Point(t.origin))
        )
        rs = [r for r in C if root(r[10]) == key and root(r[7]) != root(r[8])]
        if len(rs) != z["nf"] * z["m"]:
            raise ValueError("finger count")
        for r in rs:
            if (
                abs(max(r[2:4]) - z["w"] / z["nf"]) > 1e-6
                or abs(min(r[2:4]) - z["l"]) > 1e-6
            ):
                raise ValueError("size")
        sides.append({root(a) for r in rs for a in r[7:9]})
        out.append(sorted(r[:2] for r in rs))
    common = one(sides[0] & sides[1])
    for a, net in zip(sides, pair["drains"]):
        actual = one(a - {common})
        if net.split("/")[-1] not in names[actual]:
            raise ValueError("drain mismatch")
    if len({y for v in out for x, y in v}) != 1:
        raise ValueError("not single row")
    order = sorted((x, i) for i, v in enumerate(out) for x, y in v)
    axes = [round((a[0] + b[0]) / 2, 6) for a, b in zip(out[0], out[1][::-1])]
    dx = abs(sum(x for x, y in out[0]) - sum(x for x, y in out[1])) / len(out[0])
    return {
        "points": out,
        "order": [pair["pair"][i] for x, i in order],
        "mirror": len(set(axes)) == 1,
        "axis": axes[0] if len(set(axes)) == 1 else None,
        "centroid_gap": round(dx, 6),
    }
