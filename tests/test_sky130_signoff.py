from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import pytest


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
    lvs = signoff._magic_script("cell", mode="lvs", ports=("inp", "inn"))
    assert "drc style drc(full)" in drc
    assert "drc check" in drc
    assert "flatten cell_flat_signoff" in lvs
    assert "cellname rename cell_flat_signoff cell" in lvs
    assert lvs.index("box 0 0 0 0") < lvs.index("findlabel")
    assert "findlabel {inp}\nport make 1\nfindlabel {inn}\nport make 2" in lvs
    assert lvs.index("port make 2") < lvs.index("extract all")
    with pytest.raises(ValueError, match="port identifier"):
        signoff._magic_script("cell", mode="lvs", ports=("bad}",))
    assert "ext2spice -p /work/lvs_extract -o /work/lvs_extract/cell.lvs.spice" in lvs


def test_netgen_topology_match_with_property_error_is_not_lvs():
    report = "Netlists match uniquely.\nCell pin lists are equivalent.\n"
    log = "NETGEN_UNIQUE=1\n"
    assert signoff._lvs_matched(log, report)
    assert not signoff._lvs_matched(log, report + "The following cells had property errors:")
    assert not signoff._lvs_matched(log + "Property errors were found", report)
    assert not signoff._lvs_matched("NETGEN_UNIQUE=10", report)
    assert not signoff._lvs_matched(log, "Netlists match uniquely.")


def test_signoff_rejects_old_outputs_or_missing_gds_top(tmp_path):
    import klayout.db as db

    old = tmp_path / "old"
    old.mkdir()
    (old / "magic_drc.txt").write_text("COUNT: 0\n")
    gds = tmp_path / "input.gds"
    ref = tmp_path / "ref.spice"
    with pytest.raises(ValueError, match="empty work directory"):
        signoff.run_signoff(gds, ref, old, cell="cell")
    layout = db.Layout()
    layout.create_cell("other").shapes(layout.layer(68, 20)).insert(db.Box(0, 0, 500, 500))
    layout.write(str(gds))
    with pytest.raises(ValueError, match="GDS top"):
        signoff.run_signoff(gds, ref, tmp_path / "fresh", cell="cell")
