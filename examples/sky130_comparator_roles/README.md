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

This is an isolated reference diagnostic. It does not change Clay defaults, train on the test sample, or run the placement solver. Names in check.py are fixture expectations. The detector assumes explicit same-polarity tail devices, matched input dimensions, declared gate ports, supplied rails and a model map. The parser accepts the numeric SPICE subset used here. Physical checks assume this SKY130 layer mapping, labelled nets and rectangular vertical input gates. A candidate does not prove circuit function. No full DRC, LVS, PEX or simulation is claimed.


## Reading the relation evidence

Run the synthetic regressions separately from the repository root.

    python -B examples/sky130_comparator_roles/test_relations.py

The existing JSON includes a new `geometry.relations` object. The `roles` map assigns A/B in detector order, without assuming a polarity or a left/right position. Rows run from top to bottom. Within each row, the letters run left to right. Lowercase letters represent gate-matched fingers with both diffusion terminals on the common node. The JKU example yields `bBBBBAAAAa`, nine 440 nm pitches and nine shared boundaries.

Each `pitch_nm` and `shared_diffusion` element describes a boundary between successive selected channels. Sharing requires the same physical diffusion region after subtracting poly. A metal connection between separate islands is insufficient. `mirror_x` compares active centers reflected across a vertical axis. `common_centroid` compares both coordinates with equal active-finger weights. The legacy `centroid_gap` remains a horizontal distance in micrometres. The relations describe observations only. They do not impose generator settings.

This diagnostic expects equal active counts, the supplied source model map, common-tied dummies, 1 nm coordinate resolution and no unrelated devices on the input gates. It tracks the example's local routing through M4 and rejects known upper routing layers. It does not identify transistor models or bulk connections from geometry. The synthetic fixtures exercise topology only and carry no process validation.
