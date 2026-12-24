# SKY130 comparator front-end regression (experiments 21-26)

This example replays a **local three-row** layout experiment from a frozen, generated input. It changes no Clay defaults or PDK rules.

## Run

Use Python 3.12 with gdstk, Bash, Magic with the SKY130A technology, and Tcl Netgen LVS (tested with 1.5.133). Set PDK_ROOT to the absolute directory containing sky130A. Set NETGEN to the executable path if its name differs from netgen. Use a fresh output directory and enable Python assertions.

~~~sh
python3 examples/sky130_frontend/prepare.py /tmp/front-run
cd /tmp/front-run
bash verify.sh
~~~

## Evidence and scope

* e21 and e22 archive 192 and 128 placement scores. Each group has two rankings of 16 alternatives. Preparation checks sums, differences and rank coverage only. The placement sweep is not regenerated. E22 full and control share the best total of 17.36 um under the length objective. This does not establish an advantage for full.
* e23/front.gds and source.json freeze the generated three-row baseline and its 11-instance source subset. The reference gap field (1735 nm) differs from the trial gap (2700 nm). The replay starts after role selection and initial layout generation.
* e24 replaces known rectangular pad shapes using layer and size conventions. The small arrays test enclosure and spacing. e25 infers uniform pitch and staggers alternate gate contacts. The 420 and 480 nm thresholds apply to this geometry only. Neither step is a general GDS editor or a production Clay primitive.
* Local Magic drc(full) counts for e23/e24/e25 were 1527/27/0. Counts are tool-dependent regression observations. The e25 negative control removes one LI bridge.
* e26 declares seven labelled ports and compares 30 fingers before parallel reduction. Netgen uses the PDK setup and MOS leaf placeholders. Expect 9 reduced devices and 8 nets per side, corresponding pins and no property errors. Six dummy warnings remain (four common-source, two VDD). Opening six outer contacts removes the warnings but breaks LVS. A width mutation must produce a property error even if topology matches. Inspect e26/FRONT.lvs, FRONT.txt, SPLIT.log and width.log.
* No full comparator signoff, PEX, simulation or portability claim. The split fault injector is fixture-specific. Exact counts and log patterns may vary with tool versions.
