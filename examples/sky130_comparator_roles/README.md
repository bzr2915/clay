# SKY130 comparator input roles and reference geometry

This diagnostic example separates three questions. Which devices form a candidate differential pair? Is there a one-stage path from that pair to a regenerative pair? How were the input fingers actually placed in the reference GDS?

## Reproduce

From the Clay repository root with Python 3.12, run

    python -m pip install gdstk "shapely>=2"
    python -B examples/sky130_comparator_roles/check.py

The script reads the existing JKU sample under data/comparator_learning_v1/test/sky130_jku_sar_adc1_adc_comp_latch. An optional first argument can point to another copy of that sample directory. It writes no changes to the dataset. The final JSON includes checks = PASS when all assertions succeed.

## Findings

The schematic expands to 55 MOS devices and four capacitors. The detector uses the MOS subset. It identifies XM3/XM4 with common tail XM5. Their drains lead through XM9/XM8 to XM13/XM10. The standalone NOR latch yields no candidate under this rule. The test also checks shuffled device order, missing input or tail devices, loss of regenerative association, and a translated layout.

After role selection, the geometry reader follows labelled input conductors to the active fingers. From left to right, four XM4 fingers precede four XM3 fingers. The mirror axis is x = 17.645 µm and the active centroid separation is 1.760 µm. A layout generator should treat common-centroid ordering as a different design choice for this example.

## Scope

This is an isolated reference diagnostic. It does not change Clay defaults, train on the test sample, or run the placement solver. Names in check.py are fixture expectations. The detector assumes explicit same-polarity tail devices, matched input dimensions, declared gate ports, supplied rails and a model map. The parser accepts the numeric SPICE subset used here. Physical checks assume this SKY130 layer mapping, labelled nets and a single input row. A candidate does not prove circuit function. No full DRC, LVS, PEX or simulation is claimed.
