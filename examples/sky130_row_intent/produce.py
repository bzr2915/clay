import os
from run import *
import klayout.db as k, subprocess
from clay.layout.native_diffusion_pcell import _native_body_position
from clay.layout.tech_geometry import LayoutTech
import row_input as inp

base = Path(__file__).resolve().parent


def magic(*args):
    subprocess.run(
        [*(["wsl","-d","Ubuntu","--"] if os.name=="nt" else []),"bash", "../../magic.sh", *args], check=True
    )


for i in range(2):
    s = Path(f"u{i}.tcl").read_text()
    s = s.replace(
        "magic::gencell sky130::" + chain.model + " U0 -spice {*}$params",
        f"sky130::{chain.model}_draw [dict merge [sky130::{chain.model}_defaults] $params]",
    )
    Path(f"d{i}.tcl").write_bytes(s.replace(f"u{i}.gds", f"d{i}.gds").encode())
magic("d0", "d1")
import labels, width_access

try:
    unit = ng.planner.inspect_unit(Path("labeled.gds"))
    ng.planner.plan(dataclasses.asdict(chain), pins, unit)
    status = "accepted"
except ValueError as exc:
    status = str(exc)
Path("native.txt").write_text(status)
import build

tech = LayoutTech.resolve("sky130")
text, proof = width_access.build(
    Path("raw.gds"), dataclasses.asdict(chain), pins, tech, Path("labeled.gds")
)
Path("gate.json").write_text(json.dumps(proof, default=str))


def load(path):
    l = k.Layout()
    l.read(path)
    assert l.dbu == 0.001
    return l, l.top_cell()


def reg(j):
    return k.Region(c.begin_shapes_rec(l.layer(j, 20))).merged()


l, c = load("raw.gds")
bx, by = _native_body_position(reg(65).bbox(), "n")
Path("contact.tcl").write_bytes(
    f"""crashbackups stop
drc off
gds read raw.gds
load primitive
box {bx / 1000:.3f}um {by / 1000:.3f}um {bx / 1000:.3f}um {by / 1000:.3f}um
sky130::draw_contact 0.18 0.17 0.12 0.08 0.17 psd psc li horz
sky130::draw_contact 0.17 0.17 0.08 0.06 0.17 li mcon metal1 full
label B c psc
{text}
select top cell
gds write contacted.gds
quit -noprompt
""".encode()
)
magic("contact")
l, c = load("contacted.gds")
diff = reg(65)
cols = sorted((diff - reg(66)).merged().each(), key=lambda p: p.bbox().left)
metal = reg(68)
shift = r["shift"]
u = diff.bbox().top
assert len(cols) == len(chain.columns)
for j, n in enumerate(chain.columns):
    if n == chain.columns[0]:
        continue
    for f in chain.fingers[j - 1 : j + 1]:
        assert pins[f.owner]["d"] == n and pins[f.owner]["s"] == chain.columns[0]
    (b,) = [p.bbox() for p in (metal & k.Region(cols[j])).merged().each()]
    t = b.left
    assert b.width() == 230
    # Local adapter of Clay native_gate_440_output.plan: column ownership and extra escape length.
    for rect in [
        (t, u - 140, t + 270, u),
        (t + 130, u - 70, t + 270, u + 255),
        (t + 130, u + 115, t + 360, u + 255),
        (t + 220, u + 115, t + 360, u + 900 + shift),
    ]:
        c.shapes(l.layer(68, 20)).insert(k.Box(*rect))
    cx, cy = t + 290, u + 1080 + shift
    for j2 in (68, 69):
        c.shapes(l.layer(j2, 20)).insert(k.Box(cx - 320, cy - 320, cx + 320, cy + 320))
    for x in [cx - 160, cx + 160]:
        for y in [cy - 160, cy + 160]:
            c.shapes(l.layer(68, 44)).insert(k.Box(x - 75, y - 75, x + 75, y + 75))
l.write("out.gds")
inp.emit(cell, chain, Path("out.gds"), Path("gate.json"), Path("landing.gds"), tech)
q = chain
ly = k.Layout()
ly.read("landing.gds")
c = ly.top_cell()
for i in ly.layer_indices():
    for s in list(c.shapes(i).each()):
        if s.is_text():
            s.delete()


def box(l, x, y, w, h, d=20):
    c.shapes(ly.layer(l, d)).insert(
        k.Box(x - w // 2, y - h // 2, x + w // 2, y + h // 2)
    )


def pads(l, test):
    return sorted(
        [s.bbox().center() for s in c.shapes(ly.layer(l, 20)).each() if test(s.bbox())],
        key=lambda p: p.x,
    )


drains = pads(69, lambda b: b.height() == 640 and b.bottom > 0)
lower = pads(69, lambda b: b.height() == 640 and b.top < 0)
upper = pads(68, lambda b: b.width() == 370 and b.height() == 230 and b.bottom > 0)
groups = {"lower": [], "upper": [], "out": []}
for p in upper + lower:
    (i,) = [j for j in range(len(q.fingers)) if p.x == j * r["pitch_nm"]]
    x, y = p.x, p.y
    if y > 0:
        x -= 65
        y -= 45
        box(68, x, y, 150, 150, 44)
        for l in [68, 69]:
            box(l, x, y, 320, 320)
    groups["upper" if y > 0 else "lower"].append((i, q.fingers[i].gate, x, y))
oi = [j for j, n in enumerate(q.columns) if n != q.columns[0]]
assert (
    len(oi) == len(q.fingers) // 2 - 1
    and len(upper) == len(lower) == len(q.fingers) // 2
)
for i, p in zip(oi, drains, strict=True):
    groups["out"].append((i, q.columns[i], p.x, p.y))
result = {}
for key, points in groups.items():
    nets = sorted({v[1] for v in points})
    assert len(nets) == 2
    spans = {n: [x for i, m, x, y in points if m == n] for n in nets}
    y = points[0][3]
    width = 320 if key == "upper" else 640
    ordered = sorted(nets, key=lambda n: min(spans[n]))
    a, b = ordered
    gap = min(spans[b]) - max(spans[a]) - width
    tracks = {}
    for j, n in enumerate(ordered):
        xs = spans[n]
        left, right = min(xs), max(xs)
        if gap >= 140 or len(xs) == 1:
            tracks[n] = [2, y]
            if len(xs) > 1:
                box(69, (left + right) // 2, y, right - left + width, width)
        else:
            dest = {"lower": y, "upper": y - 110, "out": y + 70}[key] + j * (
                -800 if key != "out" else 800
            )
            tracks[n] = [3, dest]
            for x in xs:
                box(69, x, (dest + y) // 2, 340, abs(dest - y) + 320)
                box(69, x, dest, 340, 380)
                box(69, x, dest, 200, 200, 44)
            box(70, (left + right) // 2, dest, right - left + 400, 400)
    result[key] = dict(points=points, gap_nm=gap, tracks=tracks)

groups = result
Path("tracks.json").write_text(json.dumps(groups, indent=2))
out_y = groups["out"]["points"][0][3]
mid = (len(q.fingers) - 1) * r["pitch_nm"] // 2
ports = {
    "inp": [mid, -3700],
    "inn": [mid, -4700],
    "on": [mid, out_y + 2020],
    "op": [mid, out_y + 3020],
}


def wire(l, x, y, X, Y, w=440, d=20):
    assert x == X or y == Y
    a = w // 2
    c.shapes(ly.layer(l, d)).insert(
        k.Box(min(x, X) - a, min(y, Y) - a, max(x, X) + a, max(y, Y) + a)
    )


def via(x, y):
    wire(70, x, y, x, y, 200, 44)


for i, g in enumerate(groups.values()):
    spans = {n: sorted(p[2] for p in g["points"] if p[1] == n) for n in g["tracks"]}
    for side, n in enumerate(sorted(spans, key=lambda n: min(spans[n]))):
        x = spans[n][-1 if side else 0]
        l, y = g["tracks"][n]
        X = 2 * mid * side + (1 if side else -1) * (1200 + i * 1100)
        if l == 2:
            wire(69, x, y, X, y, 320)
            wire(69, X, y, X, y, 200, 44)
            wire(69, X, y - 20, X, y + 20, 340)
            wire(70, X - 100, y, X + 100, y)
        else:
            wire(70, x, y, X, y)
        via(X, y)
        px, py = ports[n]
        wire(71, X, y, X, py)
        via(X, py)
        wire(70, X, py, px, py)

l = ly
(common,) = {p["s"] for p in pins.values()}
source = {common: [-650, 0]}
m1 = k.Region(c.begin_shapes_rec(l.layer(68, 20))).merged()
m1 = m1 & k.Region(k.Box(-10000, -200, 10000, 200))
pads = sorted(
    [p.bbox() for p in m1.each() if p.bbox().height() == 400], key=lambda b: b.left
)
assert len(pads) == len(q.columns)
xs = [b.center().x for b in pads]
assert all(b.width() >= 230 for b in pads)
active = [i for i, n in enumerate(q.columns) if n == common]
x0, y = source[common]

occupied = k.Region(c.begin_shapes_rec(l.layer(69, 20)))
for y in sorted(
    range(-chain.width_nm // 2 + 200, chain.width_nm // 2 - 199, 5), key=abs
):
    rail = k.Box(min(x0, min(xs)) - 160, y - 160, max(xs) + 160, y + 160)
    if (k.Region(rail.enlarged(140)) & occupied).is_empty():
        break
else:
    raise ValueError("No source track")
source[common][1] = y
Path("rail.txt").write_text(str(y))
c.shapes(l.layer(69, 20)).insert(rail)
cuts = c.shapes(l.layer(68, 44))


def via(j):
    x = xs[j]

    return cuts.insert(k.Box(x - 75, y - 75, x + 75, y + 75))


for j in active:
    x = xs[j]
    c.shapes(l.layer(68, 20)).insert(k.Box(x - 145, y - 160, x + 145, y + 160))
    via(j)
(tap,) = (
    k.Region(c.shapes(l.layer(65, 44))) & k.Region(c.shapes(l.layer(94, 20)))
).each()
p = tap.bbox().center()
x, y = p.x + 800, p.y
c.shapes(l.layer(68, 20)).insert(k.Box(p.x, y - 145, x + 145, y + 145))
for layer, pins in [(70, ports), (69, source), (68, {"VSS": [x, y]})]:
    for name, (u, v) in pins.items():
        c.shapes(l.layer(layer, 5)).insert(k.Text(name, k.Trans(u, v)))

l.write("layout.gds")
