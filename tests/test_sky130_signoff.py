from __future__ import annotations

import importlib.util
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "run_sky130_magic_signoff.py"
SPEC = importlib.util.spec_from_file_location("sky130_magic_signoff", MODULE_PATH)
assert SPEC and SPEC.loader
signoff = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = signoff
SPEC.loader.exec_module(signoff)


def test_magic_drc_parser_counts_each_box_by_category(tmp_path):
    report = tmp_path / "drc.txt"
    report.write_text(
        "rule one\n"
        " 0.1um 0.2um 0.3um 0.4um\n"
        " 0.5um 0.6um 0.7um 0.8um\n"
        "rule two\n"
        " 1um 2um 3um 4um\n"
        "COUNT: 3\n",
        encoding="utf-8",
    )
    parsed = signoff._parse_drc(report)
    assert parsed == {
        "pass": False,
        "count": 3,
        "by_category": {"rule one": 2, "rule two": 1},
    }


def test_magic_scripts_tighten_full_drc_and_flat_lvs_extraction():
    drc = signoff._magic_script("cell", mode="drc")
    lvs = signoff._magic_script("cell", mode="lvs")
    assert "drc style drc(full)" in drc
    assert "drc check" in drc
    assert "flatten cell_flat_signoff" in lvs
    assert "cellname rename cell_flat_signoff cell" in lvs
    assert "ext2spice -p /work/lvs_extract -o /work/lvs_extract/cell.lvs.spice" in lvs
