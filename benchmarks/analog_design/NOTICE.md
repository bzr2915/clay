# 版权与第三方材料说明

## AnalogGym

Copyright (c) 2024, CODA-Team

本目录的 15 种补偿放大器使用了 AnalogGym 的 SPICE 网表和设计变量。LDO 采用其 `ldo_simple.txt` 的六管连接。相关材料及其修改部分保留 [BSD 3-Clause 许可全文、版权声明和免责声明](data/AnalogGym-LICENSE.txt)。[仿真归档](data/evidence.zip) 根目录也包含同一份许可文件，便于独立下载时保留声明。转发相关材料时请一并保留这些说明。

- [上游源代码与固定版本](https://github.com/CODA-Team/AnalogGym/tree/0a9d1390ade361e2b4a2d33181e22367edbb8afc) · [上游许可](https://github.com/CODA-Team/AnalogGym/blob/0a9d1390ade361e2b4a2d33181e22367edbb8afc/LICENSE)
- Jintao Li 等，[AnalogGym: An Open and Practical Testing Suite for Analog Circuit Synthesis](https://doi.org/10.1145/3676536.3697117)，ICCAD 2024。
- 修改包括跨工艺器件映射、并联实例展开、尺寸和偏置调整、测试激励、负载及 LDO 补偿网络。PLL 参考了上游 VCO 配置，采用 [circuits.py](circuits.py) 中的相位域模型。逐拓扑输入路径和摘要见 [manifest.json](data/manifest.json)。

## 电路架构参考

ADC、DAC、PGA 的实现分别参考 Analog Devices 的 [MT-020 图 4](https://www.analog.com/media/en/training-seminars/tutorials/MT-020.pdf#page=5)、[MT-015 图 5](https://www.analog.com/media/en/training-seminars/tutorials/MT-015.pdf#page=4) 和 [Programmable Gain Amplifiers](https://www.analog.com/media/en/training-seminars/design-handbooks/system-applications-guide/Section3.pdf#page=5)。本目录提供自行编写的参数化电路与仿真结果。原始文档、插图和版面均由原发布方提供，本目录仅附链接。

## 仿真环境与授权范围

本目录的查找表、参数调整记录和数值输出由本项目在本地运行 ngspice 生成。SKY130、GF180MCU 和 ngspice 为外部依赖。目录中不含 PDK 模型卡、工艺包、仿真器程序或商业工艺资料。

本目录的 Clay 原创代码沿用仓库的 [AGPL-3.0-only 许可](../../LICENSE)。AnalogGym 来源的材料保留上列 BSD 三条款许可和声明。引用项目、机构和产品名称仅用于标明来源与实验环境。
