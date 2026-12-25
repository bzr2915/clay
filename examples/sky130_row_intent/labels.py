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
ports = top.shapes(l.layer(67, 5))
for name, p in zip("DS", sites):
    # Some SKY130A versions already label both ports with doports=1.
    existing = [s.text.trans.disp for s in ports.each() if s.is_text() and s.text.string == name]
    if existing:
        assert existing == [p], f"unexpected {name} port location or duplicate"
    else:
        ports.insert(k.Text(name, p.x, p.y))
l.write("labeled.gds")
