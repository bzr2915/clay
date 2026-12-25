from pathlib import Path
from itertools import combinations
import csv, json, math

cfg = json.loads(Path("input.json").read_bytes())
roles = dict(zip("ABab", ["XM3", "XM4", "XM3_DUMMY", "XM4_DUMMY"]))
dev = {
    t: next(d for d in cfg["members"] if d["id"].split("/")[-1] == name)
    for t, name in roles.items()
}
(common,) = {d["s"] for d in dev.values()}
reference={}
rows = []
for n in [2, 4, 6, 8]:
    valid = []
    for a in combinations(range(2 * n), n):
        for ends in ["ab", "ba"]:
            s = (
                ends[0]
                + "".join("A" if j in a else "B" for j in range(2 * n))
                + ends[1]
            )
            cols = [common]
            for t in s:
                pair = [dev[t]["s"], dev[t]["d"]]
                if cols[-1] not in pair:
                    break
                pair.remove(cols[-1])
                cols.extend(pair)
            else:
                delta = sum(i * ((t == "A") - (t == "B")) for i, t in enumerate(s))
                assert all(x == y for x, y in zip(s[1:-1:2], s[2:-1:2]))
                assert len(cols) == 2 * n + 3 and cols.count(common) == n + 3
                valid.append((s, delta))
    assert len(valid) == 2 * math.comb(n, n // 2)
    best = min(abs(v) for s, v in valid)
    rows.append(
        [
            n,
            2 * n + 2,
            2 * math.comb(2 * n, n),
            len(valid),
            sum(v == 0 for s, v in valid),
            best * 440 / n,
            n + 1,
            n,
            n + 3,
        ]
    )
    reference[n]=dict(valid)
