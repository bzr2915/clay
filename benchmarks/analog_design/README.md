# 模拟电路设计训练集

[版权与第三方材料说明](NOTICE.md) · [AnalogGym 许可全文](data/AnalogGym-LICENSE.txt) · [数据清单](data/manifest.json)

这套数据用于训练和评估两项任务。第一项从规格和 gm/Id 工作点估算器件宽度，第二项依据已有仿真结果选择下一个设计参数。轨迹来自可回放的规则控制器，包含设计依据、数值计算和工程取舍。所有电路在 SKY130 130 nm（1.8 V）和 GF180MCU 180 nm（3.3 V）分别仿真，温度 27 °C，工艺角 TT。

| 每个节点的电路 | 拓扑数 | 每种条件数 | 每条轨迹轮数 | 两节点仿真轮数 |
| --- | ---: | ---: | ---: | ---: |
| 基础单元 | 15 | 3 | 4 | 360 |
| AnalogGym 补偿放大器 | 15 | 3 | 4 | 360 |
| PLL、ADC、DAC、PGA、LDO | 5 | 3 | 4 | 120 |
| 合计 | 35 | | | 840 |

两种工艺使用相同的 35 个拓扑标识。即使把放大器家族单列，仍有 15 种基础单元和 5 种复杂电路。偏置、负载、工艺和不同迭代轮次均不增加拓扑计数。

本版共 29,281 个有效查表点，其中 SKY130 有 15,006 个，GF180MCU 有 14,275 个。两工艺的 16 份直流扫描和 840 轮电路仿真已在本机独立重放，原始数值文件逐字节一致。210 条轨迹的最佳轮次都比初始轮次更接近主目标，其中 187 条进入 ±5% 范围。其余 23 条保留为未达标样本。按辅助指标统计，12 条放大器轨迹在最佳功耗点出现低增益或大失调，具体标签见质量文件。

## 直接使用

[训练集](data/train.jsonl)、[验证集](data/validation.jsonl)、[测试集](data/test.jsonl) 分别含 648、96、96 条 UTF-8 对话记录。每行有 `id` 和 `messages`，最后一条消息为结构化目标。每条轨迹导出 1 个初始尺寸样本和 3 个下一步调参样本。输入只包含作出决策时可见的历史。三个集合按完整拓扑分组，跨节点和跨条件保持同组。复杂电路全部进入训练集，留出的拓扑用于基础电路和放大器迁移评测。

以下代码从本目录运行，只用 Python 标准库。

```python
import csv, json
from pathlib import Path

data = Path("data")
with (data / "gm_id.csv").open() as f:
    lut = list(csv.DictReader(f))
with (data / "episodes.jsonl").open(encoding="utf8") as f:
    ep = next(json.loads(line) for line in f if '"sky130/LDO/1"' in line)
print(ep["design"]["rationale"], lut[ep["design"]["lut_id"]])
for step in ep["steps"]:
    print(step["value"], step["measurements"], step.get("action"))
```

| 文件 | 用途 |
| --- | --- |
| [manifest.json](data/manifest.json) | 工艺、仿真器、模型与生成程序摘要、来源、划分和文件校验值 |
| [gm_id.csv](data/gm_id.csv) | 两套工艺的 NMOS、PMOS 直流扫描，按 `lut_id` 关联轨迹 |
| [episodes.jsonl](data/episodes.jsonl) | 210 条完整轨迹，含设计目标、尺寸、决策、误差和仿真反馈 |
| [quality.jsonl](data/quality.jsonl) | 每轮的主目标与辅助指标警告，保留失调、低增益等反例 |
| [dc.zip](data/dc.zip) | 16 份扫描网表主体和原始数据 |
| [evidence.zip](data/evidence.zip) | 按 `工艺/拓扑/条件/轮次/` 存放每次仿真的网表主体和 ngspice 原始数值输出 |

### 查表与决策

- 通过项目的 `tools/pdk_lut_generator/run_ngspice_sweep.py` 生成扫描并提取跨导。W 固定 1 µm，L 取 0.35、0.5、1、2 µm，体源相接。SKY130 的栅压步进 25 mV、漏压步进 50 mV，GF180MCU 分别为 50、100 mV。电压、电流按幅值存储。在固定漏压下用相邻的栅压点计算电流差分，端点单边差分。CSV 仅保留 Id 大于 1 pA 且 gm 为正的点。gm 单位 S，gm/Id 单位 V⁻¹，Id/W 单位 A/µm。
- 每个条件的目标 gm/Id 分别取 16、13、10 V⁻¹。在相同工艺、器件类型和沟道长度下，先选最接近半电源的漏压，再选最接近目标 gm/Id 的行。按 W = I估算 / M / (Id/W) 求单管宽度，缺省 M 为 1。初值范围为 0.5 至 30 µm，系统电路上限为 24 µm。该宽度用于指定器件，实际电流由电路仿真得到。对开关，该估算只提供初始尺寸。
- `design.metric` 与 `target` 定义主目标。每轮记录 `relative_error = measurement / target - 1`。控制器根据误差方向和历史斜率选择限幅比例修正、割线更新、对数区间二分或局部灵敏度探测。最后一轮没有后续动作。最佳轮次取主目标绝对相对误差最小者，`within_5pct` 表示该误差不超过 5%。调参轨迹包含中途退步和未达到目标的设计。
- 每个样本都有同一工艺的查表记录。首轮的电流分配、负载、目标和反馈规则由本基准设定。放大器以功耗为主目标，质量标签同时记录 10 Hz 增益低于 20 dB、跟随失调绝对值超过 50 mV 等情况。使用高质量正例时，应按任务结合辅助指标筛选。

## 电路和来源

基础单元为独立编写的共源、源极退化、共栅、源极跟随、共源共栅、二极管负载、电流镜、共源共栅电流镜、Widlar 电流源、电阻负载差分对、电流镜负载 OTA、CMOS 反相器、传输门、三级环振和并联反馈放大器。测试包含直流工作点、交流增益、负载扫描和瞬态响应。

放大器使用 [CODA-Team/AnalogGym 固定版本](https://github.com/CODA-Team/AnalogGym/tree/0a9d1390ade361e2b4a2d33181e22367edbb8afc) 下的 15 份 SPICE 网表和配套设计变量。保留原有的器件连接和补偿网络，调整输入对宽度、偏置和负载，直流用缓冲低通反馈建立工作点，交流测量增益。GF180MCU 使用对应的 3.3 V MOS，按原网表的并联倍数展开独立实例。网表和变量的来源摘要见清单。[AnalogGym 的 BSD 三条款许可](data/AnalogGym-LICENSE.txt) 随数据保留。

| 系统 | 电路实现和反馈指标 |
| --- | --- |
| LDO | 沿用 AnalogGym `ldo_simple.txt` 六管连接，使用理想补偿 RC、分压网络和 10 点负载电流扫描。调整上臂电阻，检查重载输出和负载调整率。 |
| PLL | [相位域闭环模型](circuits.py) 参考 AnalogGym VCO 配置，用 PDK MOS 电流镜驱动平均鉴相电荷泵模型，环路滤波器接行为级 VCO 和四分频反馈。记录 12 µs 瞬态中最后一次越出 1% 频差带的时间，以及最后 2 µs 频差与相差。 |
| ADC | 根据 [ADI MT-020 图 4](https://www.analog.com/media/en/training-seminars/tutorials/MT-020.pdf#page=5) 编写 3 位 Flash ADC，电阻串和七组 MOS 差分对，理想尾电流源，离线按差分输出符号计数。65 点直流斜坡检查缺码、单调性和码中心裕量。 |
| DAC | 根据 [ADI MT-015 图 5](https://www.analog.com/media/en/training-seminars/tutorials/MT-015.pdf#page=4) 编写 4 位电压型 R-2R DAC。MOS 传输门接入参考或地，遍历全部 16 个码，提取满量程和端点法 INL、DNL。 |
| PGA | 根据 [ADI 可编程增益放大器手册](https://www.analog.com/media/en/training-seminars/design-handbooks/system-applications-guide/Section3.pdf#page=5) 编写四挡电阻反馈网络。采用有限增益受控源和 MOS 选择开关，目标为 2、4、8、16 倍。调节公共反馈电阻，检查最高挡和全挡最大增益误差。 |

这里的 PLL、ADC、PGA 含行为级或理想模块。所有指标均为原理图仿真结果，范围限于列出的工艺角、激励和负载。外部资料仅用于确定补充电路的架构。

## 验证与重建

从仓库根目录运行。第一条命令只需要 Python 标准库。

```powershell
python benchmarks/analog_design/test_dataset.py -v
python benchmarks/analog_design/release.py
python benchmarks/analog_design/release.py --replay systems
python benchmarks/analog_design/release.py --replay all
```

`release.py` 从归档复算 gm/Id、尺寸、每轮指标、调参和数据划分，并逐个核对文件哈希。重放命令额外启动 ngspice。每次仿真预算 45 秒，使用独立临时目录和单线程。原始网表主体由 `spice.py` 添加本地工艺角文件、温度和统计开关，无需在数据里分发 PDK。

完整校验与重建使用 Python 3.12、Clay 项目依赖、ngspice 45.2 和上文链接的固定版 AnalogGym。设置 `ANALOGGYM_ROOT` 指向 AnalogGym 仓库根目录（含 LICENSE），默认路径为 `refProject/AnalogGym`。清单中第三方输入路径以此目录为基准。默认从其 `PDK/sky130_pdk` 和 `PDK/gf180mcu_pdk` 解析模型，也可设置 `CLAY_PDK_PATH` 和 `CLAY_GF180MCU_PATH`。使用新目录保存重建结果。

```powershell
python benchmarks/analog_design/build.py --out artifacts/analog-rebuild --jobs 8
python benchmarks/analog_design/release.py --out artifacts/analog-rebuild --publish-local
```

`--publish-local` 只写指定的本地目录。换用其他版本的模型或仿真器时，应将重建结果作为独立版本保留。
