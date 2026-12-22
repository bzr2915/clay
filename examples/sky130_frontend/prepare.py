"""Replay in a fresh directory. Python and EDA tools may run on separate hosts."""

import csv, sys, shutil, subprocess, json, re
from pathlib import Path

root = Path(__file__).resolve().parent
out = Path(sys.argv[1]).resolve()
out.mkdir()
if not __debug__:
    raise SystemExit("Enable assertions")
for i in (21, 22):
    rows = list(csv.DictReader((root / f"e{i}/all.csv").open()))
    assert len(rows) == {21: 192, 22: 128}[i]
    groups = {(r["group"], r["policy"]) for r in rows}
    assert len(groups) == len(rows) // 16
    for key in groups:
        batch = [r for r in rows if (r["group"], r["policy"]) == key]
        assert sorted(int(r["rank"]) for r in batch) == list(range(1, 17))
        for r in batch:
            a, b = map(float, (r["on"], r["op"]))
            assert (
                abs(a + b - float(r["total"])) < 0.001
                and abs(abs(a - b) - float(r["difference"])) < 0.001
            )
    print(i, len(rows), "archived rows checked")
for i in range(23, 27):
    d = out / f"e{i}"
    shutil.copytree(root / d.name, d)
    if i > 23:
        subprocess.run([sys.executable, "run.py"], cwd=d, check=True)
shutil.copy(root / "verify.sh", out)
