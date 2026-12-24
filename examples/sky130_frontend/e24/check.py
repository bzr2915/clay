import json, re
from collections import Counter
from pathlib import Path

p = Path(__file__).resolve().parent
src = json.loads((p / "source.json").read_bytes())["devices"]


def signature(model, g, b, s, d, w, l):
    return (
        model,
        g,
        b,
        *sorted([s, d]),
        round(float(w) * 1000),
        round(float(l) * 1000),
    )


a, b = Counter(), Counter()
for t in src:
    a[
        signature(
            t["model"], *(t[k].split("/")[-1] for k in "gbsd"), t["w"] / t["nf"], t["l"]
        )
    ] += t["nf"] * t["m"]
for line in (p / "FRONT.spice").read_text().splitlines():
    if line.startswith("X"):
        _, s, g, d, bulk, m, *params = line.split()
        sizes = dict(x.split("=") for x in params)
        b[signature(m, g, bulk, s, d, sizes["w"], sizes["l"])] += 1
log = (p / "magic.log").read_text(encoding="utf8", errors="replace")
r = dict(
    expected=sum(a.values()),
    extracted=sum(b.values()),
    missing=list((a - b).items()),
    extra=list((b - a).items()),
    drc_count=int(re.search(r"COUNT (\d+)", log)[1]),
    warnings=(p / "feedback.txt").read_text().count("feedback add"),
)
print(r)
(p / "results.json").write_text(json.dumps(r, indent=2))
if a != b or not a:
    raise SystemExit(1)
assert r["drc_count"] == 27 and r["expected"] == 30
assert dict(re.findall(r"^TEST (\w+) (\d+)", log, re.M)) == dict(
    old440="72",
    old460="72",
    old480="72",
    new440="2",
    new460="2",
    new480="0",
    zig440="0",
    zig460="0",
)
