from pathlib import Path
import sys

import klayout.db as db

sys.path.insert(0, str(Path(__file__).parent))
from test_circuit_primitives import PASSIVE, SKY, _library  # noqa: E402

from clay.learning import circuit_generate as cg  # noqa: E402
from clay.learning.netlist import parse_spice  # noqa: E402
from clay.learning.symmetry import netlist_symmetry  # noqa: E402


def _row_for_class(circuit, cls):
    assembled = cg.assemble(
        circuit,
        _library(),
        SKY,
        fold_target=None,
        axis="vertical",
        symmetry=netlist_symmetry(circuit),
    )
    unit = next(item for item in assembled["units"]
                if item.cls == cls and item.mirror_of is None)
    return assembled["rows"][unit.name]


def test_sky130_gate_contact_has_directional_poly_enclosure_and_pdiff_clearance():
    circuit = parse_spice(PASSIVE, SKY)
    row = _row_for_class(circuit, "mos")
    poly = row["regions"]["poly"]
    contact = row["regions"]["contact"]
    active = row["regions"]["active"]
    gate_cuts = contact.inside(poly)
    assert gate_cuts.count() > 0
    for cut in gate_cuts.each():
        b = cut.bbox()
        horizontal = db.Box(b.left - 80, b.bottom, b.right + 80, b.top)
        vertical = db.Box(b.left, b.bottom - 80, b.right, b.top + 80)
        assert (db.Region(horizontal) - poly).is_empty() or (db.Region(vertical) - poly).is_empty()
        assert gate_cuts.separation_check(active, 235).count() == 0


def test_sky130_varactor_well_encloses_all_drawn_gate_poly():
    circuit = parse_spice(PASSIVE, SKY)
    row = _row_for_class(circuit, "cap_var")
    poly = row["regions"]["poly"]
    well = row["regions"]["nwell"]
    assert not poly.is_empty() and not well.is_empty()
    assert (poly - well).is_empty()
    assert (poly.sized(150) - well).is_empty()
