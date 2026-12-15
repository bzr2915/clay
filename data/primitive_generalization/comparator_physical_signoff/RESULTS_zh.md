# SKY130 JKU 比较器物理验证进展

日期：2026-12-15
样本：`sky130_jku_sar_adc1_adc_comp_latch`
PDK：`sky130_1v8`

## 已完成的 DRC 闭环

使用 `hpretl/iic-osic-tools` 中的 Magic 8.3、官方 `sky130A.magicrc` 与 `drc(full)` 检查。

| 版本 | Magic DRC 违规 | 结论 |
|---|---:|---|
| 原始学习流程，无保护环 | 1073 | FAIL |
| 原始流程 + `guard_ring=full` | 874 | FAIL |
| 修正 gate contact 和 varactor well，无保护环 | 99 | FAIL，仅剩 well tap/latch-up 距离 |
| 修正 + `guard_ring=full` | **0** | **PASS** |
| 修正 + `guard_ring=full` + 布线预留/信号流 | **0** | **PASS** |

原始 1073 个违规的构成为：

- `licon.8a`：680 个。SKY130 不仅要求 poly 包围 contact 50 nm，还要求某对相对边方向至少 80 nm；旧构造只用了 50 nm。
- `licon.9 + psdm.5a`：292 个。poly contact 到 P-diffusion 需要 235 nm；旧构造只保证通用 190 nm。
- `nwell.4` / `LU.2` / `LU.3`：99 个。全部由 `guard_ring=full` 消除。
- `varac.5`：2 个。旧 varactor N-well 只包住沟道条，没有包住画出的栅接触 poly；现在包围完整 poly 并保留 150 nm 余量。

修正后的 profile + 保护环版图面积为 `514.052625 µm²`，本地 55 项检查通过，官方 Magic DRC 为 0 违规。GDS SHA-256：
`2b0b80adc6121f930578207c1a9dc714b25f0e4666ba79bbc58f874cdd20639d`。

## 路由接入与当前阻塞

新增的学习版图路由适配层完成以下工作：

1. 从最终 GDS 读取带网标的 `li1` 端子；
2. 按 PDK 规则增加 `mcon` 与 `met1` 桥接；`met1` 落点满足下一层 via 的 85 nm 包围，即 320 nm；
3. 提取 27 个网络、193 个路由端子，并交给现有原生 Gridless/PathFinder 引擎；
4. 写回后使用独立导体/通孔几何并查集检查 open 与 short，不采信路由器自报的 connected 标志。

早期四次对照试验使用了 290 nm 的初版落点；后来测试发现下一层 via 规则要求 320 nm，修正后的最终两组长预算试验如下。当前没有把任何未收敛的布线版图当成交付结果：

| 输入 | 引擎 | 结果 |
|---|---|---|
| guided + guard，600 s，290 nm 旧落点 | 原生 Gridless | 第 1 轮协商达到 16/27 网络连通后 watchdog 停止 |
| guided + guard，100 轮，290 nm 旧落点 | 原生 PathFinder | 引擎自报 27/27，但有 109 个 short；独立检查发现 15 个 open |
| routing-aware + guard，600 s，修正 320 nm | 原生 Gridless | 第 4 轮达到 25/27 已提交、22/27 连通 |
| routing-aware + guard，1200 s / 40 轮，修正 320 nm | 原生 Gridless | 第 5 轮达到 23/27 已提交、22/27 连通；VSS/时钟相关网仍未闭合 |
| routing-aware + guard，100 轮，290 nm 旧落点 | 原生 PathFinder | 引擎自报 27/27，但有 134 个 short；独立检查发现 9 个 open |

结论：这批 JKU 放置仍过于密集，193 个底层端子需要先通过更强的局部预处理或专门的稀疏布线策略，才能进入全芯片路由。当前提交的价值是可复现的 DRC 修复、接入与独立审计基础设施，以及明确的失败边界。

## LVS 状态

Magic 提取与 Netgen LVS 命令链已经校准，并可为学习生成的多 finger 器件生成逐 finger 展开的参考网表。未布线版图按预期出现大量断开网络的 `_uq` 分量，无法通过 Netgen；完整布线尚未收敛，因此目前没有可宣称通过的后仿 LVS。

## 复现入口

```bash
python scripts/route_learning_gds.py --source-gds placed.gds --output routed.gds
python scripts/run_sky130_magic_signoff.py \
    --layout routed.gds --schematic reference.spice --work-dir signoff \
    --mode both --expand-mos-fingers
```

Magic/Netgen 入口需要本机可用的 Docker 镜像 `hpretl/iic-osic-tools:latest`；Gridless 原生加速需要按仓库说明编译 C++20 扩展。
