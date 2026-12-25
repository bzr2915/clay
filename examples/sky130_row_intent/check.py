from enumerate_rows import *
from fractions import Fraction

root = Path(Path("latest").read_text())
dec = json.loads((root / "decisions.json").read_bytes())
actual = {r["case"]: r for r in csv.DictReader((root / "summary.csv").open())}
assert set(actual) == {k for k, v in dec.items() if v["sequence"]}
out = []
for req in cfg["requests"]:
    n, m = req["nf_per_device"], req["common_centroid"]
    key = f"{m}_{n}"
    v = dec[key]
    opts = reference[n]
    best = min(abs(t) for t in opts.values())
    assert (
        len(opts) == v["shared"]
        and sum(t == 0 for t in opts.values()) == v["exact_count"]
    )
    gap = Fraction(best * 440, n)
    assert gap == Fraction(v["min_gap_nm"])
    if m == "required" and best:
        assert (
            v["status"] == "conflict"
            and not (root / key).exists()
            and v["sequence"] is None
        )
        observed = ""
    else:
        r = actual[key]
        observed = r["observed"]
        assert observed == v["sequence"] and abs(opts[observed]) == best
        assert abs(abs(float(r["delta_nm"])) - float(gap)) < 1e-6
        assert v["status"] == ("exact" if best == 0 else "approximate")
    out.append([key, len(opts), v["exact_count"], str(gap), v["status"], observed])
with open(root / "intent_check.csv", "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["request", "legal", "exact", "minimum_nm", "decision", "readback"])
    w.writerows(out)
print(out)
