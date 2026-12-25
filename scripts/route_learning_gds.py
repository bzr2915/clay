#!/usr/bin/env python3
"""Route a learning-generated placement GDS and write a connectivity report."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from clay.learning.routed_layout import route_learning_layout  # noqa: E402
from clay.pdk.semantic import get_pack, require_deck  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-gds", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--pdk", default="sky130_1v8")
    parser.add_argument("--route-pdk", default="sky130")
    parser.add_argument("--clay-source", type=Path, help="use the GDS top cell's declared routing policy")
    parser.add_argument("--engine", choices=("gridless", "pathfinder"))
    parser.add_argument("--time-budget", type=float)
    parser.add_argument("--max-iters", type=int)
    parser.add_argument("--via-redundancy", type=int)
    parser.add_argument("--max-expansions", type=int)
    parser.add_argument("--expansion-cap", type=int)
    parser.add_argument("--prefer-target-search", action="store_true", default=None)
    parser.add_argument("--allow-single-via-escape", action="store_true", default=None)
    parser.add_argument("--envelope-margin-nm", type=int, default=1500)
    parser.add_argument("--ring-fanout-threshold", type=int, default=0,
                        help="0 disables experimental automatic met4 rings")
    parser.add_argument("--trunk-tiers-by-fanout", action="store_true",
                        help="enable experimental forced met2/met3/met4 trunk tiers")
    args = parser.parse_args(argv)

    pack = require_deck(get_pack(args.pdk))
    report_path = args.report or args.output.with_suffix(".route_report.json")
    try:
        report = route_learning_layout(
            args.source_gds,
            args.output,
            pack=pack,
            pdk_id=args.route_pdk,
            clay_source=args.clay_source,
            engine_name=args.engine,
            time_budget_sec=args.time_budget,
            max_iters=args.max_iters,
            via_redundancy=args.via_redundancy,
            max_expansions=args.max_expansions,
            expansion_cap=args.expansion_cap,
            prefer_target_search=args.prefer_target_search,
            allow_single_via_escape=args.allow_single_via_escape,
            envelope_margin_nm=args.envelope_margin_nm,
            trunk_layers_by_fanout=args.trunk_tiers_by_fanout,
            high_fanout_ring_threshold=args.ring_fanout_threshold,
        )
    except Exception as exc:
        detail = str(exc)
        if len(detail) > 8000:
            detail = detail[:8000] + "... [truncated]"
        report = {
            "schema": "clay.learning-routed-layout-error.v1",
            "status": "ERROR",
            "source_gds": str(args.source_gds),
            "output_gds": str(args.output),
            "error_type": type(exc).__name__,
            "error": detail,
        }
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    search = report["search"]
    passed = bool(search["success"] and not search["shorts"] and not search["unsatisfied"]
                  and search["connected_nets"] == search["net_count"]
                  and report["independent_connectivity"]["passed"])
    print(
        f"routing={'PASS' if passed else 'FAIL'} "
        f"connected={report['search']['connected_nets']}/{report['search']['net_count']} "
        f"shorts={len(report['search']['shorts'])} "
        f"independent_open={len(report['independent_connectivity']['open_nets'])}"
    )
    print(f"report: {report_path}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
