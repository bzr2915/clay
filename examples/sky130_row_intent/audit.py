from pathlib import Path
import sys, json, klayout.db as k

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from clay.layout.native_sky130 import native_connect_model, extract_nodes


def nodes(l, c):
    return extract_nodes(
        {
            (l.get_info(i).layer, l.get_info(i).datatype): list(
                k.Region(c.begin_shapes_rec(i)).each()
            )
            for i in l.layer_indices()
            if l.get_info(i).datatype in [20, 44]
        },
        native_connect_model("mos"),
    )


def at(ns, key, p):
    (i,) = [
        i
        for i, n in enumerate(ns)
        if key in n
        and not (n[key] & k.Region(k.Box(p.x, p.y, p.x + 1, p.y + 1))).is_empty()
    ]
    return i


from pathlib import Path
from collections import Counter
import csv
import re


def read(path):
    lines = [s.split() for s in path.read_text().splitlines() if s.strip()]
    (ports,) = [t[2:] for t in lines if t[0] == ".subckt"]
    used = set()
    dev = Counter()
    for t in lines:
        if not t[0].startswith("X"):
            continue
        _, d, g, s, b, m, *args = t
        used.update([d, g, s, b])
        p = dict(a.split("=") for a in args)
        nf = int(p.get("nf", 1))
        dev[tuple(sorted([d, s])), g, b, m, float(p["w"]) / nf, float(p["l"])] += nf
    return ports, used, dev


cfg = json.loads(Path("../resolved.json").read_bytes())
results = []
for name, (seq, width) in cfg["cases"].items():
    d = Path(name)
    log = (d / "netgen.log").read_text()
    report = (d / "row.lvs").read_text()
    assert (
        re.search(r"(?im)^(?:Final )?result:\s*Circuits match uniquely\.\s*$", log + "\n" + report)
        and "Cell pin lists are equivalent." in report
    )
    assert (
        "disconnected pin" not in log
        and "property errors" not in (report + log).lower()
    )
    assert "COUNT 0\n" in (d / "magic.log").read_text()
    assert read(d / "layout.spice") == read(d / "row.spice")
    assert (d / "warnings.txt").read_text().count("device missing") == 2
    l = k.Layout()
    l.read(str(d / "layout.gds"))
    c = l.top_cell()
    ns = nodes(l, c)
    pins = {
        s.text.string: at(ns, (j, 20), s.text.trans.disp)
        for j in (68, 69, 70)
        for s in c.shapes(l.layer(j, 5)).each()
        if s.is_text()
    }
    assert len(set(pins.values())) == 6

    def reg(j):
        return k.Region(c.begin_shapes_rec(l.layer(j, 20)))

    diff = reg(65)
    assert all(
        (t.bbox().height(), t.bbox().width()) == (width, 150)
        for t in (reg(66) & diff).merged().each()
    )
    assert ((d / "native.txt").read_text() == "accepted") == (len(seq) == 10)
    shift = 0
    gates = sorted(
        [t.bbox().center() for t in (reg(66) & diff).merged().each()], key=lambda p: p.x
    )
    assert len(gates) == len(seq)
    terms = [
        at(ns, (65000, 1), t.bbox().center())
        for t in sorted((diff - reg(66)).merged().each(), key=lambda t: t.bbox().left)
    ]
    assert len(terms) == len(seq) + 1
    obs = ""
    for i, g in enumerate(gates):
        a = {pins["inp"]: "A", pins["inn"]: "B"}[at(ns, (66, 20), g)]
        sd = set(terms[i : i + 2])
        if sd == {pins["in_stage_net1"]}:
            a = a.lower()
        else:
            assert sd == {pins["in_stage_net1"], pins[{"A": "on", "B": "op"}[a]]}
        obs += a
    assert obs == seq
    x, y = [sum(g.x for g, t in zip(gates, obs) if t == a) / obs.count(a) for a in "AB"]

    assert (
        abs(
            x
            - y
            - sum(
                i * cfg["pitch_nm"] * ((t == "A") - (t == "B"))
                for i, t in enumerate(seq)
            )
            / seq.count("A")
        )
        < 1e-6
    )
    cuts = [
        p.bbox().center()
        for p in k.Region(c.begin_shapes_rec(l.layer(68, 44))).each()
        if p.bbox().center().y > diff.bbox().top + 700
    ]
    assert len(cuts) == 4 * seq.count("A")
    ys = []
    for i in range(0, len(cuts), 4):
        group = sorted(cuts, key=lambda p: p.x)[i : i + 4]
        cy = sum(t.y for t in group) // 4
        assert cy == diff.bbox().top + 1080 + shift
        ys.append(cy)
    results.append([name, width, seq, obs, x, y, x - y, ys[0], len(ys), 0, "PASS"])
with open("summary.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(
        [
            "case",
            "width_nm",
            "intent",
            "observed",
            "A_nm",
            "B_nm",
            "delta_nm",
            "out_y_nm",
            "outputs",
            "DRC",
            "LVS",
        ]
    )
    w.writerows(results)
print(results)
