from pathlib import Path
import sys, json, dataclasses

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo))
from clay.frontend.native_spice_import import import_native_spice
from clay.layout.place.native_diffusion_chain import (
    compile_native_diffusion_chains,
    order_native_diffusion_chain,
)
from clay.layout import native_gate_440 as ng

r = json.loads(Path("declaration.json").read_bytes())["rows"]["input"]
devices = r["members"]


def net(s):
    return s.split("/")[-1]


lines = ["* row", ".subckt ROW inp inn on op in_stage_net1 VSS"]
for d in devices:
    lines.append(
        " ".join(
            [
                net(d["id"]),
                *(net(d[k]) for k in "dgsb"),
                d["model"],
                f"w={d['w']} l={d['l']} nf={d['nf']} m=1",
            ]
        )
    )
text = "\n".join(lines + [".ends ROW", ""])
Path("row.spice").write_text(text)
imp = import_native_spice(text, top_cell="ROW", pdk_id="sky130")
from clay.parser import parse_clay_file

Path("row.clay").write_bytes(
    (
        imp.clay_source.rstrip()[:-3]
        + """  functional_group input_pair {
 role = input_pair, group = input_pair, devices = ("""
        + ",".join(net(d["id"]) for d in devices)
        + """)
 }
 }
} layout_intent ROW { @array(input_pair, style=native_diffusion, order=ratio, generation_profile="""
        + ng.INPUT_OUTPUT_PROFILE
        + ", occurrences=("
        + ",".join(map(net, r["owners"]))
        + "));\n}\npolicy rp { @route_policy(engine=gridless, time_budget_sec=900, via_redundancy=2); }\nflow ROW { pdk 'sky130'; steps (compile, layout); layout=generic; policy=rp; }\n"
    ).encode()
)
cell = parse_clay_file(str(Path("row.clay").resolve())).cell_defs[0]
pins = {d.instance_name: dict(d.pins) for d in cell.devices}
print(pins, cell.port_roles)
(chain,) = compile_native_diffusion_chains(cell, list(pins))
chain = order_native_diffusion_chain(
    chain, list(map(net, r["owners"])), left_net=net(r["left_net"])
)
chain = dataclasses.replace(chain, generation_profile=ng.INPUT_OUTPUT_PROFILE)
assert (
    list(chain.columns) == list(map(net, r["columns"]))
    and [f.gate for f in chain.fingers] == r["gates"]
)
for i in (0, 1):
    Path(f"u{i}.tcl").write_bytes(
        ng.unit_tcl(chain, i).replace("primitive.gds", f"u{i}.gds").encode()
    )
