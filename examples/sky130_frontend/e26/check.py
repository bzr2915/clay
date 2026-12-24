from pathlib import Path
from collections import Counter
import re


def read(file):
    return Path(file).read_text()


def devices(file):
    out = Counter()
    for line in read(file + ".spice").splitlines():
        if line.startswith("X"):
            _, a, g, b, body, m, *params = line.split()
            sizes = dict(k.split("=") for k in params)
            out[m, g, body, *sorted((a, b)), float(sizes["w"]), float(sizes["l"])] += 1
    return out


a = devices("FRONT")
assert a == devices("source") and sum(a.values()) == 30
assert sum((a - devices("SPLIT")).values()) == 6
assert read("FRONT.txt").count("device missing") == 6
assert "SPLIT: " not in read("magic.log")
assert "Cell pin lists are equivalent" in read("FRONT.lvs")
# Netgen can put the verdict on the next line and print diagnostics
# only in the comparison report. Check both streams for errors.
front = read("FRONT.log") + "\n" + read("FRONT.lvs")
assert re.search(r"(?im)^(?:Final )?result:\s*Circuits match uniquely\.\s*$", front)
assert "property errors" not in front.lower()
assert "Netlists do not match" in read("SPLIT.log") + read("SPLIT.lvs")
assert "property errors" in (read("width.log") + read("width.lvs")).lower()

pins = set("inp inn on op net2 VDD VSS".split())
for file in ("source.spice", "FRONT.spice"):
    (header,) = [
        line.split()[2:]
        for line in read(file).splitlines()
        if line.lower().startswith(".subckt ")
    ]
    assert len(header) == 7 and set(header) == pins
for pin in pins:
    assert re.search(rf"^\s*{pin}\s*\|\s*{pin}\s*$", read("FRONT.lvs"), re.M)
assert read("FRONT.txt").count("connecting remainder to node in_stage_net1") == 4
assert read("FRONT.txt").count("connecting remainder to node VDD") == 2
print("PASS: 30 fingers, 7 ports, local LVS, open and width controls")
