from pathlib import Path
import gdstk as g, datetime, shutil

root = Path(__file__).resolve().parent
prev = Path(__file__).resolve().parent.parent / "e23"
shutil.copyfile(prev / "source.json", "source.json")


def pad(c, l, x, y, w, h, d=20):
    c.add(
        g.rectangle(
            ((x - w / 2) / 1000, (y - h / 2) / 1000),
            ((x + w / 2) / 1000, (y + h / 2) / 1000),
            layer=l,
            datatype=d,
        )
    )


def stack(c, x, y, k):
    if k == "gate":
        pad(c, 66, x, y, 270, 330)
    if k in ("gate", "sd"):
        pad(c, 67, x, y, 230, 330)
        pad(c, 68, x, y, 260, 330)
    if k == "via":
        pad(c, 68, x, y, 260, 330)
        pad(c, 69, x, y, 270, 330)
    if k == "via2":
        pad(c, 69, x, y, 330, 370)
        pad(c, 70, x, y, 400, 620)


def save(c, name):
    lib = g.Library()
    lib.add(c)
    lib.write_gds(name + ".gds", timestamp=datetime.datetime(2000, 1, 1))


for pitch in [440, 460, 480]:
    for mode in ["old", "new"]:
        name = mode + str(pitch)
        c = g.Cell(name)
        for i in range(3):
            x = i * pitch
            for l, d in [(66, 170), (67, 170), (68, 150)]:
                pad(c, l, x, 0, d, d, 44)
            pad(c, 95, x, 0, 370, 410)
            if mode == "old":
                for l, w in [(66, 290), (67, 260), (68, 270), (69, 290)]:
                    pad(c, l, x, 0, w, w)
            else:
                stack(c, x, 0, "gate")
                stack(c, x, 0, "via")
        pad(c, 69, 0, 1500, 200, 200, 44)
        if mode == "old":
            pad(c, 69, 0, 1500, 340, 340)
            pad(c, 70, 0, 1500, 400, 400)
        else:
            stack(c, 0, 1500, "via2")
        save(c, name)
c = g.read_gds(str(prev / "front.gds")).top_level()[0]
for p in c.polygons:
    (a, b), (u, v) = p.bounding_box()
    x, y = round((a + u) * 500), round((b + v) * 500)
    w, h = round((u - a) * 1000), round((v - b) * 1000)
    if (
        p.datatype == 20
        and w == h
        and w
        in {
            66: [290, 300],
            67: [260, 290],
            68: [270, 280],
            69: [290, 340, 350],
            70: [400],
        }.get(p.layer, [])
    ):
        c.remove(p)
    if p.datatype == 44 and p.layer in (66, 68, 69):
        gate = any(
            q.layer == 95 and q.contain((x / 1000, y / 1000)) for q in c.polygons
        )
        stack(c, x, y, {66: "gate" if gate else "sd", 68: "via", 69: "via2"}[p.layer])
save(c, "front")
for pitch in (440, 460):
    name = "zig" + str(pitch)
    c = g.Cell(name)
    for i in range(5):
        x = i * pitch
        y = i % 2 * 600
        pad(c, 66, x, (y - 700) / 2, 150, y + 700)
        pad(c, 95, x, y, 370, 410)
        for l, d in [(66, 170), (67, 170), (68, 150)]:
            pad(c, l, x, y, d, d, 44)
        stack(c, x, y, "gate")
        stack(c, x, y, "via")
    save(c, name)
