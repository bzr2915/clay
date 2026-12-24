"""Synthetic connectivity fixtures only. Run with python -B test_relations.py."""

import unittest

try:
    import gdstk

    from physical import measure
except ModuleNotFoundError as exc:
    if exc.name not in {"gdstk", "shapely"} or __name__ == "__main__":
        raise
    raise unittest.SkipTest(
        "optional reference geometry dependencies unavailable"
    ) from exc


def fixture(rows):
    cell = gdstk.Cell("synthetic")
    pair = {
        "pair": ["left", "right"],
        "gates": ["P", "N"],
        "drains": ["outP", "outN"],
        "common": "tail",
    }
    devices = []
    nets = ["tail", "outP", "outN", "P", "N"]
    heights = [0.3, 0.9, 1.5, 2.5, 3.2]

    def box(layer, x, y, w, h, dt=20):
        cell.add(gdstk.rectangle((x, y), (x + w, y + h), layer=layer, datatype=dt))

    for j, net in enumerate(nets):
        x = -j - 1
        box(68, x - 0.1, 0, 0.2, len(rows) * 5)
        cell.add(gdstk.Label(net, (x, 0.2), layer=68))
    for row, seq in enumerate(rows):
        y = 5 * row
        for j, h in enumerate(heights):
            box(67, -j - 1.1, y + h - 0.1, 2 * len(seq) + j + 2, 0.2)
            box(67, -j - 1.05, y + h - 0.05, 0.1, 0.1, 44)
        for col, role in enumerate(seq):
            i = "AB".index(role)
            x = 2 * col
            box(65, x, y, 1, 2)
            box(66, x + 0.4, y - 0.1, 0.2, 3.6)
            for u, h in [
                (x + 0.2, heights[0]),
                (x + 0.8, heights[i + 1]),
                (x + 0.5, heights[i + 3]),
            ]:
                box(66, u - 0.05, y + h - 0.05, 0.1, 0.1, 44)
    for i, role in enumerate("AB"):
        devices.append(
            {
                "id": pair["pair"][i],
                "g": pair["gates"][i],
                "d": pair["drains"][i],
                "s": "tail",
                "b": "body",
                "model": "test",
                "w": 2,
                "l": 0.2,
                "nf": 1,
                "m": "".join(rows).count(role),
            }
        )
    return cell, devices, pair


class Relations(unittest.TestCase):
    def test_two_rows(self):
        c, d, p = fixture(["BAAB", "ABBA"])
        r = measure(c, d, p)["relations"]
        self.assertEqual([x["roles"] for x in r["rows"]], ["ABBA", "BAAB"])
        self.assertTrue(r["common_centroid"])
        self.assertFalse(r["mirror_x"])
        for row in r["rows"]:
            self.assertEqual(row["shared_diffusion"], [False] * 3)
            self.assertEqual(row["pitch_nm"], [2000] * 3)

    def test_vertical_offset(self):
        c, d, p = fixture(["AA", "BB"])
        result = measure(c, d, p)
        self.assertEqual(result["centroid_gap"], 0)
        self.assertFalse(result["relations"]["common_centroid"])

    def test_flip(self):
        c, d, p = fixture(["AABB"])
        flipped = c.copy("flip", rotation=3.141592653589793, x_reflection=True)
        r = measure(flipped, d[::-1], p)["relations"]
        self.assertTrue(r["mirror_x"])
        self.assertEqual(r["rows"][0]["roles"], "BBAA")

    def test_above_m4(self):
        c, d, p = fixture(["AB"])
        c.add(gdstk.rectangle((0, 0), (1, 1), layer=72, datatype=20))
        with self.assertRaisesRegex(ValueError, "above M4"):
            measure(c, d, p)

    def test_missing_port(self):
        c, d, p = fixture(["AB"])
        c.remove(next(t for t in c.labels if t.text == "P"))
        with self.assertRaisesRegex(ValueError, "connectivity"):
            measure(c, d, p)

    def test_open_gate(self):
        c, d, p = fixture(["AB"])
        c.remove(
            next(
                t
                for t in c.polygons
                if t.layer == 66 and t.datatype == 44 and t.bounding_box()[0][1] > 2
            )
        )
        with self.assertRaises(ValueError):
            measure(c, d, p)

    def test_renamed_ports(self):
        c, d, p = fixture(["AB"])
        for t in c.labels:
            t.text = "renamed_" + t.text
        for dev in d:
            for k in ("g", "s", "d"):
                dev[k] = "renamed_" + dev[k]
        for k in ("gates", "drains"):
            p[k] = ["renamed_" + net for net in p[k]]
        p["common"] = "renamed_" + p["common"]
        self.assertEqual(measure(c, d, p)["relations"]["rows"][0]["roles"], "AB")

    def test_short(self):
        c, d, p = fixture(["AB"])
        c.add(gdstk.rectangle((-5, 0.2), (-4, 0.4), layer=68, datatype=20))
        with self.assertRaisesRegex(ValueError, "input short"):
            measure(c, d, p)

    def test_wrong_count(self):
        c, d, p = fixture(["AB"])
        d[0]["m"] = 2
        with self.assertRaisesRegex(ValueError, "inventory"):
            measure(c, d, p)


if __name__ == "__main__":
    unittest.main()
