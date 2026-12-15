"""ngspice TT adapter. Bind the same MOS names, units and corners as Clay's DC sweeps."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
GYM = Path(os.environ.get("ANALOGGYM_ROOT", ROOT / "refProject/AnalogGym")).resolve()
SPICE = shutil.which("ngspice_con") or shutil.which("ngspice")
BUDGET_S = 45  # per deck, including model loading
LENGTHS = (0.35, 0.5, 1.0, 2.0)
PDKS = ("sky130", "gf180mcu")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def config():
    sys.path.insert(0, str(ROOT / "tools/pdk_lut_generator"))
    os.environ.setdefault("CLAY_PDK_PATH", str(GYM / "PDK/sky130_pdk"))
    os.environ.setdefault("CLAY_GF180MCU_PATH", str(GYM / "PDK/gf180mcu_pdk"))
    import run_ngspice_sweep as sweep

    result = {}
    for pdk in PDKS:
        cfg = sweep._PDK_CONFIGS[pdk]()
        corner = cfg.corner_file_resolver("tt")
        decks = {}
        for kind in ("pmos", "nmos"):
            for length in LENGTHS:
                deck = sweep._build_deck(
                    kind,
                    cfg.class_to_subckt[kind],
                    length * 1e-6,
                    corner,
                    cfg.device_classes[kind]["polarity"],
                    Path("dc.dat"),
                    cfg,
                )
                prefix, body = deck.split("X1 D G S B ")
                decks[kind, length] = "X1 D G S B " + body
        header = prefix.split("\n", 1)[1] + ".temp 27\n"
        if pdk == "gf180mcu":
            # design.ngspice enables both statistical switches by default.
            header += ".param sw_stat_global=0 sw_stat_mismatch=0\n"
        result[pdk] = (cfg, header, decks)
    return result


def simulate(header, body, files):
    """Run in an empty working directory. Only accept complete, fresh numerical data."""
    deck = "* analog_design TT\n" + header + body
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / ".spiceinit").write_text("set num_threads=1\n")
        (path / "run.cir").write_bytes(deck.encode())
        r = subprocess.run(
            [SPICE, "-b", "run.cir"],
            cwd=path,
            stdout=subprocess.PIPE,
            env=dict(os.environ, OMP_NUM_THREADS="1", OMP_THREAD_LIMIT="1"),
            stderr=subprocess.STDOUT,
            timeout=BUDGET_S,
        )
        log = r.stdout.decode(errors="replace")
        if (
            r.returncode
            or re.search(
                r"(?im)^\s*(?:fatal|error)|simulation\(s\) aborted|timestep too small",
                log,
            )
            or not all((path / name).is_file() for name in files)
        ):
            raise RuntimeError(log[-1800:] + "\n" + body[-550:])
        return {name: (path / name).read_bytes() for name in files}


def extract(kind, length, raw):
    from run_ngspice_sweep import _parse_wrdata_csv

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "dc.dat"
        path.write_bytes(raw)
        points = _parse_wrdata_csv(path, 1 if kind == "nmos" else -1)
    rows = []
    for gs, ds, current, gm in points:
        if current > 1e-12 and gm > 0:
            rows.append(
                dict(
                    device=kind,
                    L_um=length,
                    W_um=1,
                    VGS_abs_V=round(gs, 5),
                    VDS_abs_V=round(ds, 5),
                    Id_A=current,
                    gm_S=gm,
                    gm_Id_per_V=gm / current,
                    Id_W_A_per_um=current,
                )
            )
    return rows
