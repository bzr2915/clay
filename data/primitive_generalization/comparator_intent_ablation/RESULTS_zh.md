# SKY130 JKU comparator intent ablation

> Historical screening record measured before the official-DRC gate-contact and
> varactor-well corrections. The relative intent conclusions remain the basis
> for `comparator_guided_v1`, but the absolute areas are not a current
> regression baseline after those geometry fixes.

- Sample: `sky130_jku_sar_adc1_adc_comp_latch`
- PDK: `sky130_1v8`
- Generated: 2026-12-14T11:28:13.240005+00:00

This is a placement-only screening experiment. The generator does not read the reference layout. Metrics below are not wirelength, routing success, congestion, official DRC/LVS, PEX, or electrical performance.

Screening settings: fixed symmetry mapping, objective=`area`, quick/final budgets=5s/15s, workers=4. These short budgets make timeout/feasible outcomes part of the screening evidence; the table must not be read as globally optimal intent results.

| Case | Area (um2) | Area vs base | Local HPWL (um) | HPWL vs base | Local nets with 2+ labels | Local checks | Coordinator scope |
|---|---:|---:|---:|---:|---:|---:|---|
| `baseline` | 375.305 | +0.0% | 190.40 | +0.0% | 11/17 | 50 | not proven |
| `matching` | 941.914 | +151.0% | 183.57 | -3.6% | 11/17 | 50 | not proven |
| `common_centroid` | 375.305 | +0.0% | 193.40 | +1.6% | 11/17 | 50 | not proven |
| `pair_proximity_soft` | 375.305 | +0.0% | 137.94 | -27.6% | 11/17 | 50 | not proven |
| `net_proximity` | 375.305 | +0.0% | 135.25 | -29.0% | 11/17 | 50 | not proven |
| `comparator_guided` | 375.305 | +0.0% | 130.44 | -31.5% | 11/17 | 50 | not proven |
| `contact_density` | 376.202 | +0.2% | 144.75 | -24.0% | 11/17 | 50 | not proven |
| `routing_reserve` | 395.756 | +5.4% | 143.65 | -24.6% | 11/17 | 50 | not proven |
| `guard_ring` | 479.315 | +27.7% | 190.40 | +0.0% | 11/17 | 55 | not proven |
| `combined` | 589.610 | +57.1% | 243.87 | +28.1% | 11/17 | 55 | not proven |

## Interpretation rules

- A smaller area is useful only when the local device checks still pass.
- Local signal HPWL is the sum of terminal-label bounding-box half perimeters for nets with 2–6 terminal occurrences. It is a placement proxy, not routed wirelength.
- A local net may legally have fewer than two visible labels when its terminals are already joined by shared diffusion or a gate conductor. This label count is a routability diagnostic, not a connectivity verdict.
- `Coordinator scope: proven` means the coordinator closed every searched candidate; even then, routing and electrical performance remain outside the proof.
- Intent effects are sampled on one source. They do not establish generalization to other comparators and the test sample must not be used for model fitting.
- The `matching` bundle changes two relations together. `common_centroid`, `pair_proximity_soft`, and `net_proximity` are separate single-factor controls; `comparator_guided` recombines only those evidence-backed choices without the hard `tight` cap.

## Case definitions

- `baseline`: Learned comparator library, no relation overrides. Overrides: `{}`.
- `matching`: Common-centroid differential fingers and tight symmetric-pair proximity. Overrides: `{"diff_pair_pattern": {"decision": "common_centroid"}, "mirror_pair_proximity": {"decision": "tight", "margin_active_spaces": 4.0}}`.
- `common_centroid`: Only reorder symmetric differential-pair dipoles for a common centroid. Overrides: `{"diff_pair_pattern": {"decision": "common_centroid"}}`.
- `pair_proximity_soft`: Only pull mirrored MOS pairs together with a soft Stage-2 objective. Overrides: `{"mirror_pair_proximity": {"decision": "soft", "margin_active_spaces": 4.0}}`.
- `net_proximity`: Only minimise local-net and sibling-subcircuit HPWL in Stage-2. Overrides: `{"net_proximity": {"decision": "hpwl", "max_net_fanout": 6, "subcircuit_weight": 2, "weight": 2}}`.
- `comparator_guided`: Candidate comparator profile: common-centroid fingers, soft pair proximity, and local-net HPWL. Profile: `comparator_guided_v1`. Overrides: `{"diff_pair_pattern": {"decision": "common_centroid"}, "mirror_pair_proximity": {"decision": "soft", "margin_active_spaces": 4.0}, "net_proximity": {"decision": "hpwl", "max_net_fanout": 6, "subcircuit_weight": 2, "weight": 2}}`.
- `contact_density`: Fill every legal source/drain contact slot. Overrides: `{"contact_density": {"decision": "full_capacity", "fill_fraction": 1.0}}`.
- `routing_reserve`: Reserve one M1 track pitch between blocks and route signals left-to-right. Overrides: `{"routing_channel": {"decision": "reserve", "passive_gap_tracks": 2.0, "tracks": 1.0}, "signal_flow": {"decision": "left_to_right", "hard_gap": 2, "weight": 2}}`.
- `guard_ring`: Add the full cross-PDK substrate ring and in-well N-taps. Overrides: `{"guard_ring": {"contact_pitch_factor": 2.0, "decision": "full", "margin_factor": 1.0}}`.
- `combined`: Combine matching, full contacts, routing reserve/signal flow, and guard rings. Overrides: `{"contact_density": {"decision": "full_capacity", "fill_fraction": 1.0}, "diff_pair_pattern": {"decision": "common_centroid"}, "guard_ring": {"contact_pitch_factor": 2.0, "decision": "full", "margin_factor": 1.0}, "mirror_pair_proximity": {"decision": "tight", "margin_active_spaces": 4.0}, "routing_channel": {"decision": "reserve", "passive_gap_tracks": 2.0, "tracks": 1.0}, "signal_flow": {"decision": "left_to_right", "hard_gap": 2, "weight": 2}}`.
