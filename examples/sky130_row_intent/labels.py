from run import *
import klayout.db as k

l = k.Layout()
l.read("d1.gds")
top = l.top_cell()


def region(j):
    return k.Region(top.begin_shapes_rec(l.layer(j, 20))).merged()


# Clay 440 unit convention: D on left, S on right. Measure LI inside diffusion.
sites = sorted(
    [p.bbox().center() for p in (region(67) & region(65)).merged().each()],
    key=lambda p: p.x,
)
assert len(sites) == 2
for name, p in zip("DS", sites):
    top.shapes(l.layer(67, 5)).insert(k.Text(name, p.x, p.y))
l.write("labeled.gds")
