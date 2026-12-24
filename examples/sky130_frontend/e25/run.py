from pathlib import Path
import gdstk as g, datetime, shutil, json
from collections import defaultdict

root = Path(__file__).resolve().parent
prev = Path(__file__).resolve().parent.parent / "e24"
shutil.copyfile(prev / "source.json", "source.json")
c = g.read_gds(str(prev / "front.gds")).top_level()[0]


def plan(pitch, width=270, space=210, stem=150, height=330):
    if pitch >= width + space:
        return 0
    if pitch < (width + stem) / 2 + space or 2 * pitch < width + space:
        raise ValueError("insufficient lateral clearance")
    return height + space + 10


assert [plan(p) for p in (440, 460, 475, 480, 500)] == [550, 550, 550, 0, 0]
try:
    plan(410)
except ValueError:
    pass
else:
    raise AssertionError


def dims(p):
    (a, b), (u, v) = p.bounding_box()
    return tuple(round(i * 1000) for i in ((a + u) / 2, (b + v) / 2, u - a, v - b))


rows = defaultdict(dict)
for p in c.polygons:
    x, y, w, h = dims(p)
    if p.layer == 95:
        rows[y][x] = p
out = []
for y, row in sorted(rows.items()):
    xs = sorted(row)
    (pitch,) = {b - a for a, b in zip(xs, xs[1:])}
    offset = plan(pitch)
    out.append(dict(y=y, pitch=pitch, offset=offset, count=len(xs)))
    for x in xs[1::2]:
        if not offset:
            continue
        parts = [
            p
            for p in c.polygons
            if dims(p)[:2] == (x, y)
            and (p.layer in (95, 66) or (p.layer, p.datatype) == (67, 20))
        ]
        assert len(parts) == 4
        (stem,) = [
            p
            for p in c.polygons
            if p.layer == 66
            and dims(p)[0] == x
            and dims(p)[2] == 150
            and p.contain((x / 1000, y / 1000))
        ]
        dy = offset if dims(stem)[1] < y else -offset
        for p in parts:
            p.translate(0, dy / 1000)
        for layer, r in [(66, 75), (67, 115)]:
            c.add(
                g.rectangle(
                    ((x - r) / 1000, y / 1000),
                    ((x + r) / 1000, (y + dy) / 1000),
                    layer=layer,
                    datatype=20,
                )
            )
assert len(out) == 3
print(out)
Path("plan.json").write_text(json.dumps(out, indent=2))
lib = g.Library()
lib.add(c)
lib.write_gds("front.gds", timestamp=datetime.datetime(2000, 1, 1))
base = g.read_gds(str(prev / "front.gds")).top_level()[0]
base.name = "BASE"
bad = c.copy("BROKEN")
bridges = [p for p in bad.polygons if p.layer == 67 and dims(p)[2:] == (230, 550)]
assert len(bridges) == 15
bad.remove(bridges[0])
tests = g.Library()
tests.add(base, bad)
tests.write_gds("controls.gds")
