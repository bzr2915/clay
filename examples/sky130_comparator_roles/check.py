import gzip
import json
import random
import sys
import tempfile
from pathlib import Path

import gdstk

from physical import measure
from roles import detect, parse


def main():
    folder = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path(__file__).resolve().parents[2]
        / "data/comparator_learning_v1/test/sky130_jku_sar_adc1_adc_comp_latch"
    )
    text = (folder / "spice/adc_comp_latch.sch.spice").read_text(encoding="utf8")
    models = {
        "sky130_fd_pr__" + k: v
        for k, v in [
            ("pfet_01v8", "p"),
            ("nfet_01v8", "n"),
            ("nfet_01v8_lvt", "n"),
            ("cap_var_lvt", "cap"),
            ("cap_mim_m3_1", "cap"),
        ]
    }
    rails = ["VDD", "VSS"]
    dev, ports = parse(text, "adc_comp_latch", models)
    result = detect(dev, ports, rails)
    assert result["status"] == "candidate"
    pair = result["pairs"][0]
    assert set(pair["pair"]) == {"x1/XM3", "x1/XM4"}
    assert pair["tails"] == ["x1/XM5"]
    assert len(pair["paths"]) == 1 and set(pair["paths"][0]["regenerative"]) == {
        "x1/XM10",
        "x1/XM13",
    }
    latch, pins = parse(text, "adc_nor_latch", models)
    assert detect(latch, pins, rails)["status"] == "none"
    for seed in range(20):
        shuffled = dev.copy()
        random.Random(seed).shuffle(shuffled)
        assert detect(shuffled, ports, rails) == result
    for ids, expected in [
        ({3, 4}, "none"),
        ({5}, "none"),
        ({10, 13}, "candidate"),
        ({8}, "candidate"),
    ]:
        reduced = detect(
            [d for d in dev if d["id"] not in {f"x1/XM{i}" for i in ids}], ports, rails
        )
        assert reduced["status"] == expected and not any(
            p["paths"] for p in reduced["pairs"]
        )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ref.gds"
        path.write_bytes(
            gzip.decompress((folder / "gds/adc_comp_latch.gds.gz").read_bytes())
        )
        cell = gdstk.read_gds(str(path)).top_level()[0]
        geo = measure(cell, dev, pair)
        assert geo["mirror"] and geo["centroid_gap"] == 1.76
        assert geo["order"] == ["x1/XM4"] * 4 + ["x1/XM3"] * 4
        relations = geo["relations"]
        assert relations["rows"] == [
            {
                "roles": "bBBBBAAAAa",
                "pitch_nm": [440] * 9,
                "shared_diffusion": [True] * 9,
            }
        ]
        assert not relations["common_centroid"]
        without_dummy = [d for d in dev if d["id"] != "x1/XM3_DUMMY"]
        try:
            measure(cell, without_dummy, pair)
        except ValueError as exc:
            assert "inventory" in str(exc)
        else:
            raise AssertionError("missing source dummy accepted")
        for polygon in cell.polygons:
            polygon.translate(100, 50)
        for obj in cell.references + cell.labels:
            obj.origin = (obj.origin[0] + 100, obj.origin[1] + 50)
        moved = measure(cell, dev, pair)
        assert (
            moved["relations"] == relations
            and moved["axis"] == geo["axis"] + 100
            and moved["order"] == geo["order"]
            and moved["centroid_gap"] == geo["centroid_gap"]
        )
    print(json.dumps({"pair": pair, "geometry": geo, "checks": "PASS"}, indent=2))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O to enable checks")
    main()
