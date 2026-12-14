"""Role discovery for explicit four-terminal MOS and flat or hierarchical subcircuits."""

import re
from itertools import combinations


def parse(text, top, models):
    sub = {}
    for line in re.sub(r"\n\s*\+", " ", text).splitlines():
        w = line.split()
        if not w or w[0].startswith("*"):
            continue
        if w[0].lower() == ".subckt":
            cell = w[1]
            sub[cell] = (w[2:], [])
        elif w[0][0].lower() in ("x", "m"):
            sub[cell][1].append(w)

    def walk(cell, nets, path):
        ports, items = sub[cell]
        assert len(ports) == len(nets)
        b = dict(zip(ports, nets))
        for w in items:
            j = next((i for i, t in enumerate(w) if "=" in t), len(w))
            model = w[j - 1]
            id = path + w[0]
            p = [b.get(n, path + n) for n in w[1 : j - 1]]
            if model in sub:
                yield from walk(model, p, id + "/")
                continue
            if model not in models:
                raise ValueError("unknown model " + model)
            if models[model] == "cap":
                continue
            d, g, s, body = p
            k = dict(a.lower().split("=", 1) for a in w[j:] if "=" in a)
            yield {
                "id": id,
                "d": d,
                "g": g,
                "s": s,
                "b": body,
                "type": models[model],
                "model": model,
                "w": float(k["w"]),
                "l": float(k["l"]),
                "nf": int(k.get("nf", 1)),
                "m": int(k.get("m", 1)),
            }

    dev = list(walk(top, sub[top][0], ""))
    if len({z["id"] for z in dev}) != len(dev):
        raise ValueError("duplicate id")
    return sorted(dev, key=lambda z: z["id"]), sub[top][0]


def detect(dev, ports, rails):
    active = [d for d in sorted(dev, key=lambda t: t["id"]) if d["d"] != d["s"]]
    results = []
    rejected = []

    def pair(a, b):
        return (
            a["type"] == b["type"]
            and a["s"] == b["s"]
            and a["g"] != b["g"]
            and a["d"] != b["d"]
        )

    cross = [
        (a, b)
        for a, b in combinations(active, 2)
        if pair(a, b) and a["d"] == b["g"] and b["d"] == a["g"]
    ]
    for a, b in combinations(active, 2):
        if not pair(a, b) or not {a["g"], b["g"]} <= set(ports):
            continue
        ids = [a["id"], b["id"]]
        tails = [
            t
            for t in active
            if t["type"] == a["type"]
            and t["d"] == a["s"]
            and t["s"] in rails
            and t["g"] not in rails
        ]
        reason = None
        if a["s"] in rails:
            reason = "direct_supply"
        elif {a["g"], b["g"]} & set(rails):
            reason = "rail_gate"
        elif not tails:
            reason = "no_tail"
        elif any(a[k] != b[k] for k in ["model", "b", "w", "l", "nf", "m"]):
            reason = "unmatched"
        if reason:
            rejected.append([ids, reason])
            continue
        paths = []
        for u, v in cross:
            if {u["id"], v["id"]} & set(ids):
                continue
            for j, k in [(u, v), (v, u)]:
                for left in active:
                    if left["g"] != a["d"] or left["d"] != j["d"]:
                        continue
                    for right in active:
                        if (
                            right["g"] == b["d"]
                            and right["d"] == k["d"]
                            and right["type"] == left["type"]
                            and len(
                                set(ids + [j["id"], k["id"], left["id"], right["id"]])
                            )
                            == 6
                        ):
                            paths.append(
                                {
                                    "bridge": [left["id"], right["id"]],
                                    "regenerative": [j["id"], k["id"]],
                                    "nodes": [j["d"], k["d"]],
                                }
                            )
        results.append(
            {
                "pair": ids,
                "gates": [a["g"], b["g"]],
                "drains": [a["d"], b["d"]],
                "common": a["s"],
                "tails": [t["id"] for t in tails],
                "paths": paths,
            }
        )
    return {
        "status": "none"
        if not results
        else "ambiguous"
        if len(results) > 1
        else "candidate",
        "pairs": results,
        "rejected": rejected,
    }
