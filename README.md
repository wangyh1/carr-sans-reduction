# CARR SANS Reduction

面向 CARR 堆中子小角散射（SANS）谱仪的 Python 数据处理工具。

项目计划将谱仪产生的 ASCII 原始探测器数据转换为可追溯的一维 `I(q)` 曲线。目前仍处于早期开发阶段，已经完成原始文件读取、数据建模、配置解析、无 mask 简化归约 pipeline 和版本化文本输出；完整科学归约尚未实现。

> [!IMPORTANT]
> 当前版本可以生成用于开发验证的简化相对强度 `I(q)`，但不包含 mask、科学校正或绝对标定，不能直接用于发表数据或正式实验结论。

## 当前状态

| 功能 | 状态 |
|---|---|
| 读取 ASCII 头部和二维探测器矩阵 | 已实现 |
| 将关键测量参数转换为明确类型 | 已实现 |
| 将 `Scan` 输出为 JSON | 已实现 |
| 读取谱仪配置和用户 YAML | 已实现 |
| 解析归约参数来源并生成 `ReductionConfig` | 已实现 |
| `IqCurve` 结果数据模型 | 已实现 |
| 束流中心确定 | 开发中 |
| 样品—探测器距离标定 | 开发中 |
| pixel-to-q 映射 | 已实现 |
| 自动 q 范围和手动边界覆盖 | 已实现 |
| monitor/time/none 归一化 | 已实现 |
| 无 mask 径向平均和不确定度传播 | 已实现 |
| 背景、透射率和灵敏度等校正 | 尚未实现 |
| 版本化 `I(q)` ASCII 文件输出 | 已实现 |
| 无 mask 简化 `reduce_scan()` pipeline | 已实现 |
| CLI `reduce` 简化归约 | 已实现 |

当前可用数据流：

```text
ASCII 原始文件 → Scan → JSON

Scan + ReductionConfig
→ q-map
→ 自动/手动 q 范围
→ q-bin edges

探测器强度 + 方差 + Scan计数信息
→ 每百万monitor计数/每小时/不归一化

归一化强度 + 方差 + q-map + q-bin edges
→ 相对强度 IqCurve

Scan + ReductionConfig
→ reduce_scan()
→ 相对强度 IqCurve
→ 带 metadata 的 UTF-8 I(q) ASCII 文件
```

目标数据流：

```text
ASCII 原始文件
→ Scan
→ 归一化和科学校正
→ pixel-to-q 映射
→ 径向平均
→ IqCurve
→ I(q) 输出
```

## 环境要求

- Python 3.9 或更高版本

主要 Python 依赖：

- NumPy
- SciPy
- Matplotlib
- PyYAML

## 安装

项目尚未发布到 PyPI，需要从源代码安装。

```bash
git clone https://github.com/wangyh1/carr-sans-reduction.git
cd carr-sans-reduction
python -m pip install -e .
```

`-e` 表示 editable 安装，适合当前开发阶段。安装后可以使用：

```bash
sans-reduce --help
```

检查安装版本：

```bash
python -c "import sans_reduction; print(sans_reduction.__version__)"
```

## 快速开始

### 将 ASCII 原始文件转换为 JSON

```bash
sans-reduce convert data/sample.txt -o output/sample.json
```

该命令执行：

1. 读取 ASCII 头部；
2. 提取关键测量参数；
3. 读取二维探测器矩阵；
4. 构造并校验 `Scan`；
5. 将 `Scan` 写入 JSON。

这一步是原始数据结构化归档，不是 SANS 归约。

### 执行简化归约并输出 I(q)

```bash
sans-reduce reduce data/sample.txt --config config/reduction.yaml -o output/sample.iq
```

该命令依次读取 ASCII、解析配置、调用 `reduce_scan()` 并写出版本化 I(q) 文本。`--config` 是必填的用户归约配置；省略束流中心时暂用探测器几何中心。可选参数：

- `--beam-center X_PIXEL Y_PIXEL`：显式提供束流中心；
- `--instrument-config PATH`：替换随包提供的 CARR 谱仪配置；
- `--overwrite`：明确允许覆盖已有 I(q) 文件。

当前 CLI 与 Python pipeline 一样，不包含 mask、科学校正或绝对标定；如果配置启用了尚未实现的校正，命令会失败并保留原输出。

### 查看命令帮助

```bash
sans-reduce --help
sans-reduce convert --help
sans-reduce reduce --help
```

## 日志

默认情况下，INFO 级别日志写入终端的标准错误流。

启用 DEBUG 日志：

```bash
sans-reduce -v convert data/sample.txt -o output/sample.json
```

同时将日志写入文件：

```bash
sans-reduce --log-file logs/convert.log convert data/sample.txt -o output/sample.json
```

日志文件使用 UTF-8 追加写入。INFO 日志记录读取、配置解析、归约完成和结果写出等阶段；`-v` 额外记录归一化比例、q 范围和 Writer 等模块细节。`-v` 和 `--log-file` 是全局选项，应放在 `convert` 或 `reduce` 子命令之前。

## 输入文件格式

原始数据为 ASCII 文本文件，由头部和二维探测器矩阵组成。CARR SANS 当前数据通常包含 128×128 个探测器像素。

### 头部

头部使用 `key=value`，允许每行以 `#` 开头。以下是格式示例：

```text
# date = 2026/5/14
# time = 1:28:31
# experiment = Example experiment
# scan title = Sample_001
# motor names = DTZ,DTX,Changer
# motor positions = 499.994942,55.000000
# count time = 28800.000
# monitor counts = 7259931
##############################
174,197,214,227,...
94,78,101,85,...
...
```

只包含 `#` 的分隔行表示探测器矩阵开始。矩阵值使用逗号分隔。

Reader 会将以下头字段提升为 `Scan` 的明确类型字段：

| ASCII 键 | `Scan` 字段 | 类型 | 说明 |
|---|---|---|---|
| `date + time` | `end_time` | 带时区的 `datetime` | 实验结束时间，北京时间 UTC+08:00 |
| `motor positions` | `motor_positions` | 两个整数 | 电机目标位置，单位 mm |
| `count time` | `count_time` | 整数 | 测量计数时间，单位 s |
| `monitor counts` | `monitor_counts` | 整数 | 入射束 monitor 计数 |

其他头字段保持原始字符串形式，存入 `Scan.parameters`。

仪器可能以小数形式输出名义上的整数设定值。Reader 会将电机位置在 `0.01 mm` 容差内归一化到最近整数，将计数时间在 `1e-6 s` 容差内归一化到最近整数。例如：

```text
499.994942,55.000000 mm → (500, 55) mm
28800.000 s             → 28800 s
```

电机位置必须恰好包含两个数值。超过容差、日期和时间只出现一个，或者字段无法转换为正确类型时，Reader 会拒绝读取，避免静默修改真正的非整数数据。

`Scan` 和 JSON 保存归一化后的整数；原始小数读回值只保留在原始 ASCII 文件中，因此原始文件仍应作为实验记录长期保存。

## JSON 输出

`convert` 命令生成的 JSON 包含：

| 字段 | 内容 |
|---|---|
| `scan_id` | 输入文件名去除扩展名 |
| `source_file` | 原始文件路径 |
| `end_time` | ISO 8601 格式的北京时间 |
| `motor_positions` | 两个整数电机位置，单位 mm |
| `count_time` | 整数测量计数时间，单位 s |
| `monitor_counts` | monitor 计数 |
| `parameters` | 未提升的头部元数据 |
| `detector_data` | 二维探测器矩阵 |
| `processing_info` | 后续处理信息 |

JSON 文件主要用于检查解析结果和保存结构化 `Scan`。它不是最终的 `I(q)` 数据格式。

## I(q) 输出

[`write_iq_curve()`](src/sans_reduction/io/iq_writer.py) 将 `IqCurve` 写成版本化 UTF-8 文本：

```python
from sans_reduction.io import write_iq_curve

write_iq_curve(curve, "output/sample.iq")
```

文件头以 `#` 开头，保存格式版本、原始 scan ID、单位、数据点数和单行 JSON metadata。数据区使用 Tab 分隔的四列：

```text
q    intensity    uncertainty    n_pixels
```

浮点数使用足以往返保存 `float64` 的 17 位有效数字。Writer 默认拒绝覆盖已有文件；确需替换时显式传入 `overwrite=True`。它只序列化已有结果，不改变强度、不确定度或单位。

## 归约配置

项目将配置分为两类：

- `src/sans_reduction/resources/instruments/carr.yaml`：随软件发布的 CARR 谱仪固定参数；
- `config/reduction.yaml`：用户为一次实验或归约任务填写的参数。

用户配置模板当前包含：

```yaml
wavelength_angstrom: 6.0
detector_distance_offset_mm: 1000.0
```

其中：

- `wavelength_angstrom` 的 `6.0 Å` 是常用波长，归约前仍应按本次实验确认；
- `detector_distance_offset_mm` 是“实际样品—探测器距离减去束流方向电机读数”的标定偏移量；模板中的 `1000.0 mm` 只是当前简化径向平均流程的临时默认值，正式使用前必须重新标定。

配置优先级为：

```text
谱仪固定 YAML < 用户 YAML < 显式覆盖参数
```

实际样品—探测器距离由以下关系得到：

```text
detector_distance_mm
= motor_positions[0]
+ detector_distance_offset_mm
```

其中 `motor_positions[0]` 使用 Reader 归一化后的整数毫米位置。

束流中心由外部寻心步骤提供，不能在 YAML 中直接覆盖。在寻心算法完成前，省略 `beam_center` 参数会暂时使用探测器几何中心，例如 `128×128` 探测器使用 `(63.5, 63.5)`。配置解析 API 已经实现，但尚未接入 `sans-reduce reduce`。

Python 调用示例：

```python
from sans_reduction.io import read_ascii_scan, read_reduction_config

scan = read_ascii_scan("data/sample.txt")

config = read_reduction_config(
    "config/reduction.yaml",
    scan=scan,
)
```

## Python API

当前正式导出的主要接口为：

```python
from sans_reduction.models import Scan, IqCurve
from sans_reduction.reduction import (
    NormalizationResult,
    ReductionConfig,
    ResolvedQRange,
    SIMPLIFIED_PIPELINE_VERSION,
    calculate_q_map,
    create_q_bin_edges,
    normalize_detector_data,
    radial_average,
    reduce_scan,
    resolve_q_range,
)
from sans_reduction.io import (
    IQ_ASCII_FORMAT_VERSION,
    read_ascii_scan,
    read_config_mapping,
    read_reduction_config,
    write_iq_curve,
    write_scan_json,
)
```

这些接口仍处于 `0.x` 开发阶段，后续版本可能发生不兼容调整。

## 常见问题

### 为什么没有生成 I(q)？

`convert` 只负责生成结构化 `Scan` JSON；要生成简化 I(q)，应使用带 `--config` 和 `--output` 的 `reduce` 子命令。当前结果不包含 mask、科学校正或绝对标定。

### 为什么 `reduce` 拒绝覆盖输出？

为保护已有结果，I(q) Writer 默认拒绝覆盖文件。确认需要替换时添加 `--overwrite`。

### 为什么 `date` 和 `time` 不在 JSON 的 `parameters` 中？

它们已经合并为带北京时间时区的顶级字段 `end_time`。

### 为什么配置文件中不直接填写探测器距离和束流中心？

探测器距离由电机位置和标定偏移量计算；束流中心来自寻心算法。禁止重复配置可以避免同一物理量出现相互冲突的来源。

## 开发路线

计划按以下顺序扩展：

1. 束流中心确定；
2. 硬脂酸银样品—探测器距离标定；
3. pixel-to-q 映射（基础几何计算已实现，待标准样品验证）；
4. 自动 q 范围和手动边界覆盖（已实现）；
5. monitor/time/none 归一化（已实现）；
6. mask、背景、透射率和灵敏度等校正；
7. 无 mask 径向平均和不确定度传播（已实现）；
8. `IqCurve` 和版本化 I(q) ASCII 文件输出（已实现）；
9. 无 mask 简化 `reduce_scan()` pipeline（已实现）；
10. CLI `reduce` 简化归约（已实现）和后续批处理。

## 开发和测试

安装开发依赖：

```bash
python -m pip install -e ".[dev]"
```

运行完整测试：

```bash
python -m pytest test -q
```

架构、字段契约、配置来源、测试策略和 Git 工作流详见：

- [开发者技术设计与实现指南](docs/developer-guide.md)

历史效率校准和绘图代码位于 `reference/`，只用于参考，不属于正式软件接口，也不保证可以直接运行。

## 许可证

本项目采用 [MIT License](LICENSE)。

## 作者与联系

- 王禹皓 Yuhao WANG
- Email：2540993941@qq.com

## 引用

项目仍处于早期开发阶段，尚未发布正式的软件引用信息。用于论文或报告前，请确认所使用的具体版本、Git 提交以及对应的科学验证状态。
