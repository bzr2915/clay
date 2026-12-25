"""Screen placement-intent bundles on an open comparator netlist.

The experiment fixes the circuit, symmetry mapping, PDK, solver budget, and
search objective.  Only the relation-intent bundle changes.  This isolates the
effect of each bundle while making no routed-layout, DRC, LVS, PEX, or
electrical-performance claim.

Example (from the repository root, with an open SKY130 PDK configured):

    python scripts/run_comparator_intent_ablation.py \
        --output work/comparator_intent_ablation

The script writes per-case GDS/certificate artefacts plus a small summary.json
and RESULTS_zh.md.  The GDS files are intentionally not part of the committed
summary.
"""
from __future__ import annotations

import argparse
from collections import Counter
import copy
import importlib.util
import json
from pathlib import Path
import sys
import time
from typing import Any, Callable, Dict, Iterable, Mapping, Sequence

import klayout.db as db


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clay.learning.circuit_cli import generate, load_contract, parse_sample  # noqa: E402
from clay.learning.intent_profiles import (  # noqa: E402
    COMPARATOR_GUIDED_V1,
    profile_relations,
)


DEFAULT_CONTRACT = ROOT / "data" / "primitive_generalization" / "comparator" / "contract.json"
DEFAULT_LIBRARY = ROOT / "data" / "primitive_generalization" / "comparator" / "library.json"
DEFAULT_SAMPLE = "sky130_jku_sar_adc1_adc_comp_latch"
DEFAULT_OUTPUT = ROOT / "data" / "primitive_generalization" / "comparator_intent_ablation"
SCHEMA = "clay.comparator-intent-ablation.v1"


# These are screening bundles, not claims that every intent should be enabled.
# The baseline is the learned comparator library unchanged.  Each single-factor
# bundle changes one placement concern; "combined" exposes interaction effects.
INTENT_CASES: Dict[str, Dict[str, Any]] = {
    "baseline": {
        "description": "Learned comparator library, no relation overrides.",
        "relations": {},
    },
    "matching": {
        "description": "Common-centroid differential fingers and tight symmetric-pair proximity.",
        "relations": {
            "diff_pair_pattern": {"decision": "common_centroid"},
            "mirror_pair_proximity": {"decision": "tight", "margin_active_spaces": 4.0},
        },
    },
    "common_centroid": {
        "description": "Only reorder symmetric differential-pair dipoles for a common centroid.",
        "relations": {
            "diff_pair_pattern": {"decision": "common_centroid"},
        },
    },
    "pair_proximity_soft": {
        "description": "Only pull mirrored MOS pairs together with a soft Stage-2 objective.",
        "relations": {
            "mirror_pair_proximity": {"decision": "soft", "margin_active_spaces": 4.0},
        },
    },
    "net_proximity": {
        "description": "Only minimise local-net and sibling-subcircuit HPWL in Stage-2.",
        "relations": {
            "net_proximity": {
                "decision": "hpwl",
                "max_net_fanout": 6,
                "weight": 2,
                "subcircuit_weight": 2,
            },
        },
    },
    "comparator_guided": {
        "description": "Candidate comparator profile: common-centroid fingers, soft pair proximity, and local-net HPWL.",
        "profile": COMPARATOR_GUIDED_V1,
        "relations": profile_relations(COMPARATOR_GUIDED_V1),
    },
    "contact_density": {
        "description": "Fill every legal source/drain contact slot.",
        "relations": {
            "contact_density": {"decision": "full_capacity", "fill_fraction": 1.0},
        },
    },
    "routing_reserve": {
        "description": "Reserve one M1 track pitch between blocks and route signals left-to-right.",
        "relations": {
            "routing_channel": {
                "decision": "reserve",
                "tracks": 1.0,
                "passive_gap_tracks": 2.0,
            },
            "signal_flow": {"decision": "left_to_right", "weight": 2, "hard_gap": 2},
        },
    },
    "guard_ring": {
        "description": "Add the full cross-PDK substrate ring and in-well N-taps.",
        "relations": {
            "guard_ring": {
                "decision": "full",
                "margin_factor": 1.0,
                "contact_pitch_factor": 2.0,
            },
        },
    },
    "combined": {
        "description": "Combine matching, full contacts, routing reserve/signal flow, and guard rings.",
        "relations": {
            "diff_pair_pattern": {"decision": "common_centroid"},
            "mirror_pair_proximity": {"decision": "tight", "margin_active_spaces": 4.0},
            "contact_density": {"decision": "full_capacity", "fill_fraction": 1.0},
            "routing_channel": {
                "decision": "reserve",
                "tracks": 1.0,
                "passive_gap_tracks": 2.0,
            },
            "signal_flow": {"decision": "left_to_right", "weight": 2, "hard_gap": 2},
            "guard_ring": {
                "decision": "full",
                "margin_factor": 1.0,
                "contact_pitch_factor": 2.0,
            },
        },
    },
}


def case_library(base: Mapping[str, Any], case_id: str) -> Dict[str, Any]:
    """Return an independent library copy with one case's relation overrides."""
    if case_id not in INTENT_CASES:
        raise KeyError(f"unknown intent case {case_id!r}; expected one of {sorted(INTENT_CASES)}")
    library = copy.deepcopy(dict(base))
    relations = library.setdefault("relations", {})
    # The guarded profile must go through generate() so that topology and
    # explicit library choices are honored exactly as in the public CLI.
    if "profile" not in INTENT_CASES[case_id]:
        relations.update(copy.deepcopy(INTENT_CASES[case_id]["relations"]))
    return library


def _annotation_points(layout: db.Layout, pack) -> Dict[str, list[tuple[int, int]]]:
    """Net -> unique label points across the PDK's annotation layers."""
    top = layout.top_cell()
    points: Dict[str, set[tuple[int, int]]] = {}
    for layer, datatype in pack.annotation_layers.values():
        idx = layout.find_layer(layer, datatype)
        if idx is None:
            continue
        iterator = top.begin_shapes_rec(idx)
        while not iterator.at_end():
            shape = iterator.shape()
            if shape.is_text():
                text = shape.text.transformed(iterator.trans())
                points.setdefault(text.string, set()).add((int(text.x), int(text.y)))
            iterator.next()
    return {net: sorted(values) for net, values in sorted(points.items())}


def signal_hop_metrics(
    layout: db.Layout,
    circuit,
    pack,
    *,
    max_local_fanout: int = 6,
) -> Dict[str, Any]:
    """Measure a placement-only HPWL proxy from terminal labels.

    A net is local when it has 2..``max_local_fanout`` device-terminal
    occurrences.  Larger nets are global supplies/control spines and are not
    pooled into the local signal score.  Label-bbox HPWL is not wirelength and
    says nothing about routability; it is a placement comparison metric.
    """
    fanout = Counter()
    for device in circuit.devices:
        fanout.update(device.nets.values())
    labels = _annotation_points(layout, pack)
    rows = []
    missing_anchors = []
    local_hpwl_nm = 0
    global_hpwl_nm = 0
    for net, count in sorted(fanout.items()):
        pts = labels.get(net, [])
        if len(pts) >= 2:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            hpwl = (max(xs) - min(xs)) + (max(ys) - min(ys))
        else:
            hpwl = 0
        local = 2 <= count <= max_local_fanout
        if local:
            local_hpwl_nm += hpwl
            if len(pts) < 2:
                missing_anchors.append(net)
        elif count > max_local_fanout:
            global_hpwl_nm += hpwl
        rows.append({
            "net": net,
            "terminal_occurrences": count,
            "label_points": len(pts),
            "label_bbox_hpwl_nm": hpwl,
            "class": "local" if local else ("global" if count > max_local_fanout else "single"),
        })
    local_rows = [row for row in rows if row["class"] == "local"]
    anchored = sum(row["label_points"] >= 2 for row in local_rows)
    return {
        "metric": "terminal-label-bbox-hpwl",
        "scope": "placement proxy only; not wire length, routing success, or congestion",
        "max_local_fanout": max_local_fanout,
        "local_signal_nets": len(local_rows),
        "local_signal_nets_with_two_anchors": anchored,
        "local_anchor_coverage": anchored / len(local_rows) if local_rows else 1.0,
        "missing_local_anchor_nets": missing_anchors,
        "local_signal_hpwl_nm": local_hpwl_nm,
        "global_hpwl_nm": global_hpwl_nm,
        "nets": rows,
    }


def measure_case(layout_path: Path, circuit, pack) -> Dict[str, Any]:
    layout = db.Layout()
    layout.read(str(layout_path))
    hop = signal_hop_metrics(layout, circuit, pack)
    return {
        "gds": str(layout_path),
        "gds_sha256": _sha256(layout_path),
        "gds_bytes": layout_path.stat().st_size,
        "signal_hop": hop,
    }


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _display_path(path: Path) -> str:
    """Use a repository-relative POSIX path when possible for portable summaries."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()


def _compact_generation(result: Mapping[str, Any]) -> Dict[str, Any]:
    best = result["best"]
    verification = best["verification"]
    solver = best["solver"]
    return {
        "area_nm2": best["area_nm2"],
        "material_bbox_nm": best["material_bbox_nm"],
        "candidate": best["candidate"],
        "solver_status": solver["status"],
        "solver_lower_bound_nm2": solver["lower_bound_nm2"],
        "determinism": solver.get("determinism"),
        "verification_passed": verification["passed"],
        "verification_check_count": verification["check_count"],
        "verification_failed": verification["failed"],
        "verification_scope": verification["scope"],
        "chains": best["chains"],
        "placement_pairs": best["pairs"],
        "centred_blocks": best["centred"],
        "soft_centred_blocks": best["soft_centred"],
        "orientation_combinations": best["orientation_combinations"],
        "guard_ring": best.get("guard_ring"),
        "coordinator_proven_optimal_in_scope": result["coordinator"]["proven_optimal_in_scope"],
        "coordinator_open": result["coordinator"]["open"],
    }


def case_artefacts_complete(case_dir: Path) -> bool:
    return all((case_dir / name).is_file() for name in ("generation.json", "layout.gds", "record.json"))


def existing_case_record(
    case_id: str,
    output_dir: Path,
    circuit,
    pack,
    inputs: Mapping[str, Any],
) -> Dict[str, Any] | None:
    """Reuse only verified outputs bound to the requested experiment."""
    case_dir = output_dir / "artefacts" / case_id
    if not case_artefacts_complete(case_dir):
        return None
    gds = case_dir / "layout.gds"
    generation = case_dir / "generation.json"
    try:
        record = json.loads((case_dir / "record.json").read_text(encoding="utf-8"))
        if (record["id"] != case_id or record["status"] != "PASS"
                or record["inputs"] != inputs
                or record["generation_sha256"] != _sha256(generation)
                or record["measurements"]["gds_sha256"] != _sha256(gds)):
            return None
        result = json.loads(generation.read_text(encoding="utf-8"))
        if (result["best"]["verification"]["passed"] is not True
                or result["netlist"]["sha256"] != inputs["netlist_sha256"]):
            return None
        return dict(record, resumed=True, seconds=None, generation=_compact_generation(result),
                    measurements=measure_case(gds, circuit, pack))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def run_case(
    case_id: str,
    *,
    sample: Mapping[str, Any],
    base_library: Mapping[str, Any],
    output_dir: Path,
    quick_seconds: float,
    final_seconds: float,
    workers: int,
    inputs: Mapping[str, Any],
    log: Callable[..., None] = print,
) -> Dict[str, Any]:
    """Generate and measure one intent bundle; exceptions become case failures."""
    case_dir = output_dir / "artefacts" / case_id
    case_dir.mkdir(parents=True, exist_ok=True)
    gds = case_dir / "layout.gds"
    library = case_library(base_library, case_id)
    circuit, pack = parse_sample(sample)
    started = time.monotonic()
    try:
        # A failed replacement must never leave a previous completion marker.
        (case_dir / "record.json").unlink(missing_ok=True)
        result = generate(
            sample["netlist"],
            sample["pdk"],
            library,
            gds,
            top=sample.get("top"),
            net_alias=sample.get("net_alias"),
            quick_seconds=quick_seconds,
            final_seconds=final_seconds,
            workers=workers,
            objective="area",
            search_symmetry=False,
            intent_profile=INTENT_CASES[case_id].get("profile"),
            log=log,
        )
        if result["best"]["verification"]["passed"] is not True:
            raise ValueError("placement verification failed")
        if result["netlist"]["sha256"] != inputs["netlist_sha256"]:
            raise ValueError("netlist changed during generation")
        elapsed = time.monotonic() - started
        (case_dir / "generation.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        requested = INTENT_CASES[case_id]["relations"]
        applied = result.get("intent_profile", {}).get("applied_relations", requested)
        record = {
            "id": case_id,
            "status": "PASS",
            "inputs": inputs,
            "generation_sha256": _sha256(case_dir / "generation.json"),
            "description": INTENT_CASES[case_id]["description"],
            "relation_overrides": {key: requested[key] for key in applied},
            "seconds": elapsed,
            "generation": _compact_generation(result),
            "measurements": measure_case(gds, circuit, pack),
        }
        (case_dir / "record.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return record
    except Exception as exc:  # keep the screening matrix informative
        return {
            "id": case_id,
            "status": "ERROR",
            "description": INTENT_CASES[case_id]["description"],
            "relation_overrides": INTENT_CASES[case_id]["relations"],
            "seconds": time.monotonic() - started,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def add_baseline_deltas(records: Sequence[Dict[str, Any]]) -> None:
    baseline = next((row for row in records if row["id"] == "baseline"
                     and row.get("status") == "PASS"), None)
    for row in records:
        if row.get("status") != "PASS":
            continue
        current = row["generation"]
        measurements = row["measurements"]
        current["width_um"] = (
            current["material_bbox_nm"][2] - current["material_bbox_nm"][0]
        ) / 1000.0
        current["height_um"] = (
            current["material_bbox_nm"][3] - current["material_bbox_nm"][1]
        ) / 1000.0
        if not baseline:
            row["delta_from_baseline_pct"] = {"area": None, "local_signal_hpwl": None}
            continue
        base_generation = baseline["generation"]
        base_hop = baseline["measurements"]["signal_hop"]
        area_base = base_generation["area_nm2"]
        hop_base = base_hop["local_signal_hpwl_nm"]
        row["delta_from_baseline_pct"] = {
            "area": 100.0 * (current["area_nm2"] - area_base) / area_base
            if area_base else None,
            "local_signal_hpwl": (
                100.0 * (measurements["signal_hop"]["local_signal_hpwl_nm"] - hop_base) / hop_base
                if hop_base else None
            ),
        }


def _fmt_number(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    return f"{float(value):,.{digits}f}"


def markdown_summary(summary: Mapping[str, Any]) -> str:
    lines = [
        "# SKY130 JKU comparator intent ablation",
        "",
        f"- Sample: `{summary['sample']['id']}`",
        f"- PDK: `{summary['sample']['pdk']}`",
        f"- Generated: {summary['generated_utc']}",
        "",
        "This is a placement-only screening experiment. The generator does not read the "
        "reference layout. Metrics below are not wirelength, routing success, congestion, "
        "official DRC/LVS, PEX, or electrical performance.",
        "",
        "Screening settings: fixed symmetry mapping, objective=`area`, "
        f"quick/final budgets={summary['settings']['quick_seconds']:g}s/"
        f"{summary['settings']['final_seconds']:g}s, workers={summary['settings']['workers']}. "
        "These short budgets make timeout/feasible outcomes part of the screening evidence; "
        "the table must not be read as globally optimal intent results.",
        "",
        "| Case | Area (um2) | Area vs base | Local HPWL (um) | HPWL vs base | Local nets with 2+ labels | Local checks | Coordinator scope |",
        "|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in summary["cases"]:
        if row["status"] != "PASS":
            lines.append(
                f"| `{row['id']}` | ERROR | — | — | — | — | — | {row['error']} |"
            )
            continue
        generation = row["generation"]
        hop = row["measurements"]["signal_hop"]
        delta = row["delta_from_baseline_pct"]
        lines.append(
            "| `{id}` | {area} | {darea} | {hpwl} | {dhpwl} | {anchored}/{local} | {checks} | "
            "{scope} |".format(
                id=row["id"],
                area=_fmt_number(generation["area_nm2"] / 1e6, 3),
                darea="—" if delta["area"] is None else f"{delta['area']:+.1f}%",
                hpwl=_fmt_number(hop["local_signal_hpwl_nm"] / 1000.0, 2),
                dhpwl="—" if delta["local_signal_hpwl"] is None
                else f"{delta['local_signal_hpwl']:+.1f}%",
                anchored=hop["local_signal_nets_with_two_anchors"],
                local=hop["local_signal_nets"],
                checks=generation["verification_check_count"],
                scope="proven" if generation["coordinator_proven_optimal_in_scope"]
                else "not proven",
            )
        )
    lines += [
        "",
        "## Interpretation rules",
        "",
        "- A smaller area is useful only when the local device checks still pass.",
        "- Local signal HPWL is the sum of terminal-label bounding-box half perimeters "
        "for nets with 2–6 terminal occurrences. It is a placement proxy, not routed wirelength.",
        "- A local net may legally have fewer than two visible labels when its terminals are "
        "already joined by shared diffusion or a gate conductor. This label count is a "
        "routability diagnostic, not a connectivity verdict.",
        "- `Coordinator scope: proven` means the coordinator closed every searched candidate; "
        "even then, routing and electrical performance remain outside the proof.",
        "- Intent effects are sampled on one source. They do not establish generalization to "
        "other comparators and the test sample must not be used for model fitting.",
        "- The `matching` bundle changes two relations together. `common_centroid`, "
        "`pair_proximity_soft`, and `net_proximity` are separate single-factor controls; "
        "`comparator_guided` recombines only those evidence-backed choices without the hard `tight` cap.",
        "",
        "## Case definitions",
        "",
    ]
    for case_id, case in INTENT_CASES.items():
        profile = f" Profile: `{case['profile']}`." if case.get("profile") else ""
        lines.append(
            f"- `{case_id}`: {case['description']}{profile} "
            f"Overrides: `{json.dumps(case['relations'], sort_keys=True)}`."
        )
    return "\n".join(lines) + "\n"


def build_summary(
    cases: Sequence[Dict[str, Any]],
    *,
    contract: Path,
    library: Path,
    sample_id: str,
    quick_seconds: float,
    final_seconds: float,
    workers: int,
) -> Dict[str, Any]:
    from datetime import datetime, timezone

    add_baseline_deltas(cases)
    return {
        "schema": SCHEMA,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "sample": {"id": sample_id},
        "inputs": {
            "contract": _display_path(contract),
            "contract_sha256": _sha256(contract),
            "library": _display_path(library),
            "library_sha256": _sha256(library),
        },
        "settings": {
            "objective": "area",
            "search_symmetry": False,
            "quick_seconds": quick_seconds,
            "final_seconds": final_seconds,
            "workers": workers,
        },
        "scope": {
            "generation": "placement only",
            "reference_read_during_generation": False,
            "routing": "NOT_RUN",
            "official_drc": "NOT_RUN",
            "lvs": "NOT_RUN",
            "pex": "NOT_RUN",
            "electrical_simulation": "NOT_RUN",
        },
        "cases": list(cases),
    }


def _resolve_sample(contract_path: Path, sample_id: str) -> dict[str, Any]:
    contract = load_contract(contract_path)
    try:
        return next(sample for sample in contract["samples"] if sample["id"] == sample_id)
    except StopIteration as exc:
        raise ValueError(
            f"sample {sample_id!r} not found in {contract_path}; available: "
            f"{[sample['id'] for sample in contract['samples']]}"
        ) from exc


def parse_args(argv: Iterable[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    parser.add_argument("--sample", default=DEFAULT_SAMPLE)
    parser.add_argument("--library", type=Path, default=DEFAULT_LIBRARY)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--cases",
        default=",".join(INTENT_CASES),
        help="comma-separated case ids; default runs the full screening matrix",
    )
    parser.add_argument("--quick-seconds", type=float, default=5.0)
    parser.add_argument("--final-seconds", type=float, default=15.0)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--force", action="store_true", help="allow an existing output directory")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="reuse verified cases with matching inputs, settings and output digests",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the selected cases and exit")
    return parser.parse_args(argv)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    selected = [item.strip() for item in args.cases.split(",") if item.strip()]
    unknown = sorted(set(selected) - set(INTENT_CASES))
    if unknown:
        raise SystemExit(f"unknown cases {unknown}; available {sorted(INTENT_CASES)}")
    if args.dry_run:
        for case_id in selected:
            print(f"{case_id}: {INTENT_CASES[case_id]['description']}")
        return 0
    if args.output.exists() and not (args.force or args.resume):
        raise SystemExit(f"output directory already exists: {args.output}; pass --force to append/replace")
    args.output.mkdir(parents=True, exist_ok=True)
    sample = _resolve_sample(args.contract, args.sample)
    base_library = json.loads(args.library.read_text(encoding="utf-8"))
    circuit, pack = parse_sample(sample)
    inputs = {
        "contract_sha256": _sha256(args.contract),
        "sample": args.sample,
        "netlist_sha256": _sha256(Path(sample["netlist"])),
        "library_sha256": _sha256(args.library),
        "deck_sha256": pack.deck_sha256,
        "quick_seconds": args.quick_seconds,
        "final_seconds": args.final_seconds,
        "workers": args.workers,
        "script_sha256": _sha256(Path(__file__)),
    }
    cases = []
    for case_id in selected:
        print(f"== {case_id}")
        case_inputs = dict(inputs, case=INTENT_CASES[case_id])
        record = existing_case_record(case_id, args.output, circuit, pack, case_inputs) if args.resume else None
        if record is not None:
            print(f"   reused completed artefacts ({record['seconds']})")
        else:
            record = run_case(
                case_id,
                sample=sample,
                base_library=base_library,
                output_dir=args.output,
                quick_seconds=args.quick_seconds,
                final_seconds=args.final_seconds,
                workers=args.workers,
                inputs=case_inputs,
            )
        if record.get("resumed"):
            print(f"   {record['status']} (reused completed artefacts)")
        else:
            print(f"   {record['status']} in {record['seconds']:.1f}s")
        cases.append(record)
    summary = build_summary(
        cases,
        contract=args.contract.resolve(),
        library=args.library.resolve(),
        sample_id=args.sample,
        quick_seconds=args.quick_seconds,
        final_seconds=args.final_seconds,
        workers=args.workers,
    )
    summary["sample"]["pdk"] = sample["pdk"]
    (args.output / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (args.output / "RESULTS_zh.md").write_text(markdown_summary(summary), encoding="utf-8")
    print(f"summary: {args.output / 'summary.json'}")
    return 0 if all(case["status"] == "PASS" for case in cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
