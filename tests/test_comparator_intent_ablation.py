from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import sys

import klayout.db as db


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "run_comparator_intent_ablation.py"
SPEC = importlib.util.spec_from_file_location("comparator_intent_ablation", MODULE_PATH)
assert SPEC and SPEC.loader
ablation = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ablation
SPEC.loader.exec_module(ablation)

from clay.learning.netlist import Device, FlatCircuit  # noqa: E402
from clay.learning.intent_profiles import (  # noqa: E402
    COMPARATOR_GUIDED_V1,
    profile_relations,
)
from clay.pdk.semantic import get_pack  # noqa: E402


def _library():
    return {
        "schema": "clay.circuit-primitives.v1",
        "relations": {"mirror_pairs": {"decision": "enforce"}},
        "contact_policies": {},
    }


def test_case_library_is_independent_and_preserves_baseline():
    base = _library()
    before = copy.deepcopy(base)
    matching = ablation.case_library(base, "matching")
    combined = ablation.case_library(base, "combined")
    baseline = ablation.case_library(base, "baseline")

    assert base == before
    assert baseline["relations"] == before["relations"]
    assert matching["relations"]["diff_pair_pattern"] == {"decision": "common_centroid"}
    assert "routing_channel" not in matching["relations"]
    assert combined["relations"]["guard_ring"]["decision"] == "full"
    assert combined["relations"]["signal_flow"]["decision"] == "left_to_right"


def test_signal_hop_metric_is_a_label_bbox_proxy_and_excludes_global_net():
    pack = get_pack("sky130_1v8")
    layout = db.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("small")
    texts = layout.layer(*pack.annotation_layers["metal1"])
    for net, x, y in (
        ("out", 100, 200),
        ("out", 1300, 600),
        ("in", 0, 0),
        ("in", 500, 800),
        ("VDD", 0, 0),
        ("VDD", 9000, 9000),
    ):
        top.shapes(texts).insert(db.Text(net, db.Trans(x, y)))
    circuit = FlatCircuit(
        name="small",
        ports=("VDD", "in", "out"),
        devices=(
            Device("M1", "mos", "nfet", {"d": "out", "g": "in", "s": "VDD", "b": "VDD"}, 1000, 150),
            Device("M2", "mos", "nfet", {"d": "out", "g": "in", "s": "VDD", "b": "VDD"}, 1000, 150),
        ),
        pdk=pack.pdk_id,
    )

    metrics = ablation.signal_hop_metrics(layout, circuit, pack, max_local_fanout=1)
    assert metrics["metric"] == "terminal-label-bbox-hpwl"
    assert metrics["local_signal_nets"] == 0
    assert metrics["global_hpwl_nm"] == 20_900

    local = ablation.signal_hop_metrics(layout, circuit, pack, max_local_fanout=2)
    by_net = {row["net"]: row for row in local["nets"]}
    assert by_net["out"]["label_bbox_hpwl_nm"] == 1600
    assert by_net["in"]["label_bbox_hpwl_nm"] == 1300
    assert by_net["VDD"]["class"] == "global"
    assert local["local_signal_hpwl_nm"] == 2900
    assert local["local_anchor_coverage"] == 1.0


def test_markdown_summary_states_placement_only_scope():
    summary = {
        "sample": {"id": "sample", "pdk": "sky130_1v8"},
        "generated_utc": "2026-01-01T00:00:00+00:00",
        "settings": {"quick_seconds": 5.0, "final_seconds": 15.0, "workers": 4},
        "cases": [{
            "id": "baseline",
            "status": "PASS",
            "generation": {
                "area_nm2": 1_000_000,
                "verification_check_count": 50,
                "coordinator_proven_optimal_in_scope": True,
            },
            "measurements": {"signal_hop": {
                "local_signal_hpwl_nm": 2000,
                "local_signal_nets_with_two_anchors": 1,
                "local_signal_nets": 1,
            }},
            "delta_from_baseline_pct": {"area": 0.0, "local_signal_hpwl": 0.0},
        }],
    }
    text = ablation.markdown_summary(summary)
    assert "placement-only" in text
    assert "not wirelength" in text
    assert "official DRC/LVS" in text
    assert "| `baseline` | 1.000 |" in text


def test_default_matrix_covers_independent_intent_families():
    cases = ablation.INTENT_CASES
    assert tuple(cases) == (
        "baseline",
        "matching",
        "common_centroid",
        "pair_proximity_soft",
        "net_proximity",
        "comparator_guided",
        "contact_density",
        "routing_reserve",
        "guard_ring",
        "combined",
    )
    for case_id, case in cases.items():
        assert case["description"]
        assert isinstance(case["relations"], dict), case_id
    assert not cases["baseline"]["relations"]
    assert "diff_pair_pattern" not in cases["routing_reserve"]["relations"]
    assert "routing_channel" not in cases["matching"]["relations"]
    assert "contact_density" not in cases["routing_reserve"]["relations"]
    assert cases["comparator_guided"]["profile"] == COMPARATOR_GUIDED_V1
    assert cases["comparator_guided"]["relations"] == profile_relations(COMPARATOR_GUIDED_V1)


def test_incomplete_artefact_directory_is_not_treated_as_resumable():
    missing = ROOT / "data" / "does-not-exist-for-resume-test"
    assert not ablation.case_artefacts_complete(missing)


def test_resume_binds_inputs_settings_and_verified_outputs(tmp_path, monkeypatch):
    netlist = tmp_path / "example.spice"
    netlist.write_text("* initial")
    contract = tmp_path / "contract.json"
    sample = dict(id="sample", pdk="sky130_1v8", split="test", netlist=netlist.name)
    contract.write_text(json.dumps({"samples": [sample]}))
    library = tmp_path / "library.json"
    library.write_text(json.dumps(_library()))
    out = tmp_path / "out"
    calls = []
    verified = True

    def generate(netlist, pdk, library, gds, **kwargs):
        calls.append(kwargs)
        gds.write_bytes(b"generated")
        return {"netlist": {"sha256": ablation._sha256(Path(netlist))},
                "best": {"verification": {"passed": verified}}}

    monkeypatch.setattr(ablation, "generate", generate)
    monkeypatch.setattr(ablation, "parse_sample", lambda s: (None, get_pack(s["pdk"])))
    monkeypatch.setattr(ablation, "_compact_generation", lambda r: {
        "area_nm2": 100, "verification_passed": r["best"]["verification"]["passed"]})
    monkeypatch.setattr(ablation, "measure_case", lambda p, *a: {"gds_sha256": ablation._sha256(p)})
    monkeypatch.setattr(ablation, "markdown_summary", lambda s: "")
    monkeypatch.setattr(ablation, "add_baseline_deltas", lambda rows: None)
    args = ["--contract", str(contract), "--library", str(library), "--sample", "sample",
            "--cases", "comparator_guided", "--output", str(out), "--resume"]
    assert ablation.main(args) == ablation.main(args) == 0
    assert len(calls) == 1
    assert calls[0]["intent_profile"] == COMPARATOR_GUIDED_V1
    netlist.write_text("* changed")
    assert ablation.main(args) == 0 and len(calls) == 2
    library.write_text(json.dumps(dict(_library(), version=2)))
    assert ablation.main(args) == 0 and len(calls) == 3
    args.extend(["--workers", "2"])
    assert ablation.main(args) == 0 and len(calls) == 4
    case = out / "artefacts" / "comparator_guided"
    for i, name in enumerate(("generation.json", "layout.gds", "record.json"), 5):
        (case / name).write_bytes(b"corrupt")
        assert ablation.main(args) == 0 and len(calls) == i
    verified = False
    netlist.write_text("* failed")
    assert ablation.main(args) == 1
    assert ablation.main(args) == 1 and len(calls) == 9


def test_display_path_is_repository_relative_and_portable():
    path = ROOT / "data" / "primitive_generalization" / "comparator" / "contract.json"
    shown = ablation._display_path(path)
    assert shown == "data/primitive_generalization/comparator/contract.json"
    assert "\\" not in shown
    assert ":" not in shown
