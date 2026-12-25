"""Two competing ports with a single straight M1 track into the upper channel."""

from clay.layout.policy import policy_for_cell
from clay.layout.route.engine import Obstacle, Pin
from clay.layout.route.engine_registry import route_engine_from_policy
from clay.layout.route.group_ports import (
    GroupRoutePhysicalPort, GroupRouteRoutingContract, GroupRouteTerminalAccess,
    verify_group_route_landing_certificate,
)
from clay.layout.tech import LayoutTech
from clay.parser import parse_clay_file


def test_two_group_ports_share_a_narrow_channel(tmp_path, monkeypatch):
    source = tmp_path / "tracks.clay"
    pads = {
        "early": [("A", (2600, 4400, 3000, 4650)), ("B", (5300, 6400, 5600, 6700))],
        "late": [("C", (2940, 2200, 3170, 4200)), ("D", (6700, 7100, 7000, 7400))],
    }
    devices = []
    for net, rows in pads.items():
        for device in [d for d, _ in rows] + ["peer_" + net]:
            devices.append(
                f"device {device} : nmos {{ drain=vss; gate={net}; source=vss; "
                "body=vss; W=1u; L=0.15u; }"
            )
    source.write_text("""
package access_test;
pdk "sky130";
cell sample(early: input, late: input, vss: power_n) {
    topology {
""" + "\n".join(devices) + """
    }
}
policy local_test { @route_policy(engine=gridless,time_budget_sec=30,via_redundancy=2); }
flow sample { pdk "sky130"; steps (compile,layout); policy=local_test; }
""", encoding="utf-8")
    parsed = parse_clay_file(source)
    cell, = parsed.cell_defs
    engine = route_engine_from_policy(policy_for_cell(parsed, cell))
    tech = LayoutTech.resolve("sky130")
    m1 = tuple(tech.metal_key(1))
    # The right edge of A and the wall to the right of C leave exactly
    # one straight centerline for the later port, at x = 3210 nm.
    obstacles = [
        Obstacle(*(v / 1000 for v in box), m1, owner_net="wall")
        for box in ((2460, 2200, 2690, 4200), (3420, 2200, 3650, 4200),
                    (2200, 1700, 3800, 1980), (3600, 4400, 3900, 4650))
    ]
    pins = {}
    ports = []
    for net, rows in pads.items():
        group = []
        accesses = []
        for name, rect in rows:
            x, y = rect[0] + 5, rect[1] + 5
            group.append(Pin(net, name, "g", (x / 1000, y / 1000), m1, xy_nm=(x, y)))
            accesses.append(GroupRouteTerminalAccess(name, "g", (x, y), m1))
            obstacles.append(Obstacle(
                *(v / 1000 for v in rect), m1, owner_net=net, kind="device_terminal",
                terminal_conductor_ref="tc:" + name,
            ))
        ports.append(GroupRoutePhysicalPort(
            "block", net, (1000, 1000, 9000, 9000),
            tuple((p.device, "g") for p in group), tuple(accesses),
        ))
        external = (12000, 9650 if net == "early" else 7200)
        group.append(Pin(net, "peer_" + net, "g", tuple(v / 1000 for v in external),
                         m1, xy_nm=external))
        pins[net] = group
    contract = GroupRouteRoutingContract("a" * 64, "b" * 64, tuple(sorted(ports)))
    original = engine._reserve_group_route_landings
    seen = {}

    class Done(BaseException):
        pass

    def stop(*args, **kwargs):
        seen["order"] = tuple(kwargs["ordered_nets"])
        seen["cert"] = original(*args, **kwargs)
        raise Done

    monkeypatch.setattr(engine, "_reserve_group_route_landings", stop)
    try:
        engine.route(pins, obstacles, [], tech, routing_envelope_nm=(0, 0, 14000, 10000),
                     group_route_contract=contract)
    except Done:
        pass
    assert seen["order"] == ("early", "late")
    verify_group_route_landing_certificate(contract, seen["cert"], expected_via_redundancy=2)
    assert set(engine._group_route_landing_baselines) == set(pads)
    for net, route in engine._group_route_landing_baselines.items():
        assert route.connected and engine._candidate_deck_connects_probes(
            net, route.segs, route.vias, tuple((*p.xy_nm, 0) for p in pins[net][:-1]),
            include_fixed=True,
        )
    assert all(owner in pads for rows in engine._book.metal.values() for owner, _ in rows)
