from run import *
import width_composer as composer

one, zero, raw = map(Path, ["labeled.gds", "d0.gds", "raw.gds"])
data = dataclasses.asdict(chain)
fact = composer.compose(one, zero, raw, data, pins)
composer.verify(one, zero, Path("raw-hierarchical.gds"), raw, data, pins)
Path("proof.json").write_text(json.dumps(fact, indent=2, default=str))
