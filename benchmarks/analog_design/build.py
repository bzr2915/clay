"""Build replayable, grouped feedback episodes from real ngspice outputs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import math
from pathlib import Path
import zipfile

import circuits as c
from spice import HERE, GYM, BUDGET_S, PDKS, sha, simulate, extract, config


def gym_license():
    return (GYM / "LICENSE").read_bytes().replace(b"\r\n", b"\n")


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True)


def zip_write(z, path, data):
    z.writestr(zipfile.ZipInfo(path), data, compress_type=zipfile.ZIP_DEFLATED)


def characterize(out, configs, pool):
    def run(item):
        pdk, kind, length = item
        _, h, decks = configs[pdk]
        body = decks[kind, length]
        raw = simulate(h, body, ["dc.dat"])["dc.dat"]
        rows = extract(kind, length, raw)
        return body, raw, [dict(pdk=pdk, **row) for row in rows]

    keys = [(p, k, l) for p, (_, _, decks) in configs.items() for k, l in decks]
    points = []
    with zipfile.ZipFile(out / "dc.zip", "w") as z:
        for key, (body, raw, rows) in zip(keys, pool.map(run, keys)):
            prefix = "/".join(map(str, key))
            zip_write(z, prefix + "/body.cir", body)
            zip_write(z, prefix + "/dc.dat", raw)
            for row in rows:
                points.append(dict(lut_id=len(points), **row))
    with (out / "gm_id.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=points[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(points)
    return points


def spec(cfg, points, name, scenario):
    kind, length, gm_id = c.lookup_request(name, scenario)
    subset = [
        p
        for p in points
        if p["pdk"] == cfg.pdk_id and p["device"] == kind and p["L_um"] == length
    ]
    pt = min(
        subset,
        key=lambda p: (
            abs(p["VDS_abs_V"] - cfg.vdd_nom / 2),
            abs(p["gm_Id_per_V"] - gm_id),
        ),
    )
    factory = (
        c.amplifier if name in c.AMPS else c.system if name in c.SYSTEMS else c.basic
    )
    job = factory(name, cfg, pt, scenario)
    job.update(
        lut_id=pt["lut_id"],
        requested_gm_Id_per_V=gm_id,
        selected_gm_Id_per_V=pt["gm_Id_per_V"],
        Id_W_A_per_um=pt["Id_W_A_per_um"],
        L_um=length,
        device=kind,
    )
    return job


def update(job, history):
    x = history[-1]["value"]
    e = history[-1]["relative_error"]
    # Safeguarded proportional correction, bisect between two opposite errors.
    opposites = [s for s in history if s["relative_error"] * e < 0]
    if opposites:
        other = min(opposites, key=lambda s: abs(s["value"] - x))
        return math.sqrt(x * other["value"]), "bisect opposite errors in log space"
    if len(history) > 1 and abs(e) > 0.001:
        prior = history[-2]
        dy = e - prior["relative_error"]
        dx = x - prior["value"]
        if dy * dx * job["direction"] > 0:
            return (
                min(2 * x, max(0.5 * x, x - e * dx / dy)),
                "bounded secant from measured slope",
            )
    factor = max(0.5, min(2, max(1e-6, 1 + e) ** (-0.8 * job["direction"])))
    if abs(factor - 1) < 0.001:
        factor = 1.002 if factor >= 1 else 0.998
    return x * factor, (
        "bounded proportional correction"
        if abs(e) > 0.0013
        else "local sensitivity probe"
    )


def episode(cfg, header, points, name, scenario):
    pdk = cfg.pdk_id
    eid = f"{pdk}/{name}/{scenario}"
    job = spec(cfg, points, name, scenario)
    deck, read = job.pop("deck"), job.pop("read")
    history, evidence = [], {}
    x = job["initial"]
    for step in range(4):
        body = c.parallel(f"Vdd vdd 0 {cfg.vdd_nom}\n" + deck(x), pdk)
        data = simulate(header, body, job["files"])
        measures = read(data)
        error = measures[job["metric"]] / job["target"] - 1
        files = dict(data, **{"body.cir": body.encode()})
        evidence.update({f"{eid}/{step}/{k}": v for k, v in files.items()})
        row = dict(
            step=step,
            value=x,
            measurements=measures,
            relative_error=error,
            hashes={k: sha(v) for k, v in files.items()},
        )
        history.append(row)
        if step < 3:
            x, method = update(job, history)
            change = "increase" if x > row["value"] else "decrease"
            row["action"] = dict(
                method=method,
                next_value=x,
                reason=f"{job['metric']} is {error:+.3%} from target. {change} {job['knob']} by {abs(x/row['value']-1):.3%} using {method}.",
            )
    best = min(history, key=lambda s: abs(s["relative_error"]))
    return (
        dict(
            id=eid,
            topology=name,
            pdk=pdk,
            scenario=scenario,
            vdd_V=cfg.vdd_nom,
            design=job,
            steps=history,
            best_step=best["step"],
            within_5pct=abs(best["relative_error"]) <= 0.05,
        ),
        evidence,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE / "data")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--pilot", action="store_true")
    args = ap.parse_args()
    out = args.out
    out.mkdir(exist_ok=False, parents=True)
    configs = config()
    names = c.AMPS + c.SYSTEMS + c.BASIC
    keys = [
        (p, n, i)
        for p in PDKS
        for n in names
        for i in ([1] if args.pilot else range(3))
    ]
    failures = []
    print(f"{len(keys)} episodes, 4 steps, {BUDGET_S}s per deck", flush=True)
    with ThreadPoolExecutor(args.jobs) as pool:
        points = characterize(out, configs, pool)

        def run(key):
            pdk, name, scenario = key
            cfg, header, _ = configs[pdk]
            try:
                return episode(cfg, header, points, name, scenario)
            except Exception as e:
                print(key, repr(e), flush=True)
                return None, key

        with (
            zipfile.ZipFile(out / "evidence.zip", "w") as z,
            (out / "episodes.jsonl").open("w", encoding="utf8", newline="\n") as f,
        ):
            zip_write(z, "AnalogGym-LICENSE.txt", gym_license())
            for ep, evidence in pool.map(run, keys):
                if ep is None:
                    failures.append(evidence)
                    continue
                for path, data in evidence.items():
                    zip_write(z, path, data)
                print(dump(ep), file=f, flush=True)
                print(
                    ep["id"],
                    ep["best_step"],
                    ep["steps"][ep["best_step"]]["measurements"],
                    flush=True,
                )
    if failures:
        raise RuntimeError(f"Incomplete dataset: {failures}")


if __name__ == "__main__":
    main()
