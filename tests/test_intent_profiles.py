from __future__ import annotations

import copy
from pathlib import Path

import pytest

from clay.learning.intent_profiles import (
    COMPARATOR_GUIDED_V1,
    apply_intent_profile,
    comparator_topology_evidence,
    profile_relations,
)
from clay.learning import circuit_cli
from clay.learning.netlist import parse_spice
from clay.learning.relations import relation_effects
from clay.pdk.semantic import get_pack


SKY = get_pack("sky130_1v8")


def _base_library():
    return {
        "schema": "clay.circuit-primitives.v1",
        "relations": {
            "mirror_pairs": {"decision": "enforce"},
            "mirror_axis": {"decision": "free"},
        },
        "contact_policies": {},
    }


COMPARATOR = """.subckt test_comp sig_a sig_b out_a out_b hi lo
M1 n_a sig_a tail lo nfet_01v8 W=4 L=0.15 nf=2
M2 n_b sig_b tail lo nfet_01v8 W=4 L=0.15 nf=2
M3 out_a out_b lo lo nfet_01v8 W=2 L=0.15 nf=1
M4 out_b out_a lo lo nfet_01v8 W=2 L=0.15 nf=1
M5 out_a out_b hi hi pfet_01v8 W=2 L=0.15 nf=1
M6 out_b out_a hi hi pfet_01v8 W=2 L=0.15 nf=1
.ends
"""


def test_profile_detection_is_name_free_and_requires_both_comparator_motifs():
    circuit = parse_spice(COMPARATOR, SKY)
    evidence = comparator_topology_evidence(circuit)
    assert evidence["eligible"] is True
    assert ["M3", "M4"] in evidence["cross_coupled_pairs"]
    assert ["M1", "M2"] in evidence["differential_input_pairs"]

    ota = """.subckt plain_ota inp inn out hi lo
M1 out inn tail lo nfet_01v8 W=4 L=0.15 nf=2
M2 drain inp tail lo nfet_01v8 W=4 L=0.15 nf=2
M3 out out hi hi pfet_01v8 W=2 L=0.15 nf=1
M4 drain out hi hi pfet_01v8 W=2 L=0.15 nf=1
.ends
"""
    assert comparator_topology_evidence(parse_spice(ota, SKY))["eligible"] is False


def test_profile_fills_only_unset_relations_without_mutating_library():
    circuit = parse_spice(COMPARATOR, SKY)
    base = _base_library()
    before = copy.deepcopy(base)
    plan = apply_intent_profile(base, circuit, COMPARATOR_GUIDED_V1)

    assert base == before
    assert plan.name == COMPARATOR_GUIDED_V1
    assert plan.applied_relations == (
        "diff_pair_pattern",
        "mirror_pair_proximity",
        "net_proximity",
    )
    assert plan.preserved_relations == ()
    assert plan.library["relations"]["diff_pair_pattern"] == {"decision": "common_centroid"}
    assert plan.library["relations"]["mirror_pair_proximity"]["decision"] == "soft"
    assert plan.library["relations"]["net_proximity"]["decision"] == "hpwl"
    effects = relation_effects(plan.library)
    assert effects.diff_pair_pattern == "common_centroid"
    assert effects.mirror_pair_proximity == "soft"
    assert effects.net_proximity == "hpwl"
    assert plan.report()["evidence"]["eligible"] is True


def test_jku_latch_alone_is_not_a_differential_comparator():
    path = (Path(__file__).resolve().parents[1] / "data/comparator_learning_v1/test"
            / "sky130_jku_sar_adc1_adc_comp_latch/spice/adc_comp_latch.sch.spice")
    text = path.read_text(encoding="utf-8")
    latch = parse_spice(text, SKY, top="adc_nor_latch")
    assert comparator_topology_evidence(latch)["cross_coupled_pairs"]
    with pytest.raises(ValueError, match="topology check failed"):
        apply_intent_profile(_base_library(), latch, COMPARATOR_GUIDED_V1)
    full = parse_spice(text, SKY, top="adc_comp_latch")
    plan = apply_intent_profile(_base_library(), full, COMPARATOR_GUIDED_V1)
    assert plan.evidence["differential_input_pairs"] == [["x1/XM3", "x1/XM4"]]


def test_explicit_user_relations_win_over_profile_defaults():
    circuit = parse_spice(COMPARATOR, SKY)
    base = _base_library()
    base["relations"]["mirror_pair_proximity"] = {"decision": "off"}
    base["relations"]["net_proximity"] = {"decision": "off"}
    plan = apply_intent_profile(base, circuit, COMPARATOR_GUIDED_V1)

    assert plan.applied_relations == ("diff_pair_pattern",)
    assert plan.preserved_relations == ("mirror_pair_proximity", "net_proximity")
    assert plan.library["relations"]["mirror_pair_proximity"] == {"decision": "off"}
    assert plan.library["relations"]["net_proximity"] == {"decision": "off"}
    assert base["relations"].get("diff_pair_pattern") is None


def test_profile_refuses_non_comparator_topology_and_unknown_names():
    inverter = """.subckt inv a y hi lo
M1 y a hi hi pfet_01v8 W=2 L=0.15 nf=1
M2 y a lo lo nfet_01v8 W=1 L=0.15 nf=1
.ends
"""
    with pytest.raises(ValueError, match="topology check failed"):
        apply_intent_profile(_base_library(), parse_spice(inverter, SKY), COMPARATOR_GUIDED_V1)
    with pytest.raises(ValueError, match="unknown intent profile"):
        profile_relations("not_a_profile")


def test_circuit_cli_generate_plumbs_intent_profile(monkeypatch, tmp_path):
    import clay.decision.core as decision_core

    netlist = tmp_path / "target.spice"
    netlist.write_text(COMPARATOR, encoding="utf-8")
    output = tmp_path / "layout.gds"
    seen = {}

    monkeypatch.setattr(circuit_cli, "require_deck", lambda pack: pack)

    def fake_coordinate(circuit, library, pack, path, **kwargs):
        seen["relations"] = copy.deepcopy(library["relations"])
        return {"cell": circuit.name}

    monkeypatch.setattr(decision_core, "coordinate", fake_coordinate)
    result = circuit_cli.generate(
        str(netlist),
        "sky130_1v8",
        _base_library(),
        str(output),
        intent_profile=COMPARATOR_GUIDED_V1,
        log=lambda *_: None,
    )

    assert seen["relations"]["net_proximity"]["decision"] == "hpwl"
    assert result["intent_profile"]["name"] == COMPARATOR_GUIDED_V1
    assert result["intent_profile"]["applied_relations"] == [
        "diff_pair_pattern",
        "mirror_pair_proximity",
        "net_proximity",
    ]
