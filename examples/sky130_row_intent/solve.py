from pathlib import Path
from itertools import combinations
import json, csv
from fractions import Fraction

cfg = json.loads(Path("input.json").read_bytes())
if not (
    cfg["single_row"] is True
    and cfg["continuous_diffusion"] is True
    and cfg["dummy_per_side"] == 1
    and cfg["pitch_nm"] == 440
    and cfg["width_nm"] == 2000
):
    raise ValueError("unsupported profile")
roles = {
    t: next(d for d in cfg["members"] if d["id"].endswith("/" + name))
    for t, name in zip("ABab", ["XM3", "XM4", "XM3_DUMMY", "XM4_DUMMY"])
}
(source,) = {d["s"] for d in roles.values()}
assert (
    roles["a"]["d"] == roles["b"]["d"] == source
    and len({source, roles["A"]["d"], roles["B"]["d"]}) == 3
)


def solve(n, mode):
    if n not in [2, 4, 6, 8] or mode not in ["required", "minimize"]:
        raise ValueError("unsupported request")
    options = []
    for sites in combinations(range(n), n // 2):
        blocks = "".join("A" if j in sites else "B" for j in range(n))
        for ends in ("ab", "ba"):
            s = ends[0] + "".join(t * 2 for t in blocks) + ends[1]
            col = source
            for t in s:
                pair = [roles[t]["s"], roles[t]["d"]]
                pair.remove(col)
                (col,) = pair
            assert col == source
            diff = (
                abs(sum(i * (1 if t == "A" else -1) for i, t in enumerate(blocks))) * 4
            )
            options.append((diff, sum(a != b for a, b in zip(blocks, blocks[1:])), s))
    best, changes, order = min(options)
    conflict = mode == "required" and best != 0
    return dict(
        nf=n,
        mode=mode,
        shared=len(options),
        exact_count=sum(q[0] == 0 for q in options),
        min_gap_nm=str(Fraction(best * cfg["pitch_nm"], n)),
        status="conflict" if conflict else "approximate" if best else "exact",
        sequence=None if conflict else order,
        reason=f"block index sum {n * (n + 1) // 2} is odd; equal split impossible"
        if conflict
        else "minimum gap, then fewest block transitions, then lexical order",
    )


decisions = {}
cases = {}
for req in cfg["requests"]:
    n, m = req["nf_per_device"], req["common_centroid"]
    key = f"{m}_{n}"
    if key in decisions: raise ValueError("duplicate request")
    result = decisions[key] = solve(n, m)
    if result["sequence"]:
        cases[key] = [result["sequence"], cfg["width_nm"]]
Path("decisions.json").write_text(json.dumps(decisions, indent=2))
Path("resolved.json").write_text(
    json.dumps(
        dict(members=cfg["members"], pitch_nm=cfg["pitch_nm"], cases=cases), indent=2
    )
)
print(cases)
