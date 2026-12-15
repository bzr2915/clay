"""Offline release checks. Run directly with Python, without PDKs or ngspice."""

import csv
import hashlib
import json
import math
from pathlib import Path
import unittest
import zipfile

DATA = Path(__file__).resolve().parent / "data"


def load(name):
    with (DATA / (name + ".jsonl")).open(encoding="utf8") as f:
        return [json.loads(line) for line in f]


class DatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf8"))
        cls.eps = load("episodes")
        with (DATA / "gm_id.csv").open(newline="") as f:
            cls.table = list(csv.DictReader(f))

    def test_integrity(self):
        for name, digest in self.manifest["sha256"].items():
            self.assertEqual(
                hashlib.sha256((DATA / name).read_bytes()).hexdigest(), digest, name
            )

    def test_attribution(self):
        notice = (DATA / "AnalogGym-LICENSE.txt").read_bytes()
        self.assertIn(b"Copyright (c) 2024, CODA-Team", notice)
        with zipfile.ZipFile(DATA / "evidence.zip") as z:
            self.assertEqual(z.read("AnalogGym-LICENSE.txt"), notice)

    def test_cross_product(self):
        nodes = self.manifest["processes"]
        self.assertIn(
            ".param sw_stat_global=0 sw_stat_mismatch=0", nodes["gf180mcu"]["preamble"]
        )
        self.assertEqual({p["node_nm"] for p in nodes.values()}, {130, 180})
        names = self.manifest["topologies"]
        self.assertGreaterEqual(
            sum(a["category"] == "basic" for a in names.values()), 15
        )
        systems = {k for k, a in names.items() if a["category"] == "complex"}
        self.assertTrue({"ADC", "DAC", "PLL", "PGA", "LDO"} <= systems)
        self.assertCountEqual(
            (e["id"] for e in self.eps),
            (f"{p}/{n}/{i}" for p in nodes for n in names for i in range(3)),
        )
        self.assertCountEqual(
            [e["id"] for e in self.eps], [q["id"] for q in load("quality")]
        )

    def test_lut_and_feedback(self):
        for i, r in enumerate(self.table):
            self.assertEqual(int(r["lut_id"]), i)
            self.assertTrue(
                math.isclose(
                    float(r["gm_S"]) / float(r["Id_A"]), float(r["gm_Id_per_V"])
                )
            )
            self.assertTrue(
                math.isclose(
                    float(r["Id_W_A_per_um"]), float(r["Id_A"]) / float(r["W_um"])
                )
            )
        for e in self.eps:
            job = e["design"]
            pt = self.table[job["lut_id"]]
            self.assertEqual(pt["pdk"], e["pdk"])
            self.assertEqual(pt["device"], job["device"])
            self.assertEqual(float(pt["L_um"]), job["L_um"])
            self.assertEqual(float(pt["gm_Id_per_V"]), job["selected_gm_Id_per_V"])
            self.assertEqual(len(e["steps"]), 4)
            self.assertEqual(e["steps"][0]["value"], job["initial"])
            for i, s in enumerate(e["steps"]):
                err = s["measurements"][job["metric"]] / job["target"] - 1
                self.assertEqual(err, s["relative_error"])
                if i < 3:
                    self.assertEqual(
                        s["action"]["next_value"], e["steps"][i + 1]["value"]
                    )
            self.assertEqual(
                e["best_step"],
                min(range(4), key=lambda j: abs(e["steps"][j]["relative_error"])),
            )

    def test_split_and_prefix(self):
        eps = {e["id"]: e for e in self.eps}
        seen = {}
        for split in ("train", "validation", "test"):
            rows = load(split)
            self.assertEqual(len(rows), self.manifest["counts"]["messages"][split])
            for r in rows:
                key, task = r["id"].rsplit("/", 1)
                ep = eps[key]
                name = ep["topology"]
                self.assertEqual(split, self.manifest["topologies"][name]["split"])
                self.assertNotIn(task, seen.setdefault(key, set()))
                seen[key].add(task)
                user, assistant = r["messages"]
                prompt = json.loads(user["content"].split("\n", 1)[1])
                answer = json.loads(assistant["content"])
                self.assertNotIn("best_step", prompt)
                self.assertNotIn("next_value", user["content"])
                if task == "size":
                    self.assertNotIn("history", prompt)
                    self.assertEqual(answer["sizing"], ep["design"]["sizing"])
                else:
                    self.assertEqual(
                        [x["measurements"] for x in prompt["history"]],
                        [s["measurements"] for s in ep["steps"][: int(task) + 1]],
                    )
                    self.assertEqual(
                        answer["next_value"], ep["steps"][int(task) + 1]["value"]
                    )
        self.assertEqual(set(eps), set(seen))
        self.assertTrue(all(s == {"size", "0", "1", "2"} for s in seen.values()))

    def test_evidence_and_function(self):
        with zipfile.ZipFile(DATA / "evidence.zip") as z:
            for e in self.eps:
                for s in e["steps"]:
                    key = f"{e['id']}/{s['step']}/"
                    for k, h in s["hashes"].items():
                        self.assertEqual(h, hashlib.sha256(z.read(key + k)).hexdigest())
                    body = z.read(key + "body.cir").decode()
                    self.assertIn(
                        self.manifest["processes"][e["pdk"]]["devices"][
                            e["design"]["device"]
                        ],
                        body,
                    )
                    if e["pdk"] == "gf180mcu" and e["topology"] == "LDO":
                        self.assertEqual(
                            sum(line.startswith("XM6_u") for line in body.splitlines()),
                            100,
                        )
                    if e["topology"] == "PLL":
                        ratio = (
                            s["measurements"]["mirror_A"]
                            / e["design"]["sizing"]["estimate_A"]
                        )
                        self.assertTrue(3.5 < ratio < 5)
                m = e["steps"][e["best_step"]]["measurements"]
                if e["topology"] == "ADC":
                    self.assertEqual(sorted(set(m["codes"])), list(range(8)))
                    self.assertTrue(m["monotone"])
                if e["topology"] == "DAC":
                    self.assertEqual(len(m["outputs_V"]), 16)
                    self.assertTrue(m["monotone"])
                if e["topology"] == "PGA":
                    self.assertEqual(len(m["gains_V_per_V"]), 4)
                    self.assertLess(abs(m["high_gain"] - 16), 0.1)
                    self.assertLess(m["worst_gain_error_pct"], 5)
                if e["topology"] == "LDO":
                    self.assertLess(abs(m["output_V"] / e["vdd_V"] - 0.8), 0.01)
                if e["topology"] == "PLL":
                    self.assertLess(m["tail_frequency_error"], 0.01)
                    self.assertLess(m["tail_phase_error_cycles"], 0.05)


if __name__ == "__main__":
    unittest.main()
