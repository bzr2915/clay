"""Verify a complete build, derive training examples, or replay selected experiments."""

import argparse
import csv
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import re
import subprocess
import zipfile

import build
import circuits as c
from spice import GYM, HERE, ROOT, PDKS, SPICE, BUDGET_S, config, extract, sha, simulate

GROUPS = {"basic": c.BASIC, "amplifier": c.AMPS, "complex": c.SYSTEMS}
NAMES = [n for group in GROUPS.values() for n in group]
SPLITS = {
    "validation": {"cascode_mirror", "common_gate", "Peng_IAC", "Sau_CFCC"},
    "test": {"widlar_source", "shunt_feedback", "Ramos_PFC", "Yan_AZ"},
}
REV = "0a9d1390ade361e2b4a2d33181e22367edbb8afc"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def split(name):
    return next((k for k, v in SPLITS.items() if name in v), "train")


def label(name):
    return next(key for key, names in GROUPS.items() if name in names)


def fingerprint(path):
    return sha(path.read_bytes().replace(b"\r\n", b"\n"))


def catalog():
    result = {}
    for name in NAMES:
        files = c.sources(name)
        entry = dict(
            category=label(name),
            split=split(name),
            source_sha256_lf={
                p.relative_to(GYM).as_posix(): fingerprint(p) for p in files
            },
        )
        if name in c.REFERENCES:
            entry.update(
                reference=c.REFERENCES[name],
                origin="original SPICE implementation from published architecture",
            )
        elif name == "PLL":
            entry.update(
                origin="phase-domain PLL in circuits.py with MOS pump mirror; AnalogGym VCO configuration as reference"
            )
        elif name == "LDO":
            entry.update(
                origin="AnalogGym simple LDO, six MOS connections and ideal compensation"
            )
        elif files:
            entry.update(
                origin="AnalogGym SPICE and design variables, retargeted and resized"
            )
        else:
            entry.update(origin="original basic cell")
        result[name] = entry
    return result


def flags(ep, s):
    n, m = ep["topology"], s["measurements"]
    tags = []
    if abs(s["relative_error"]) > 0.05:
        tags.append("outside_primary_target")
    if n in c.AMPS:
        if m["gain_10Hz_dB"] < 20:
            tags.append("low_gain")
        if abs(m["follower_offset_V"]) > 0.05:
            tags.append("large_offset")
    if n == "PLL" and (
        m["tail_frequency_error"] > 0.01 or m["tail_phase_error_cycles"] > 0.05
    ):
        tags.append("large_residual")
    if n in ("ADC", "DAC") and not m["monotone"]:
        tags.append("nonmonotone")
    if n == "ADC" and m["missing_codes"]:
        tags.append("missing_codes")
    if n == "PGA" and m["worst_gain_error_pct"] > 5:
        tags.append("gain_error")
    if n == "LDO" and not 0 < m["output_V"] < ep["vdd_V"]:
        tags.append("outside_rails")
    return tags


def examples(ep, point):
    """Predict sizing, then the next move from a strictly causal prefix."""
    job = ep["design"]
    info = dict(
        topology=ep["topology"],
        pdk=ep["pdk"],
        vdd_V=ep["vdd_V"],
        metric=job["metric"],
        target=job["target"],
        knob=job["knob"],
        requested_gm_Id_per_V=job["requested_gm_Id_per_V"],
        lut=point,
        context={
            k: v
            for k, v in job["sizing"].items()
            if k not in ("W_um", "gate_estimate_V")
        },
    )
    w = (
        info["context"]["estimate_A"]
        / info["context"].get("M", 1)
        / point["Id_W_A_per_um"]
    )
    cap = 24 if ep["topology"] in c.SYSTEMS else 30
    info["width_bounds_um"] = [0.5, cap]
    if ep["topology"] in c.AMPS:
        net, params = c.sources(ep["topology"])
        variables = dict(re.findall(r"(\w+)=([\w.]+)", params.read_text().lower()))
        info["compensation"] = [
            dict(
                component=t[0],
                terminals=t[1:3],
                nominal_SI=c.scale(variables[t[3].strip("'")]),
            )
            for line in net.read_text().lower().splitlines()
            if line.startswith(("r", "c"))
            for t in [line.split()]
        ]
    sizing = dict(
        rationale=job["rationale"],
        equation="W_um = estimate_A / M / (Id/W); M defaults to 1",
        unconstrained_W_um=w,
        width_bounds_um=[0.5, cap],
        sizing=job["sizing"],
        initial=job["initial"],
    )
    check(
        round(max(0.5, min(cap, w)), 3) == job["sizing"]["W_um"],
        ep["id"] + " LUT sizing",
    )

    def record(idx, task, answer):
        return (
            build.dump(
                dict(
                    id=f"{ep['id']}/{idx}",
                    messages=[
                        dict(role="user", content=task + "\n" + build.dump(info)),
                        dict(role="assistant", content=build.dump(answer)),
                    ],
                )
            )
            + "\n"
        )

    yield record(
        "size",
        "Choose the initial unit width and starting design variable at TT, 27 C. Explain the circuit tradeoff.",
        sizing,
    )
    info.update(sizing=job["sizing"], history=[])
    for s in ep["steps"][:-1]:
        info["history"].append(
            {k: s[k] for k in ("value", "measurements", "relative_error")}
        )
        yield record(
            s["step"],
            "Use only the measured history to propose the next bounded adjustment. Identify any warning signs.",
            dict(**s["action"], flags=flags(ep, s), circuit_tradeoff=job["rationale"]),
        )


def dc_table(out, configs):
    result = []
    with zipfile.ZipFile(out / "dc.zip") as z:
        for pdk, (cfg, _, decks) in configs.items():
            for (kind, length), body in decks.items():
                prefix = f"{pdk}/{kind}/{length}/"
                check(z.read(prefix + "body.cir") == body.encode(), prefix)
                raw = z.read(prefix + "dc.dat")
                shape = (1 + round(cfg.vgs_max / cfg.vgs_step)) * round(
                    cfg.vds_max / cfg.vds_step
                )
                check(len(c.values(raw)) == shape, prefix + "incomplete grid")
                rows = extract(kind, length, raw)
                check(len(rows) > 1000, prefix)
                for r in rows:
                    check(math.isclose(r["gm_S"], r["Id_A"] * r["gm_Id_per_V"]), prefix)
                    result.append(dict(lut_id=len(result), pdk=pdk, **r))
    with (out / "gm_id.csv").open(newline="") as f:
        table = list(csv.DictReader(f))
    check(len(result) == len(table), "LUT length")
    for r, row in zip(result, table):
        check(row == {k: str(v) for k, v in r.items()}, r["lut_id"])
    return result


def verify_episode(ep, z, cfg, points):
    name, key, i = ep["topology"], ep["id"], ep["scenario"]
    check(key == f"{cfg.pdk_id}/{name}/{i}" and ep["vdd_V"] == cfg.vdd_nom, key)
    job = build.spec(cfg, points, name, i)
    deck, read = job.pop("deck"), job.pop("read")
    check(job == ep["design"], key + " design/LUT")
    steps = ep["steps"]
    check(len(steps) == 4 and steps[0]["value"] == job["initial"], key)
    check(len({s["hashes"]["body.cir"] for s in steps}) == 4, key + " repeated deck")
    for j, s in enumerate(steps):
        prefix = f"{key}/{j}/"
        check(
            s["step"] == j and set(s["hashes"]) == {"body.cir", *job["files"]}, prefix
        )
        files = {k: z.read(prefix + k) for k in s["hashes"]}
        check(
            all(sha(v) == s["hashes"][k] for k, v in files.items()),
            prefix + " evidence hash",
        )
        body = c.parallel(f"Vdd vdd 0 {cfg.vdd_nom}\n" + deck(s["value"]), cfg.pdk_id)
        check(files["body.cir"] == body.encode(), prefix + " deck")
        if cfg.pdk_id == "gf180mcu":
            check(
                not re.search(r"(?im)^x.*mos_3p3 .* m=", body),
                prefix + " unresolved multiplier",
            )
        metrics = read(files)
        check(s["measurements"] == metrics, prefix + " raw measurement")
        err = metrics[job["metric"]] / job["target"] - 1
        check(err == s["relative_error"], prefix + " residual")
        if j < 3:
            x, method = build.update(job, steps[: j + 1])
            check(
                x == steps[j + 1]["value"] == s["action"]["next_value"]
                and s["action"]["method"] == method,
                prefix + " feedback",
            )
        else:
            check("action" not in s, prefix)
    best = min(steps, key=lambda s: abs(s["relative_error"]))
    check(
        best["step"] == ep["best_step"]
        and ep["within_5pct"] == (abs(best["relative_error"]) <= 0.05),
        key + " best",
    )
    return best


def replay(ep, configs, points):
    cfg, header, _ = configs[ep["pdk"]]
    job = build.spec(cfg, points, ep["topology"], ep["scenario"])
    for s in ep["steps"]:
        body = c.parallel(
            f"Vdd vdd 0 {cfg.vdd_nom}\n" + job["deck"](s["value"]), cfg.pdk_id
        )
        data = simulate(header, body, job["files"])
        actual = job["read"](data)
        for k, v in actual.items():
            old = s["measurements"][k]
            check(
                (
                    old == v
                    if isinstance(v, list)
                    else math.isclose(old, v, rel_tol=1e-6, abs_tol=1e-15)
                ),
                (ep["id"], s["step"], k, old, v),
            )
    return 4


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=HERE / "data")
    parser.add_argument(
        "--publish-local",
        action="store_true",
        help="derive local training files after validation",
    )
    parser.add_argument("--replay", choices=["systems", "all"])
    args = parser.parse_args()
    out = args.out
    configs = config()
    points = dc_table(out, configs)
    eps = [
        json.loads(line)
        for line in (out / "episodes.jsonl").read_text(encoding="utf8").splitlines()
    ]
    expected = {f"{p}/{n}/{i}" for p in PDKS for n in NAMES for i in range(3)}
    check(
        len(eps) == len(expected) and {e["id"] for e in eps} == expected,
        "incomplete or duplicate episodes",
    )
    check(
        len(set(NAMES)) == len(NAMES)
        and len(set(c.BASIC)) >= 15
        and len(c.SYSTEMS) >= 5
        and {"PLL", "ADC", "DAC", "PGA"} <= set(c.SYSTEMS),
        "topology coverage",
    )
    training = {s: [] for s in ["train", "validation", "test"]}
    quality = []
    with zipfile.ZipFile(out / "evidence.zip") as z:
        check(z.read("AnalogGym-LICENSE.txt") == build.gym_license(), "AnalogGym license")
        check(
            len(z.namelist())
            == len(set(z.namelist()))
            == 1 + sum(4 * (1 + len(ep["design"]["files"])) for ep in eps),
            "archive members",
        )
        for ep in eps:
            best = verify_episode(ep, z, configs[ep["pdk"]][0], points)
            point = points[ep["design"]["lut_id"]]
            training[split(ep["topology"])].extend(examples(ep, point))
            quality.append(
                build.dump(
                    dict(
                        id=ep["id"],
                        category=label(ep["topology"]),
                        split=split(ep["topology"]),
                        best_step=best["step"],
                        flags_by_step=[flags(ep, s) for s in ep["steps"]],
                    )
                )
                + "\n"
            )
    print(
        f"Validated {len(eps)} episodes, {len(eps)*4} simulations, {len(points)} DC points."
    )

    def derived(name, data):
        path = out / name
        if args.publish_local:
            path.write_bytes(data)
        else:
            check(path.read_bytes() == data, name + " content")

    for split_name, rows in training.items():
        derived(split_name + ".jsonl", "".join(rows).encode())
    derived("quality.jsonl", "".join(quality).encode())
    derived("AnalogGym-LICENSE.txt", build.gym_license())
    version = re.search(
        r"ngspice-[\d.]+",
        subprocess.check_output([SPICE, "-v"]).decode(errors="replace"),
    )[0]
    provenance = {}
    for p, (cfg, header, _) in configs.items():
        corner = cfg.corner_file_resolver("tt")
        models = (
            [
                corner,
                *[
                    corner.parents[1] / s
                    for s in ("design.ngspice", "sm141064.ngspice")
                ],
            ]
            if p == "gf180mcu"
            else [
                corner,
                *[
                    corner.parent / s
                    for s in re.findall(
                        r'(?im)^\.include\s+"([^"]+)"', corner.read_text()
                    )
                    if "__tt." in s
                ],
            ]
        )
        # Wrapper contains absolute paths. Hash the model sources instead.
        provenance[p] = dict(
            node_nm=130 if p == "sky130" else 180,
            vdd_V=cfg.vdd_nom,
            preamble=[
                line for line in header.splitlines() if not line.startswith(".include")
            ],
            rows=sum(pt["pdk"] == p for pt in points),
            devices={k: cfg.class_to_subckt[k] for k in ("pmos", "nmos")},
            model_files_sha256_lf={
                f.name: fingerprint(f)
                for f in models
                if f.parent.name != "clay_wrappers"
            },
        )
    summary = dict(
        schema="analog-design-v1",
        simulator=version,
        corner="tt",
        temperature_C=27,
        deck_timeout_s=BUDGET_S,
        generator_sha256_lf={
            p.relative_to(ROOT).as_posix(): fingerprint(p)
            for p in (
                HERE / "build.py",
                HERE / "circuits.py",
                HERE / "spice.py",
                HERE / "release.py",
                ROOT / "tools/pdk_lut_generator/run_ngspice_sweep.py",
            )
        },
        AnalogGym="https://github.com/CODA-Team/AnalogGym/tree/" + REV,
        processes=provenance,
        topologies=catalog(),
        counts=dict(
            topologies=len(NAMES),
            by_category={k: len(v) for k, v in GROUPS.items()},
            episodes=len(eps),
            circuit_runs=4 * len(eps),
            dc_runs=16,
            lut_points=len(points),
            messages={k: len(v) for k, v in training.items()},
            primary_error_within_5pct=sum(ep["within_5pct"] for ep in eps),
            improved=sum(ep["best_step"] > 0 for ep in eps),
            best_step_flags=dict(
                Counter(
                    tag for ep in eps for tag in flags(ep, ep["steps"][ep["best_step"]])
                )
            ),
        ),
        sha256={
            p.name: sha(p.read_bytes())
            for p in out.iterdir()
            if p.name != "manifest.json" and p.is_file()
        },
    )
    derived(
        "manifest.json", (json.dumps(summary, sort_keys=True, indent=2) + "\n").encode()
    )
    print(summary["counts"])
    if args.replay:
        selected = [
            ep for ep in eps if args.replay == "all" or ep["topology"] in c.SYSTEMS
        ]
        with ThreadPoolExecutor(8) as pool:
            runs = sum(pool.map(lambda ep: replay(ep, configs, points), selected))
        print("Replayed", runs, "circuit simulations with matching metrics.")


if __name__ == "__main__":
    main()
