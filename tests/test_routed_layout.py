from __future__ import annotations

from pathlib import Path

import klayout.db as db
import pytest

from clay.layout.tech import LayoutTech
from clay.learning.routed_layout import (
    _add_high_fanout_rings,
    connectivity_audit,
    prepare_layout_for_routing,
)
from clay.pdk.semantic import get_pack


SKY = get_pack("sky130_1v8")


def _li1_pad(layout: db.Layout, top: db.Cell, net: str, cx: int, cy: int) -> None:
    li1 = layout.layer(*SKY.layers["metal1"])
    label = layout.layer(*SKY.annotation_layers["metal1"])
    top.shapes(li1).insert(db.Box(cx - 165, cy - 165, cx + 165, cy + 165))
    top.shapes(label).insert(db.Text(net, db.Trans(cx, cy)))


def test_prepare_adds_rule_sized_mcon_and_met1_landings():
    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("two_pads")
    _li1_pad(layout, top, "A", 1000, 1000)
    _li1_pad(layout, top, "B", 6000, 1000)
    tech = LayoutTech.resolve("sky130")

    prep = prepare_layout_for_routing(layout, SKY, tech)
    assert prep.landing_count == 2
    assert prep.report["net_count"] == 2
    assert prep.report["pin_count"] == 2
    assert sorted(prep.pins_by_net) == ["A", "B"]
    assert all(pin.layer == tech.metal_key(1) for pins in prep.pins_by_net.values() for pin in pins)
    assert db.Region(top.begin_shapes_rec(layout.layer(67, 44))).count() == 2
    assert db.Region(top.begin_shapes_rec(layout.layer(68, 20))).count() == 2
    min_area = tech.rules.rule_for("met1").min_area.value
    landings = list(db.Region(top.begin_shapes_rec(layout.layer(68, 20))).each())
    assert all(poly.area() >= min_area for poly in landings)
    # met1 must enclose the met1-to-met2 via with the rule's 85 nm margin.
    assert all(poly.bbox().width() == 320 and poly.bbox().height() == 320 for poly in landings)


def test_connectivity_audit_checks_independent_metal_and_via_graph():
    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("connectivity")
    _li1_pad(layout, top, "A", 1000, 1000)
    _li1_pad(layout, top, "A", 5000, 1000)
    _li1_pad(layout, top, "B", 9000, 1000)
    tech = LayoutTech.resolve("sky130")
    prepare_layout_for_routing(layout, SKY, tech)
    # External met1 wire joins only the two A landings.
    top.shapes(layout.layer(68, 20)).insert(db.Box(1000, 930, 5000, 1070))
    audit = connectivity_audit(layout, SKY, tech)
    assert audit["passed"] is True
    assert audit["shorts"] == []
    assert audit["open_nets"] == []

    # A second met1 bridge touching B creates an A-B short.
    top.shapes(layout.layer(68, 20)).insert(db.Box(5000, 930, 9000, 1070))
    shorted = connectivity_audit(layout, SKY, tech)
    assert shorted["passed"] is False
    assert ["A", "B"] in shorted["shorts"]


def test_high_fanout_rings_are_nested_by_fanout_without_net_name_literals():
    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("ring_core")
    for i in range(14):
        _li1_pad(layout, top, "high", 1000 + i * 500, 1000)
    for i in range(13):
        _li1_pad(layout, top, "second", 1000 + i * 500, 3000)
    tech = LayoutTech.resolve("sky130")
    prep = prepare_layout_for_routing(layout, SKY, tech)
    rails, report = _add_high_fanout_rings(layout, prep.pins_by_net, tech, threshold=12)

    assert set(rails) == {"high", "second"}
    assert report["layer"] == list(tech.metal_key(4))
    assert report["width_nm"] >= 2 * tech.rules.rule_for("met4").min_width.value
    high = report["nets"]["high"]["outer_bbox_nm"]
    second = report["nets"]["second"]["outer_bbox_nm"]
    assert high[0] > second[0] and high[2] < second[2]
    assert high[1] > second[1] and high[3] < second[3]


def test_audit_rejects_empty_and_unlanded_labels():
    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("dangling")
    tech = LayoutTech.resolve("sky130")
    assert not connectivity_audit(layout, SKY, tech)["passed"]
    _li1_pad(layout, top, "A", 1000, 1000)
    labels = top.shapes(layout.layer(*SKY.annotation_layers["metal1"]))
    labels.insert(db.Text("B", db.Trans(6000, 1000)))
    audit = connectivity_audit(layout, SKY, tech)
    assert not audit["passed"] and audit["unresolved_labels"][0]["net"] == "B"
    layout.dbu = 0.01
    with pytest.raises(ValueError, match="dbu"):
        prepare_layout_for_routing(layout, SKY, tech)


def test_gds_caller_keeps_source_policy_and_audits_reopened_output(tmp_path, monkeypatch):
    from clay.layout.route.engine import RoutedCell
    from clay.layout.route.engine_gridless import GridlessEngine
    from clay.learning import routed_layout as adapter

    name = "FiveTransistorOTA"
    source = tmp_path / "design.clay"
    base = Path(__file__).resolve().parents[1] / "benchmarks/sky130/five_t_ota/source/design.clay"
    source.write_text(base.read_text(encoding="utf-8") + """
policy test_policy {
  @route_policy(engine=gridless, time_budget_sec=37, max_iters=9,
                via_redundancy=2, max_expansions=123456, prefer_target_search=on);
}
flow FiveTransistorOTA { pdk 'sky130'; steps (compile, layout); layout=generic; policy=test_policy; }
""", encoding="utf-8")
    layout = db.Layout()
    layout.dbu = 0.001
    _li1_pad(layout, layout.create_cell(name), "A", 1000, 1000)
    original = tmp_path / "placed.gds"
    output = tmp_path / "out.gds"
    layout.write(str(original))

    def route(engine, *args, **kwargs):
        assert engine.via_redundancy == 2 and engine.prefer_target_search
        assert engine.time_budget_sec == 37 and engine.max_expansions == 123456
        return RoutedCell()

    def lose_labels(layout, path):
        layout.top_cell().shapes(layout.layer(*SKY.annotation_layers["metal1"])).clear()
        layout.write(str(path))

    monkeypatch.setattr(GridlessEngine, "route", route)
    monkeypatch.setattr(adapter, "_write_deterministic", lose_labels)
    with pytest.raises(ValueError, match="cannot override"):
        adapter.route_learning_layout(original, output, pack=SKY, clay_source=source, via_redundancy=1)
    report = adapter.route_learning_layout(original, output, pack=SKY, clay_source=source)
    assert report["engine"]["parameters"]["max_iters"] == 9
    assert report["engine"]["parameters"]["via_redundancy"] == 2
    assert report["independent_connectivity"]["passed"] is False
    assert report["independent_connectivity"]["source_labels_preserved"] is False


def test_standalone_gds_uses_registry_for_explicit_pathfinder_options():
    from clay.learning.routed_layout import _selected_engine

    engine, config = _selected_engine("demo", "sky130", None, "pathfinder", max_iters=11)
    assert config["name"] == "pathfinder"
    assert engine.max_iters == config["parameters"]["max_iters"] == 11
    assert config["parameters"]["widen"] is True
