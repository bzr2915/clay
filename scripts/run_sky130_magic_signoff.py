#!/usr/bin/env python3
"""Run official SKY130 Magic DRC and Magic-extract + Netgen LVS in Docker.

This is an external-tool receipt runner. It copies no PDK files and writes all
reports into the caller's explicit work directory.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

IMAGE = "hpretl/iic-osic-tools:latest"
PDK_TECH = "/foss/pdks/sky130A/libs.tech"
MAGIC_RC = f"{PDK_TECH}/magic/sky130A.magicrc"
NETGEN_SETUP = f"{PDK_TECH}/netgen/sky130A_setup.tcl"


def _docker_mount(path: Path) -> str:
    return path.resolve().as_posix()


def _run(argv: list[str], *, log: Path, timeout: int) -> int:
    started = time.monotonic()
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    text = f"elapsed_seconds={time.monotonic() - started:.3f}\nexit={proc.returncode}\n"
    text += "--- stdout ---\n" + (proc.stdout or "") + "\n--- stderr ---\n" + (proc.stderr or "")
    log.write_text(text, encoding="utf-8")
    return int(proc.returncode)


def _magic_script(cell: str, *, mode: str, ports: tuple[str, ...] = ()) -> str:
    head = (
        "crashbackups stop\n"
        "gds read /work/layout.gds\n"
        f"load {cell}\n"
        "select top cell\n"
    )
    if mode == "drc":
        return head + """drc euclidean on
drc style drc(full)
drc check
drc catchup
set findings [drc listall why]
set fout [open /work/magic_drc.txt w]
set oscale [cif scale out]
set count 0
foreach {category boxes} $findings {
  puts $fout $category
  foreach box $boxes {
    puts $fout [format " %.9gum %.9gum %.9gum %.9gum" [expr {$oscale*[lindex $box 0]}] [expr {$oscale*[lindex $box 1]}] [expr {$oscale*[lindex $box 2]}] [expr {$oscale*[lindex $box 3]}]]
    incr count
  }
}
puts $fout "COUNT: $count"
close $fout
puts "MAGIC_DRC_COUNT=$count"
quit -noprompt
"""
    flat = f"{cell}_flat_signoff"
    if any(not re.fullmatch(r"[a-zA-Z0-9_./:+!\[\]-]+", p) for p in ports):
        raise ValueError("unsupported port identifier")
    # GDS text labels do not by themselves declare Magic ports.
    declare = "".join(f"findlabel {{{port}}}\nport make {i}\n" for i, port in enumerate(ports, 1))
    return head + f"""flatten {flat}
load {flat}
cellname delete {cell}
cellname rename {flat} {cell}
select top cell
box 0 0 0 0
{declare}select top cell
extract path /work/lvs_extract
extract no capacitance
extract no coupling
extract no resistance
extract no length
extract all
ext2spice lvs
ext2spice -p /work/lvs_extract -o /work/lvs_extract/{cell}.lvs.spice
puts "MAGIC_LVS_EXTRACT_COMPLETE"
quit -noprompt
"""


def _parse_drc(path: Path) -> dict:
    if not path.is_file():
        return {"pass": False, "count": None, "by_category": {}, "error": "report missing"}
    categories: dict[str, int] = {}
    count = None
    current = None
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("COUNT:"):
            count = int(line.split(":", 1)[1])
        elif line.endswith("um"):
            if current is not None:
                categories[current] = categories.get(current, 0) + 1
        else:
            current = line
    return {"pass": count == 0 and not categories, "count": count, "by_category": categories}


def _lvs_matched(log: str, report: str) -> bool:
    """Topology alone can match even when Netgen reports wrong widths."""
    text = log + "\n" + report
    return (re.search(r"(?m)^NETGEN_UNIQUE=1\s*$", log) is not None
            and ("Circuits match uniquely." in report or "Netlists match uniquely." in report)
            and "Cell pin lists are equivalent." in report
            and not re.search(r"property errors|do not match|failed pin matching|disconnected pin", text, re.I))


def _expanded_reference_text(path: Path, *, cell: str, pdk: str) -> str:
    """Expand m*nf MOS devices into physical fingers for learning layouts."""
    from clay.learning.netlist import parse_spice
    from clay.pdk.semantic import DEVICE_CLASS_TERMINALS, get_pack, require_deck

    pack = require_deck(get_pack(pdk))
    circuit = parse_spice(path.read_text(encoding="utf-8"), pack, top=cell)
    lines = [
        "* Clay LVS reference: one instance per physically drawn MOS finger",
        ".subckt " + circuit.name + " " + " ".join(circuit.ports),
    ]
    for index, device in enumerate(circuit.devices):
        terminals = " ".join(device.net(t) for t in DEVICE_CLASS_TERMINALS[device.cls])
        length = f"{device.l_nm / 1000:g}u"
        if device.cls == "mos":
            copies = device.nf * device.m
            per_finger_w = f"{(device.w_nm / device.nf) / 1000:g}u"
            for finger in range(copies):
                lines.append(
                    f"X{index}_{finger} {terminals} {device.model} "
                    f"W={per_finger_w} L={length}"
                )
        else:
            width = f"{device.w_nm / 1000:g}u"
            for copy in range(device.m):
                lines.append(
                    f"X{index}_{copy} {terminals} {device.model} "
                    f"W={width} L={length}"
                )
    lines.append(".ends " + circuit.name)
    return "\n".join(lines) + "\n"


def run_signoff(
    layout: Path,
    schematic: Path,
    work_dir: Path,
    *,
    cell: str,
    mode: str = "both",
    timeout: int = 900,
    expand_mos_fingers: bool = False,
    pdk: str = "sky130_1v8",
) -> dict:
    import klayout.db as db
    from clay.learning.circuit_library import sha256

    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", cell):
        raise ValueError("unsupported cell identifier")
    if mode not in ("drc", "lvs", "both") or pdk != "sky130_1v8":
        raise ValueError("invalid mode or unsupported SKY130 pack")
    work_dir.mkdir(parents=True, exist_ok=True)
    if any(work_dir.iterdir()):
        raise ValueError("signoff requires an empty work directory to exclude stale reports")
    layout_copy = work_dir / "layout.gds"
    schematic_copy = work_dir / "reference.spice"
    if layout.resolve() != layout_copy.resolve():
        shutil.copyfile(layout, layout_copy)
    gds = db.Layout()
    gds.read(str(layout_copy))
    if not any(top.name == cell and not top.bbox().empty() for top in gds.top_cells()):
        raise ValueError("requested cell is not a nonempty GDS top")
    if expand_mos_fingers:
        schematic_copy.write_text(
            _expanded_reference_text(schematic, cell=cell, pdk=pdk),
            encoding="utf-8",
        )
    elif schematic.resolve() != schematic_copy.resolve():
        shutil.copyfile(schematic, schematic_copy)
    work_dir = work_dir.resolve()
    mount = f"{_docker_mount(work_dir)}:/work"
    base = ["docker", "run", "--rm", "--network", "none", "-v", mount, IMAGE, "--skip"]
    receipt = {
        "schema": "clay.sky130-magic-signoff/v1",
        "cell": cell,
        "layout": str(layout),
        "layout_sha256": sha256(layout_copy),
        "reference_sha256": sha256(schematic_copy),
        "schematic": str(schematic),
        "reference_expanded_mos_fingers": bool(expand_mos_fingers),
        "tool_image": IMAGE,
        "drc": {"status": "NOT_RUN"},
        "lvs": {"status": "NOT_RUN"},
    }
    if mode in ("drc", "both"):
        tcl = work_dir / "drc.tcl"
        tcl.write_text(_magic_script(cell, mode="drc"), encoding="utf-8")
        code = _run(
            base + ["magic", "-dnull", "-noconsole", "-rcfile", MAGIC_RC, "/work/drc.tcl"],
            log=work_dir / "magic_drc.log",
            timeout=timeout,
        )
        parsed = _parse_drc(work_dir / "magic_drc.txt")
        parsed["exit_code"] = code
        log = (work_dir / "magic_drc.log").read_text(encoding="utf-8")
        parsed["pass"] = bool(code == 0 and parsed["pass"] and re.search(r"(?m)^MAGIC_DRC_COUNT=0\s*$", log))
        parsed["status"] = "PASS" if parsed["pass"] else "FAIL"
        receipt["drc"] = parsed
    if mode in ("lvs", "both"):
        from clay.learning.netlist import parse_spice
        from clay.pdk.semantic import get_pack

        circuit = parse_spice(schematic.read_text(encoding="utf-8"), get_pack(pdk), top=cell)
        top = gds.cell(cell)
        labels = {shape.text.string for i in gds.layer_indices()
                  for shape in top.shapes(i).each() if shape.is_text()}
        if not circuit.ports or set(circuit.ports) - labels:
            receipt["lvs"] = {"status": "FAIL", "error": "missing GDS port labels",
                              "missing": sorted(set(circuit.ports) - labels)}
            return receipt
        extract_dir = work_dir / "lvs_extract"
        extract_dir.mkdir()
        tcl = work_dir / "lvs.tcl"
        tcl.write_text(_magic_script(cell, mode="lvs", ports=circuit.ports), encoding="utf-8")
        extract_code = _run(
            base + ["magic", "-dnull", "-noconsole", "-rcfile", MAGIC_RC, "/work/lvs.tcl"],
            log=work_dir / "magic_lvs_extract.log",
            timeout=timeout,
        )
        extracted = extract_dir / f"{cell}.lvs.spice"
        extract_log = (work_dir / "magic_lvs_extract.log").read_text(encoding="utf-8")
        if (extract_code != 0 or "MAGIC_LVS_EXTRACT_COMPLETE" not in extract_log
                or not extracted.is_file() or not extracted.stat().st_size):
            receipt["lvs"] = {"status": "FAIL", "magic_extract_exit_code": extract_code,
                              "error": "Magic extraction incomplete"}
            return receipt
        netgen_tcl = (
            f"lvs {{/work/lvs_extract/{cell}.lvs.spice {cell}}} "
            f"{{/work/reference.spice {cell}}} "
            f"{{{NETGEN_SETUP}}} /work/netgen_lvs.out -json\n"
            "set unique [verify unique]\n"
            'puts "NETGEN_UNIQUE=$unique"\n'
        )
        (work_dir / "netgen.tcl").write_text(netgen_tcl, encoding="utf-8")
        netgen_code = _run(
            base + ["netgen", "-batch", "source", "/work/netgen.tcl"],
            log=work_dir / "netgen.log",
            timeout=timeout,
        )
        output_path = work_dir / "netgen_lvs.out"
        output = output_path.read_text(encoding="utf-8", errors="replace") if output_path.is_file() else ""
        unique = _lvs_matched((work_dir / "netgen.log").read_text(encoding="utf-8"), output)
        receipt["lvs"] = {
            "status": "PASS" if extract_code == 0 and netgen_code == 0 and unique else "FAIL",
            "magic_extract_exit_code": extract_code,
            "netgen_exit_code": netgen_code,
            "unique_match": unique,
            "report_path": str(output_path),
            "report_bytes": output_path.stat().st_size if output_path.is_file() else 0,
        }
    return receipt


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", required=True, type=Path)
    parser.add_argument("--schematic", required=True, type=Path)
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--cell", default="adc_comp_latch")
    parser.add_argument("--mode", choices=("drc", "lvs", "both"), default="both")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--expand-mos-fingers", action="store_true")
    parser.add_argument("--pdk", default="sky130_1v8")
    args = parser.parse_args(argv)
    receipt = run_signoff(
        args.layout,
        args.schematic,
        args.work_dir,
        cell=args.cell,
        mode=args.mode,
        timeout=args.timeout,
        expand_mos_fingers=args.expand_mos_fingers,
        pdk=args.pdk,
    )
    out = args.work_dir / "signoff_receipt.json"
    out.write_text(json.dumps(receipt, indent=2, ensure_ascii=False), encoding="utf-8")
    ok = all(
        (receipt[part]["status"] == "PASS")
        for part in ("drc", "lvs")
        if args.mode == "both" or args.mode == part
    )
    print(f"DRC: {receipt['drc']['status']}  LVS: {receipt['lvs']['status']}")
    print(out)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
