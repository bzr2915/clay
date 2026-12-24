# SKY130 input-row intent example

This example selects a finger order from a centroid requirement and validates the resulting local layout. It uses local adaptations of the Clay 440 nm planner, composer and access modules. It does not change the production flow.

## Run

From this directory, run `python solve.py` for decisions only (standard library). Edit the requests in `input.json`. Use `required` to reject an infeasible exact centroid or `minimize` to permit the smallest gap. Inspect `decisions.json` and `resolved.json`.

For full replay use a Clay Python environment with klayout.db. Magic with SKY130A Tcl support, Tcl and Debian-style Netgen LVS are required. The tested host used Windows Python 3.12, WSL Ubuntu and Netgen 1.5.133. Set SKY130A to the absolute Linux directory containing libs.tech and NETGEN_TCL to the directory containing netgen.tcl and its extension. Use paths without spaces. On Windows, export both through WSLENV.

```powershell
$env:SKY130A = '/absolute/path/to/sky130A'
$env:NETGEN_TCL = '/usr/lib/netgen/tcl'
$env:WSLENV = "SKY130A:NETGEN_TCL:$env:WSLENV"
python replay.py
```

Use a writable checkout. The scripts create a fresh trial directory. Read the directory name in latest after a successful run. Check intent_check.csv, summary.csv and each case's layout.gds, magic.log, warnings.txt, row.lvs and netgen.log. Do not use optimized Python because checks rely on assertions.

## What is checked

For each branch count (2, 4, 6, 8), the two end dummies each tie both diffusion terminals to the common source. Every active pair must return to that source, so the solver enumerates AA and BB blocks. Equal gaps are resolved by fewer block transitions and then lexical order. check.py independently enumerates individual fingers over 27,740 candidates and compares feasible counts and minimum gaps to physical readback.

The default requests give two conflicts (2 and 6 fingers per branch), four exact outcomes and two approximate outcomes. Six runs yield four distinct sequences. The 6-finger minimum is 880/3 nm. Strict conflicts must have no case directory. Electrical checks include six connected ports, attribute errors and per-finger comparison with source/drain interchange. Two known Magic missing-terminal warnings occur at the tied dummies.

## Scope and provenance

Based on Clay 38a6907. The runnable example reproduces experiment 47 only, with 2 um per finger, 0.15 um length, 440 nm pitch and one continuous row. The fixed device names and pin mapping are part of this fixture. The local PCell draw adapter and routing rules are experimental. Native profile support, redundant vias throughout, electrical matching, parasitics and comparator signoff are outside scope.

evidence/history.csv records experiments 43 through 47. It includes 28 successful runs with 22 polygon fingerprints, including repeated controls. Fingerprints are SHA-256 over sorted layer names and merged KLayout polygon strings, excluding text. They depend on serialization. Earlier separate sweeps tested output clearance, width and count. They do not establish a full parameter cross product. The other CSVs are expected results for the default replay.
