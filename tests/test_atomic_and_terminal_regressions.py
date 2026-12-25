"""Open-PDK regression cases for atomic placement and routed terminal access."""
from types import SimpleNamespace

import klayout.db as kdb
import pytest

from clay.flow.execution_session import ExecutionSession
from clay.layout.backend import LayerPolygon, Polygon
from clay.layout.route.engine import Obstacle, Pin
from clay.layout.route.engine_pathfinder import PathFinderEngine
from clay.layout.tech import LayoutTech


def test_atomic_auto_dispatch_retains_actual_solver_evidence(tmp_path, monkeypatch):
    from clay.layout.synth import placement as synth

    monkeypatch.delenv("CLAY_ENVELOPE_BACKEND", raising=False)
    session = ExecutionSession(project_id="local-test", run_id="test", invocation_id="auto",
                               event_path=tmp_path / "events.jsonl")
    with session.activate(), synth.atomic_placement_observation():
        result = synth.place_envelope_min([synth.Group("a", 1, 1)])
    assert result.status in ("OPTIMAL", "FEASIBLE")
    for kind in ("model", "parameters", "response"):
        path, = tmp_path.glob(f"atomic-cp-*-{kind}.pb")
        assert path.stat().st_size > 0


def _region_from_wires(wires, layer_key):
    reg = kdb.Region()
    for poly in wires:
        if (int(poly.layer), int(poly.datatype)) == tuple(layer_key):
            pts = [kdb.Point(int(v.x), int(v.y)) for v in poly.polygon.vertices]
            if len(pts) >= 3:
                reg.insert(kdb.Polygon(pts))
    return reg.merged()


@pytest.mark.parametrize("wide", [True, False])
def test_offset_escape_requires_the_same_continuous_source_strap(wide):
    """A blocked centre may use the end of its strap, never a detached pad."""
    tech = LayoutTech.resolve("gf180mcu")
    m1 = tuple(tech.metal_key(1))
    pins = {"n": [Pin("n", "A", "d", (1.12, 1.12), m1),
                  Pin("n", "B", "s", (16.81, 24.32), m1)]}
    left, right = (15.62, 18.00) if wide else (16.62, 17.00)
    obstacles = [
        Obstacle(left, 24.15, right, 24.49, m1, owner_net="n"),
        Obstacle(16.62, 23.54, 17.00, 23.92, m1),
        Obstacle(16.62, 24.72, 17.00, 32.58, m1, owner_net="d"),
    ]
    if not wide:
        obstacles.append(Obstacle(15.62, 24.15, 16.0, 24.49, m1, owner_net="n"))
    result = PathFinderEngine(widen=True).route(
        pins, obstacles, [], tech, routing_envelope_nm=(0, 0, 35000, 35000)
    )
    assert result.success == wide
    assert result.nets["n"].pins == pins["n"]
    if wide:
        cuts = _region_from_wires(result.nets["n"].wires, tech.via_key(1))
        assert not (cuts & kdb.Region(kdb.Box(15620, 24150, 16000, 24490))).is_empty()


def _rect(key, x0, y0, x1, y1):
    return LayerPolygon(layer=key[0], datatype=key[1],
                        polygon=Polygon.rectangle(x0, y0, x1, y1))


@pytest.mark.parametrize("gap, owner, expected", [(90, "sig", 1), (230, "sig", 0), (90, "bias", 0)])
def test_remote_strap_gap_requires_a_seeded_same_net_edge(gap, owner, expected):
    from clay.layout.route.lvs_gate import _materialize_router_owned_terminal_interface_m1

    gf = LayoutTech.resolve("gf180mcu")
    m1 = tuple(gf.metal_key(1))
    strap = [(0., 0.), (8., 0.), (8., 0.34), (0., 0.34)]
    geometry = {"M": SimpleNamespace(polys_by_layer={m1: [strap]})}
    pins = {owner: [SimpleNamespace(device="M", xy_um=(0.25, 0.17), layer=m1)]}
    pad = _rect(m1, 7000, 340 + gap, 7380, 720 + gap)
    routed = SimpleNamespace(nets={"sig": SimpleNamespace(wires=[pad])})
    args = routed, geometry, {"M": (0., 0.)}, pins, gf
    assert _materialize_router_owned_terminal_interface_m1(*args) == expected
    assert _materialize_router_owned_terminal_interface_m1(*args) == 0
