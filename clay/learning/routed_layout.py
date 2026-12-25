"""Route a learned placement GDS through Clay's general Gridless engine.

The learning materializer draws SKY130 device terminals on ``li1`` while the
general routing stack starts at ``met1``.  This adapter derives legal
``mcon + met1`` access landings from the placed terminal pads, extracts all
net-labelled routing pins and owned obstacles from the GDS, runs the existing
gridless router, and verifies the merged result with an independent geometric
union-find over conductors and cuts.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
import time

import klayout.db as db

from clay.layout.route.constraints import RouteConstraint, TrunkLayer
from clay.layout.route.engine import Obstacle, Pin, RoutedCell
from clay.layout.route.emit_gds import emit_routed_gds
from clay.layout.policy import policy_for_cell
from clay.layout.route.canonical_input_capture import route_engine_configuration
from clay.layout.route.engine_registry import route_engine_from_policy
from clay.layout.tech import LayoutTech
from clay.learning.circuit_library import sha256


SCHEMA = "clay.learning-routed-layout.v2"
Rect = Tuple[int, int, int, int]
LayerKey = Tuple[int, int]


def _ceil_grid(value: int, grid: int) -> int:
    return ((int(value) + grid - 1) // grid) * grid


def _floor_grid(value: int, grid: int) -> int:
    return (int(value) // grid) * grid


def _layer_index(layout: db.Layout, key: LayerKey) -> Optional[int]:
    return layout.find_layer(int(key[0]), int(key[1]))


def _region(layout: db.Layout, key: LayerKey) -> db.Region:
    idx = _layer_index(layout, key)
    if idx is None:
        return db.Region()
    return db.Region(layout.top_cell().begin_shapes_rec(idx)).merged()


def _texts(layout: db.Layout, layer_keys: Iterable[LayerKey]) -> list[tuple[str, int, int, LayerKey]]:
    top = layout.top_cell()
    out = []
    for key in sorted(set(layer_keys)):
        idx = _layer_index(layout, key)
        if idx is None:
            continue
        iterator = top.begin_shapes_rec(idx)
        while not iterator.at_end():
            shape = iterator.shape()
            if shape.is_text():
                text = shape.text.transformed(iterator.trans())
                out.append((str(text.string), int(text.x), int(text.y), key))
            iterator.next()
    return sorted(out)


def _labels_in(polygon: db.Polygon, labels: Sequence[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    return [(net, x, y) for net, x, y in labels if polygon.inside(db.Point(x, y))]


def _routable_metals(tech: LayoutTech) -> list[tuple[int, LayerKey]]:
    out = []
    for number in range(1, 33):
        try:
            out.append((number, tuple(tech.metal_key(number))))
        except KeyError:
            break
    return out


def _find_landing_via(pack, tech: LayoutTech, upper: LayerKey):
    """Find the PDK via rule connecting the learning pad layer to router met1."""
    lower = tuple(pack.layers["metal1"])
    for name in tech.rules.via_names():
        via = tech.rules.via(name)
        if tuple(via.key) == tuple(pack.layers["cut2"]) and tuple(via.key) != upper:
            # The rule's upper layer name resolves to the router's first metal.
            if tuple(tech.rules.layer(via.above)) == tuple(upper):
                rule = tech.rules.rule_for(via.above)
                return lower, via, rule
    raise ValueError(
        f"no named via connects learning layer {lower} to router layer {upper}"
    )


def _landing_geometry(pack, tech: LayoutTech, polygon: db.Polygon, center: tuple[int, int]):
    grid = int(tech.manufacturing_grid_nm)
    upper_key = tuple(tech.metal_key(1))
    lower, via, upper_rule = _find_landing_via(pack, tech, upper_key)
    cut = int(via.size.value)
    enc_above = int(via.enclosure_above.value or 0)
    min_area = int(upper_rule.min_area.value or 0)
    min_side = 1
    while min_side * min_side < min_area:
        min_side += 1
    # The first routing metal must also host the next via in the stack with
    # its lower-metal enclosure; a landing sized only for mcon can leave the
    # pin with a single constrained escape into met2.
    next_via_min = 0
    try:
        next_key = tuple(tech.via_key(1))
    except KeyError:
        next_key = None
    for name in tech.rules.via_names():
        nxt = tech.rules.via(name)
        if next_key is not None and tuple(nxt.key) == next_key and nxt.below == upper_rule.name:
            if nxt.size is not None and nxt.enclosure_below is not None:
                next_via_min = int(nxt.size.value) + 2 * int(nxt.enclosure_below.value)
                break
    pad_side = _ceil_grid(max(cut + 2 * enc_above, min_side, next_via_min), grid)
    if pad_side % 2:
        pad_side += grid
    bbox = polygon.bbox()
    if pad_side > bbox.width() or pad_side > bbox.height():
        raise ValueError(
            f"terminal pad {bbox.width()}x{bbox.height()} nm cannot host a "
            f"{pad_side} nm {upper_rule.name} landing"
        )
    cx, cy = center
    cut_half = cut // 2
    pad_half = pad_side // 2
    cut_box = db.Box(cx - cut_half, cy - cut_half, cx + cut_half, cy + cut_half)
    metal_box = db.Box(cx - pad_half, cy - pad_half, cx + pad_half, cy + pad_half)
    source = db.Region(polygon)
    if not (db.Region(cut_box) - source).is_empty() or not (db.Region(metal_box) - source).is_empty():
        raise ValueError(
            f"terminal label point {(cx, cy)} cannot host a complete "
            f"{upper_rule.name}/{via.name} landing inside its source polygon"
        )
    return {
        "lower": lower,
        "cut": tuple(via.key),
        "upper": upper_key,
        "cut_box": cut_box,
        "metal_box": metal_box,
        "center_nm": (cx, cy),
        "via_name": via.name,
        "upper_name": upper_rule.name,
        "pad_side_nm": pad_side,
    }


def _obstacle(box: db.Box, layer: LayerKey, *, owner: Optional[str], kind: str,
              terminal_ref: Optional[str] = None) -> Obstacle:
    return Obstacle(
        box.left / 1000.0,
        box.bottom / 1000.0,
        box.right / 1000.0,
        box.top / 1000.0,
        layer=tuple(layer),
        owner_net=owner,
        kind=kind,
        terminal_conductor_ref=terminal_ref,
    )


def _pin(net: str, point: tuple[int, int], layer: LayerKey, index: int) -> Pin:
    x, y = point
    return Pin(
        net=net,
        device=f"terminal_{index}",
        terminal="0",
        xy_um=(x / 1000.0, y / 1000.0),
        xy_nm=(x, y),
        layer=tuple(layer),
    )


@dataclass(frozen=True)
class RoutingPreparation:
    pins_by_net: Dict[str, List[Pin]]
    obstacles: List[Obstacle]
    landing_count: int
    existing_pin_count: int
    report: Dict[str, Any]


def prepare_layout_for_routing(
    layout: db.Layout,
    pack,
    tech: LayoutTech,
) -> RoutingPreparation:
    """Add legal access landings to a fresh layout and extract router inputs."""
    if layout.dbu != 0.001:
        raise ValueError("learning GDS requires a 1 nm dbu")
    if layout.top_cell() is None:
        raise ValueError("layout has no top cell")
    top = layout.top_cell()
    routers = _routable_metals(tech)
    router_keys = {key for _, key in routers}
    pins_by_net: Dict[str, List[Pin]] = defaultdict(list)
    obstacles: list[Obstacle] = []
    pin_index = 0

    # Existing shapes on the general routing stack (met1..metN).  They may be
    # pins or fixed artwork; unlabelled copper is a hard keep-out.
    for metal_n, key in routers:
        label_key = tech.label_key(metal_n)
        labels = [(n, x, y) for n, x, y, _ in _texts(layout, [label_key])]
        for polygon in _region(layout, key).each():
            found = _labels_in(polygon, labels)
            nets = sorted({item[0] for item in found})
            if len(nets) > 1:
                raise ValueError(f"router metal {key} polygon carries multiple nets: {nets}")
            box = polygon.bbox()
            if not nets:
                obstacles.append(_obstacle(box, key, owner=None, kind="fixed_metal"))
                continue
            net = nets[0]
            point = (found[0][1], found[0][2])
            if not polygon.inside(db.Point(*point)):
                raise ValueError(f"label for net {net!r} lies outside its polygon")
            pin_index += 1
            pins_by_net[net].append(_pin(net, point, key, pin_index))
            obstacles.append(_obstacle(
                box, key, owner=net, kind="device_terminal",
                terminal_ref=f"{key[0]}:{key[1]}:terminal:{pin_index}",
            ))

    # Learning flow terminals sit on the pack's local conductor.  When it is
    # below the router stack, add one DRC-sized mcon+met1 landing per labelled pad.
    lower_key = tuple(pack.layers["metal1"])
    landing_count = 0
    if lower_key not in router_keys:
        lower_labels = [(n, x, y) for n, x, y, _ in _texts(
            layout, [pack.annotation_layers["metal1"]]
        )]
        lower_region = _region(layout, lower_key)
        for polygon in lower_region.each():
            found = _labels_in(polygon, lower_labels)
            nets = sorted({item[0] for item in found})
            if len(nets) != 1:
                raise ValueError(
                    f"learning terminal polygon {polygon.bbox()} must carry exactly one net; got {nets}"
                )
            net = nets[0]
            point = (found[0][1], found[0][2])
            landing = _landing_geometry(pack, tech, polygon, point)
            cut_idx = layout.layer(*landing["cut"])
            upper_idx = layout.layer(*landing["upper"])
            top.shapes(cut_idx).insert(landing["cut_box"])
            top.shapes(upper_idx).insert(landing["metal_box"])
            # Use the label point so every pin lies inside both landing metals.
            pin_index += 1
            pins_by_net[net].append(_pin(net, point, landing["upper"], pin_index))
            obstacles.append(_obstacle(
                landing["metal_box"], landing["upper"], owner=net,
                kind="device_terminal", terminal_ref=f"landing:{pin_index}",
            ))
            landing_count += 1

    pins_by_net = {net: sorted(pins, key=lambda p: (p.xy_nm, p.device, p.terminal))
                   for net, pins in sorted(pins_by_net.items())}
    report = {
        "router_metals": [list(key) for _, key in routers],
        "learning_terminal_layer": list(lower_key),
        "landing_count": landing_count,
        "pin_count": sum(len(v) for v in pins_by_net.values()),
        "net_count": len(pins_by_net),
        "multi_pin_net_count": sum(len(v) >= 2 for v in pins_by_net.values()),
        "max_pins_on_net": max((len(v) for v in pins_by_net.values()), default=0),
        "obstacle_count": len(obstacles),
    }
    return RoutingPreparation(
        pins_by_net=pins_by_net,
        obstacles=obstacles,
        landing_count=landing_count,
        existing_pin_count=report["pin_count"] - landing_count,
        report=report,
    )


def _insert_layout(source: db.Layout, additions: db.Layout) -> None:
    """Merge all polygons from ``additions`` into ``source`` without hierarchy."""
    src_top = source.top_cell()
    add_top = additions.top_cell()
    for idx in additions.layer_indices():
        info = additions.get_info(idx)
        dst_idx = source.layer(info.layer, info.datatype)
        iterator = add_top.begin_shapes_rec(idx)
        while not iterator.at_end():
            shape = iterator.shape()
            if shape.is_polygon() or shape.is_box() or shape.is_path():
                src_top.shapes(dst_idx).insert(shape.polygon.transformed(iterator.trans()))
            iterator.next()


def _write_deterministic(layout: db.Layout, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    options = db.SaveLayoutOptions()
    options.gds2_write_timestamps = False
    layout.write(str(path), options)


def _add_high_fanout_rings(
    layout: db.Layout,
    pins_by_net: Mapping[str, Sequence[Pin]],
    tech: LayoutTech,
    *,
    threshold: int,
) -> tuple[Dict[str, list[tuple[LayerKey, tuple[float, float, float, float]]]], Dict[str, Any]]:
    """Create nested met4 rings for genuinely global nets (selected by fanout)."""
    selected = sorted(
        ((net, len(pins)) for net, pins in pins_by_net.items() if len(pins) >= threshold),
        key=lambda item: (-item[1], item[0]),
    )
    if not selected:
        return {}, {"nets": {}, "threshold": threshold}
    grid = int(tech.manufacturing_grid_nm)
    layer_n = min(4, len(_routable_metals(tech)))
    layer = tuple(tech.metal_key(layer_n))
    layer_name = next(name for name in tech.rules.layer_names()
                      if tuple(tech.rules.layer(name)) == layer)
    rule = tech.rules.rule_for(layer_name)
    width = _ceil_grid(max(2 * int(rule.min_width.value), 600), grid)
    spacing_rule = rule.spacing_for_width(width, 0)
    spacing = _ceil_grid(max(int(spacing_rule.value), width), grid)
    core = layout.top_cell().bbox()
    top = layout.top_cell()
    shape_index = layout.layer(*layer)
    rails: Dict[str, list[tuple[LayerKey, tuple[float, float, float, float]]]] = {}
    summary: Dict[str, Any] = {
        "layer": list(layer),
        "width_nm": width,
        "spacing_nm": spacing,
        "threshold": threshold,
        "nets": {},
    }
    for index, (net, pin_count) in enumerate(selected):
        inner_margin = width + index * (width + spacing)
        inner = core.enlarged(inner_margin)
        outer = inner.enlarged(width)
        bars = [
            db.Box(outer.left, outer.bottom, outer.right, inner.bottom),
            db.Box(outer.left, inner.top, outer.right, outer.top),
            db.Box(outer.left, inner.bottom, inner.left, inner.top),
            db.Box(inner.right, inner.bottom, outer.right, inner.top),
        ]
        for box in bars:
            top.shapes(shape_index).insert(box)
        rails[net] = [
            (layer, (box.left / 1000.0, box.bottom / 1000.0,
                     box.right / 1000.0, box.top / 1000.0))
            for box in bars
        ]
        summary["nets"][net] = {
            "pins": pin_count,
            "outer_bbox_nm": [outer.left, outer.bottom, outer.right, outer.top],
            "inner_bbox_nm": [inner.left, inner.bottom, inner.right, inner.top],
        }
    return rails, summary


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def connectivity_audit(layout: db.Layout, pack, tech: LayoutTech) -> Dict[str, Any]:
    """Independent conductor/cut union-find over the final GDS.

    This deliberately ignores the router's own ``connected`` flags.  Every
    same-net label must land in one physical metal component and no component
    may contain labels of different nets.
    """
    top = layout.top_cell()
    router_metals = _routable_metals(tech)
    layers: list[LayerKey] = []
    if tuple(pack.layers["metal1"]) not in {key for _, key in router_metals}:
        layers.append(tuple(pack.layers["metal1"]))
    layers.extend(key for _, key in router_metals)
    polygons: list[tuple[LayerKey, db.Polygon]] = []
    per_layer: dict[LayerKey, list[int]] = {}
    for key in layers:
        ids = []
        for polygon in _region(layout, key).each():
            ids.append(len(polygons))
            polygons.append((key, polygon))
        per_layer[key] = ids

    cuts: list[tuple[LayerKey, LayerKey, LayerKey, db.Polygon]] = []
    lower_key = tuple(pack.layers["metal1"])
    if lower_key not in {key for _, key in router_metals}:
        first = tuple(router_metals[0][1])
        cuts.extend((tuple(pack.layers["cut2"]), lower_key, first, poly)
                    for poly in _region(layout, tuple(pack.layers["cut2"])).each())
    for (low_n, lower), (high_n, upper) in zip(router_metals, router_metals[1:]):
        try:
            key = tuple(tech.via_key(low_n))
        except KeyError:
            continue
        cuts.extend((key, lower, upper, poly) for poly in _region(layout, key).each())

    uf = _UnionFind(len(polygons) + len(cuts))
    for layer_ids in per_layer.values():
        for i, a in enumerate(layer_ids):
            pa = polygons[a][1]
            for b in layer_ids[i + 1:]:
                if pa.bbox().overlaps(polygons[b][1].bbox()) and not (db.Region(pa) & db.Region(polygons[b][1])).is_empty():
                    uf.union(a, b)

    for offset, (_, lower, upper, cut) in enumerate(cuts):
        cut_node = len(polygons) + offset
        cut_region = db.Region(cut)
        for conductor, ids in ((lower, per_layer.get(lower, [])), (upper, per_layer.get(upper, []))):
            for node in ids:
                if not (cut_region & db.Region(polygons[node][1])).is_empty():
                    uf.union(cut_node, node)

    label_keys = [pack.annotation_layers["metal1"]] + [tech.label_key(n) for n, _ in router_metals]
    labels = _texts(layout, label_keys)
    conductors = {key[0]: key for key in layers}
    node_nets: dict[int, set[str]] = defaultdict(set)
    unresolved = []
    label_count = 0
    for net, x, y, key in labels:
        point = db.Point(x, y)
        roots = {uf.find(node) for node in per_layer.get(conductors.get(key[0]), ())
                 if polygons[node][1].inside(point)}
        if not net or len(roots) != 1:
            unresolved.append({"layer": list(key), "net": net, "point": [x, y]})
            continue
        node_nets[roots.pop()].add(net)
        label_count += 1

    root_nets: dict[int, set[str]] = defaultdict(set)
    for node, nets in node_nets.items():
        root_nets[uf.find(node)].update(nets)
    shorts = [sorted(nets) for nets in root_nets.values() if len(nets) > 1]

    nodes_by_net: dict[str, set[int]] = defaultdict(set)
    for node, nets in node_nets.items():
        for net in nets:
            nodes_by_net[net].add(uf.find(node))
    opens = sorted(net for net, roots in nodes_by_net.items() if len(roots) > 1)
    return {
        "scope": "independent conductor+cut geometric union-find; excludes device-channel continuity because every labelled terminal receives its own routed landing",
        "label_count": label_count,
        "net_count": len(nodes_by_net),
        "connected_nets": len(nodes_by_net) - len(opens),
        "open_nets": opens,
        "shorts": shorts,
        "unresolved_labels": unresolved,
        "passed": bool(label_count) and not opens and not shorts and not unresolved,
        "component_count": len({uf.find(i) for i in range(len(polygons))}),
    }


def _wire_metrics(routed: RoutedCell) -> Dict[str, Any]:
    per_net = {}
    total_length = 0.0
    total_wires = 0
    total_vias = 0
    for net, route in sorted(routed.nets.items()):
        wires = list(getattr(route, "wires", []) or [])
        segs = list(getattr(route, "segs", []) or [])
        vias = list(getattr(route, "vias", []) or [])
        length = float(getattr(route, "length_um", 0.0) or 0.0)
        per_net[net] = {
            "connected": bool(route.connected),
            "wires": len(wires),
            "segments": len(segs),
            "vias": len(vias),
            "length_um": length,
        }
        total_length += length
        total_wires += len(wires)
        total_vias += len(vias)
    return {
        "nets": per_net,
        "total_length_um": total_length,
        "total_wires": total_wires,
        "total_vias": total_vias,
    }


def _selected_engine(cell_name, pdk_id, clay_source, engine_name, **options):
    """Resolve an existing cell policy or a standalone GDS experiment declaration."""
    params = {k: v for k, v in options.items() if v is not None}
    if clay_source is not None:
        from clay.parser import parse_clay_file

        if engine_name is not None or params:
            raise ValueError("engine options cannot override a Clay source policy")
        doc = parse_clay_file(str(clay_source))
        cell, = [c for c in doc.cell_defs if c.local_name == cell_name]
        if (getattr(cell.flow_decl, "pdk", None) or doc.pdk_id) != pdk_id:
            raise ValueError("source and routing PDK differ")
    else:
        from clay.ir import CellDef, ClayFile, ParsedFlowDecl, ParsedPolicyDecl, Spec

        # Standalone learned placements have no Clay cell or embedded policy.
        # Lower the requested diagnostic settings through the same registry.
        decl = ParsedPolicyDecl("learning_gds", route_policy=dict(engine=engine_name or "gridless", **params))
        cell = CellDef(cell_name, [], {}, Spec([]), flow_decl=ParsedFlowDecl(pdk=pdk_id, policy_ref=decl.name))
        doc = ClayFile(None, pdk_id, cell_defs=[cell], policies={decl.name: decl})
    policy = policy_for_cell(doc, cell)
    if policy.route_engine not in ("gridless", "pathfinder"):
        raise ValueError("learning GDS requires a gridless or pathfinder route policy")
    engine = route_engine_from_policy(policy)
    return engine, route_engine_configuration(engine)


def route_learning_layout(
    source_gds: Path,
    output_gds: Path,
    *,
    pack,
    pdk_id: str = "sky130",
    clay_source: Path | None = None,
    time_budget_sec: float | None = None,
    max_iters: int | None = None,
    via_redundancy: int | None = None,
    envelope_margin_nm: int = 2000,
    constraints: Sequence[RouteConstraint] = (),
    trunk_layers_by_fanout: bool = False,
    engine_name: str | None = None,
    high_fanout_ring_threshold: int = 0,
    max_expansions: int | None = None,
    expansion_cap: int | None = None,
    prefer_target_search: bool | None = None,
    allow_single_via_escape: bool | None = None,
) -> Dict[str, Any]:
    """Route all labelled learning terminals and write the merged GDS."""
    source_gds = Path(source_gds)
    output_gds = Path(output_gds)
    route_only = output_gds.with_name(output_gds.stem + ".routes.gds")
    if source_gds.resolve() in (route_only.resolve(), output_gds.resolve()):
        raise ValueError("routing outputs must be distinct from the input GDS")
    tech = LayoutTech.resolve(pdk_id)
    first_metal = pack.cut_stack.get("cut2", ("metal1",))[-1]
    if tuple(pack.layers[first_metal]) != tuple(tech.metal_key(1)):
        raise ValueError("learning terminal stack and routing PDK differ")
    source_digest = sha256(source_gds)
    policy_digest = sha256(clay_source) if clay_source else None
    layout = db.Layout()
    layout.read(str(source_gds))
    engine, config = _selected_engine(
        layout.top_cell().name, pdk_id, clay_source, engine_name,
        time_budget_sec=time_budget_sec, max_iters=max_iters, via_redundancy=via_redundancy,
        max_expansions=max_expansions, expansion_cap=expansion_cap,
        prefer_target_search=prefer_target_search, allow_single_via_escape=allow_single_via_escape,
        trunk_layers=True if engine_name == "pathfinder" and trunk_layers_by_fanout else None,
    )
    engine_name = config["name"]
    if engine_name == "pathfinder" and (high_fanout_ring_threshold or (clay_source and trunk_layers_by_fanout)):
        raise ValueError("unsupported PathFinder policy override")
    label_keys = [pack.annotation_layers["metal1"]] + [tech.label_key(n) for n, _ in _routable_metals(tech)]
    source_labels = _texts(layout, label_keys)
    prepared = prepare_layout_for_routing(layout, pack, tech)
    if not prepared.pins_by_net:
        raise ValueError("no labelled routing terminals")
    rails: Dict[str, list[tuple[LayerKey, tuple[float, float, float, float]]]] = {}
    rail_report: Dict[str, Any] = {"nets": {}, "threshold": high_fanout_ring_threshold}
    if engine_name == "gridless" and high_fanout_ring_threshold > 0:
        rails, rail_report = _add_high_fanout_rings(
            layout, prepared.pins_by_net, tech,
            threshold=int(high_fanout_ring_threshold),
        )
    bbox = layout.top_cell().bbox()
    margin = _ceil_grid(envelope_margin_nm, int(tech.manufacturing_grid_nm))
    envelope = (
        bbox.left - margin,
        bbox.bottom - margin,
        bbox.right + margin,
        bbox.top + margin,
    )
    route_constraints = list(constraints)
    if engine_name == "gridless" and trunk_layers_by_fanout:
        for net, pins in prepared.pins_by_net.items():
            if len(pins) >= 12:
                # Long/global nets climb to met4; local fanout stays near the
                # pad-access metal and medium signals use met3.
                layer = tech.metal_key(4)
            elif len(pins) >= 7:
                layer = tech.metal_key(3)
            else:
                layer = tech.metal_key(2)
            route_constraints.append(TrunkLayer(net, layer))
    started = time.monotonic()
    routed = engine.route(
        prepared.pins_by_net,
        prepared.obstacles,
        route_constraints,
        tech,
        routing_envelope_nm=envelope,
        **({"rails": rails} if rails else {}),
    )
    elapsed = time.monotonic() - started
    output_gds.parent.mkdir(parents=True, exist_ok=True)
    emit_routed_gds(routed, str(route_only), cell_name=layout.top_cell().name + "_routes")
    additions = db.Layout()
    additions.read(str(route_only))
    _insert_layout(layout, additions)

    # Keep the assembly boundary around the completed routed material.
    boundary_idx = _layer_index(layout, tuple(pack.boundary_layer))
    if boundary_idx is not None:
        final_box = layout.top_cell().bbox()
        layout.top_cell().shapes(boundary_idx).clear()
        layout.top_cell().shapes(boundary_idx).insert(final_box)
    _write_deterministic(layout, output_gds)

    final = db.Layout()
    final.read(str(output_gds))
    independent = connectivity_audit(final, pack, tech)
    independent["source_labels_preserved"] = source_labels == _texts(final, label_keys)
    independent["passed"] &= independent["source_labels_preserved"]
    if sha256(source_gds) != source_digest or (clay_source and sha256(clay_source) != policy_digest):
        raise ValueError("routing inputs changed during execution")
    report = {
        "schema": SCHEMA,
        "pdk": pdk_id,
        "source_gds": str(source_gds),
        "source_sha256": source_digest,
        "policy_source_sha256": policy_digest,
        "output_gds": str(output_gds),
        "output_sha256": sha256(output_gds),
        "engine": {
            **config,
            "trunk_layers_by_fanout": bool(trunk_layers_by_fanout),
            "elapsed_seconds": elapsed,
        },
        "preparation": prepared.report,
        "high_fanout_rings": rail_report,
        "routing_envelope_nm": list(envelope),
        "search": {
            "success": bool(routed.success),
            "connected_nets": int(routed.n_connected),
            "net_count": len(routed.nets),
            "shorts": list(routed.shorts),
            "unsatisfied": [type(item).__name__ for item in routed.unsatisfied],
        },
        "wire_metrics": _wire_metrics(routed),
        "independent_connectivity": independent,
    }
    return report


__all__ = [
    "RoutingPreparation",
    "SCHEMA",
    "connectivity_audit",
    "prepare_layout_for_routing",
    "route_learning_layout",
]
