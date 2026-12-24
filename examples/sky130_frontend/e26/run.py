from pathlib import Path
import json, gdstk as g, shutil

prev = Path(__file__).resolve().parent.parent / "e25"
shutil.copy(prev / "front.gds", "front.gds")
src = json.loads((prev / "source.json").read_bytes())["devices"]
lines = ["* expanded from source", " .subckt FRONT inp inn on op net2 VDD VSS".strip()]
for t in src:
    nodes = " ".join(t[k].split("/")[-1] for k in "dgsb")
    for i in range(t["nf"] * t["m"]):
        lines.append(
            f"X{t['id'].split('/')[-1]}_{i} {nodes} {t['model']} w={t['w'] / t['nf']} l={t['l']}"
        )
Path("source.spice").write_text("\n".join(lines + [".ends", ""]))
c = g.read_gds("front.gds").cells[0]
c.name = "SPLIT"
cuts = [
    p
    for p in c.polygons
    if p.layer == 67
    and p.datatype == 44
    and abs(p.points[:, 0].mean()) > 2.15
    and min(abs(p.points[:, 1].mean() - y) for y in (0, 2.4, -2.7)) < 0.01
    and abs(p.points[:, 0].mean()) < 2.4
]
assert len(cuts) == 6
c.remove(*cuts)
lib = g.Library()
lib.add(c)
lib.write_gds("split.gds")
Path("width.spice").write_text(
    Path("source.spice").read_text().replace("w=0.5", "w=1.5", 1)
)
