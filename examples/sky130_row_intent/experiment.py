import os
from pathlib import Path
import json, sys, os, subprocess, uuid

base = Path(__file__).resolve().parent
os.chdir(base)
cfg = json.loads(Path("resolved.json").read_bytes())


from decimal import Decimal


def declare(seq, shift, members):
    widths = {Decimal(str(t["w"])) * 1000 / t["nf"] for t in members}
    if len(widths) != 1 or any(not w.is_finite() or w <= 0 or w % 10 for w in widths):
        raise ValueError(
            "positive uniform width required; centered edges must align to 5 nm grid"
        )
    if (
        any(
            t["nf"] <= 0
            or t["l"] != 0.15
            or t["model"] != "sky130_fd_pr__nfet_01v8_lvt"
            for t in members
        )
        or cfg["pitch_nm"] != 440
    ):
        raise ValueError("unsupported unit dimensions or model")
    if shift < 0 or shift % 5:
        raise ValueError("invalid output clearance")
    dev = {t["id"].split("/")[-1]: t for t in members}
    roles = dict(zip("ABab", ["XM3", "XM4", "XM3_DUMMY", "XM4_DUMMY"]))
    assert all(seq.count(t) == dev[n]["nf"] for t, n in roles.items())
    row = [dev[roles[t]] for t in seq]
    (common,) = {q["s"] for q in row}
    cols = [common]
    for t in row:
        pair = [t["s"], t["d"]]
        pair.remove(cols[-1])
        cols.extend(pair)
    return dict(
        rows=dict(
            input=dict(
                members=members,
                owners=[q["id"] for q in row],
                gates=[q["g"] for q in row],
                columns=cols,
                left_net=common,
                pitch_nm=cfg["pitch_nm"],
                shift=shift,
                seq=seq,
            )
        )
    )


root = base / ("trial_" + uuid.uuid4().hex[:8])
root.mkdir()
(root / "decisions.json").write_bytes(Path("decisions.json").read_bytes())
if not cfg["cases"]:
    (root / "summary.csv").write_text("case,observed,delta_nm\n")
    Path("latest").write_text(root.name)
    sys.exit(0)
from concurrent.futures import ThreadPoolExecutor


def generate(item):
    name, (seq, width) = item
    members = []
    for t in cfg["members"]:
        nf = 1 if t["id"].endswith("_DUMMY") else seq.count("A")
        members.append(dict(t, nf=nf, w=width * nf / 1000))
    shift = 0

    work = root / name
    work.mkdir()
    (work / "declaration.json").write_text(
        json.dumps(declare(seq, shift, members), indent=2)
    )
    with (work / "build.log").open("wb") as log:
        subprocess.run(
            [sys.executable, "-B", str(base / "produce.py")],
            cwd=work,
            check=True,
            stdout=log,
            stderr=log,
        )
    print(name, "built", flush=True)


with ThreadPoolExecutor(3) as pool:
    list(pool.map(generate, cfg["cases"].items()))
subprocess.run(
    [*(["wsl","-d","Ubuntu","--"] if os.name=="nt" else []),"bash", "../test.sh", *cfg["cases"]],
    cwd=root,
    check=True,
)
subprocess.run([sys.executable, "-B", str(base / "audit.py")], cwd=root, check=True)
Path("latest").write_text(root.name)
