"""Exercise a boundary via shared by two lower pads in a sealed M1 channel."""

from clay.layout.policy import policy_for_cell
from clay.layout.route.engine import Obstacle, Pin
from clay.layout.route.engine_registry import route_engine_from_policy
from clay.layout.route.group_ports import (
    GroupRoutePhysicalPort, GroupRouteRoutingContract, GroupRouteTerminalAccess,
    verify_group_route_landing_certificate,
)
from clay.layout.tech import LayoutTech
from clay.parser import parse_clay_file


def test_boundary_via_connects_both_faces(tmp_path, monkeypatch):
    source = tmp_path / "via.clay"
    # The policy is parsed normally. The small, independent geometric
    # fixture below exercises only the local allocation stage.
    source.write_text("""
package boundary_test;
pdk "sky130";
cell channel(signal: input, vss: power_n) {
    topology {
        device A : nmos {
            drain = vss; gate = signal; source = vss; body = vss;
            W = 1u; L = 0.15u;
        }
        device B : nmos {
            drain = vss; gate = signal; source = vss; body = vss;
            W = 1u; L = 0.15u;
        }
        device C : nmos {
            drain = vss; gate = signal; source = vss; body = vss;
            W = 1u; L = 0.15u;
        }
        device external : nmos {
            drain = vss; gate = signal; source = vss; body = vss;
            W = 1u; L = 0.15u;
        }
    }
}
policy local_test {
    @route_policy(engine = gridless, time_budget_sec = 30, via_redundancy = 2);
}
flow channel {
    pdk "sky130"; corners (tt);
    steps (compile, sizing, layout, drc, lvs, pex, post, intent, sign);
    policy = local_test;
}
""", encoding="utf-8")
    parsed = parse_clay_file(source)
    cell, = parsed.cell_defs
    engine = route_engine_from_policy(policy_for_cell(parsed, cell))
    assert engine.via_redundancy == 2
    tech = LayoutTech.resolve("sky130")
    m1 = tuple(tech.metal_key(1))
    net = "signal"
    # A fixed stripe spans the entire group. Only a boundary landing can
    # fit the redundant array in the strip below it.
    box = (1000, 1000, 9000, 9000)
    obstacles = [Obstacle(0.1, 1.54, 9.9, 2.5, m1, owner_net="shield")]
    pads = [("A", 3200, 1190), ("B", 4800, 1190), ("C", 5000, 6500)]
    pins = []
    accesses = []
    for device, x, y in pads:
        pin = Pin(net, device, "g", (x / 1000, y / 1000), m1, xy_nm=(x, y))
        pins.append(pin)
        accesses.append(GroupRouteTerminalAccess(device, "g", pin.xy_nm, m1))
        obstacles.append(Obstacle(
            (x - 185) / 1000, (y - 115) / 1000, (x + 185) / 1000, (y + 115) / 1000,
            m1, owner_net=net, kind="device_terminal", terminal_conductor_ref="tc:" + device,
        ))
    pins.append(Pin(net, "external", "g", (12.5, 6.5), m1, xy_nm=(12500, 6500)))
    port = GroupRoutePhysicalPort("block", net, box, tuple((p.device, "g") for p in pins[:-1]),
                                  tuple(accesses))
    contract = GroupRouteRoutingContract("a" * 64, "b" * 64, (port,))
    reserve = engine._reserve_group_route_landings
    observed = {}

    class LocalDone(BaseException):
        pass

    def capture(*args, **kwargs):
        observed["certificate"] = reserve(*args, **kwargs)
        observed["route"] = engine._group_route_landing_baselines[net]
        raise LocalDone()

    monkeypatch.setattr(engine, "_reserve_group_route_landings", capture)
    try:
        engine.route({net: pins}, obstacles, [], tech, routing_envelope_nm=(0, 0, 14000, 10000),
                     group_route_contract=contract)
    except LocalDone:
        pass
    verify_group_route_landing_certificate(contract, observed["certificate"], expected_via_redundancy=2)
    route = observed["route"]
    landing, = observed["certificate"].landings
    assert landing.source_access.device in {"A", "B"} and landing.via_count == 2
    shared, = [v for v in route.vias if (v.x, v.y) == landing.xy_nm and v.lo == 0]
    assert len([p for p in engine._via_polys(shared) if p.datatype == 44]) == 4
    # Removing the shared array opens the connection to the third pin.
    assert not engine._candidate_deck_connects_probes(
        net, route.segs, [v for v in route.vias if v != shared],
        ((pads[0][1], pads[0][2], 0), (pads[-1][1], pads[-1][2], 0)), include_fixed=True
    )
    assert route.connected
    for _, x, y in pads[1:]:
        assert engine._candidate_deck_connects_probes(
            net, route.segs, route.vias, ((pads[0][1], pads[0][2], 0), (x, y, 0)), include_fixed=True
        )
