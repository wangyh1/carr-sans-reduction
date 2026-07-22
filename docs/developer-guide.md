# CARR SANS Reduction 开发者技术设计与实现指南

## 1. 文档目的

本文档面向 `carr-sans-reduction` 的开发者和维护者，说明当前软件的数据边界、模块职责、公共接口、配置来源、科学约定、测试要求及后续扩展方向。

本文档描述的是当前正式代码，而不是完整的目标系统。尚未实现的功能会被明确标记，避免将配置预留字段或命令行占位入口误认为可用算法。

当前基线：

- 项目版本：`0.1.1`
- Python：`>= 3.9`

本文档与代码一同维护，具体实现基线以文档所在的 Git revision 为准。

### 1.1 状态标记

| 状态 | 含义 |
|---|---|
| 已实现 | 正式代码和测试中已有对应实现 |
| 接口已预留 | 数据字段或入口已经存在，但科学算法尚未实现 |
| 未实现 | 仅有设计约定或开发计划 |
| 参考实现 | 位于 `reference/`，不属于正式包和正式 API |

## 2. 系统目标与当前边界

项目的最终目标是将 CARR SANS 谱仪产生的 ASCII 原始探测器数据自动归约为一维 `I(q)` 曲线，并保留足以重现实验数据处理过程的配置和来源信息。

目标数据流如下：

```mermaid
flowchart LR
    A["ASCII 原始文件"] --> B["Scan"]
    Y["谱仪 YAML"] --> C["ReductionConfig"]
    U["用户 YAML"] --> C
    O["显式覆盖参数"] --> C
    F["束流中心结果"] --> C
    B --> C
    B --> D["校正与归一化"]
    C --> D
    D --> E["pixel-to-q 映射"]
    E --> G["径向平均"]
    G --> H["IqCurve"]
    H --> I["I(q) 输出"]
```

当前已经完成的主链为：

```text
ASCII → Scan → JSON

Scan + 谱仪 YAML + 用户 YAML + 束流中心
     → ReductionConfig

Scan + ReductionConfig
     → reduce_scan()
     → 相对强度 IqCurve
     → I(q) ASCII
```

无 mask 简化 pipeline 已经串联泊松方差初始化、二维归一化、q-map、q 范围、径向平均和 I(q) ASCII Writer，CLI `reduce` 也已接入该流程。科学校正和绝对标定尚未实现。

### 2.1 功能状态

| 功能 | 状态 | 说明 |
|---|---|---|
| ASCII 头部和二维矩阵读取 | 已实现 | 由 `read_ascii_scan()` 完成 |
| `Scan` 数据模型 | 已实现 | 当前唯一正式的原始测量模型 |
| `Scan` JSON 输出 | 已实现 | 由 `write_scan_json()` 完成 |
| `IqCurve` 数据模型 | 已实现 | 只保存归约结果，不执行计算 |
| `ReductionConfig` | 已实现 | 完整、已校验、不可变的配置快照 |
| YAML 配置读取和来源合并 | 已实现 | 谱仪配置、用户配置和显式覆盖 |
| 样品—探测器距离求值 | 已实现 | 电机读数与标定偏移量相加 |
| 束流中心算法 | 未实现 | 省略外部结果时暂用探测器几何中心 |
| 硬脂酸银距离标定 | 未实现 | 当前由用户提供已标定的偏移量 |
| 自动 q 范围 | 已实现 | 支持有效像素 mask 和单侧手动覆盖 |
| pixel-to-q 映射 | 已实现 | `calculate_q_map()` 返回只读二维 q-map |
| monitor/time/none 归一化 | 已实现 | 同时缩放强度和逐像素方差 |
| 科学校正流程 | 接口已预留 | 开关与标量参数已定义，算法未实现 |
| 无 mask 径向平均和误差传播 | 已实现 | 生成相对强度 `IqCurve` |
| `I(q)` ASCII 输出 | 已实现 | UTF-8、版本化头部和四列数值数据 |
| 简化 reduction pipeline | 已实现 | `reduce_scan()` 统一编排已有算法 |
| CLI `convert` | 已实现 | ASCII 转换为 Scan JSON |
| CLI `reduce` | 已实现 | ASCII、YAML 到简化 I(q) 文本 |

## 3. 包结构与依赖方向

当前正式代码结构为：

```text
src/sans_reduction/
├── cli.py
├── logging_config.py
├── io/
│   ├── ascii_reader.py
│   ├── config_reader.py
│   ├── iq_writer.py
│   └── json_writer.py
├── models/
│   ├── scan.py
│   └── iq_curve.py
├── reduction/
│   ├── config.py
│   ├── normalization.py
│   ├── pipeline.py
│   ├── q_mapping.py
│   ├── q_range.py
│   └── radial_average.py
└── resources/
    └── instruments/
        └── carr.yaml

config/
└── reduction.yaml

reference/
├── README.md
├── EfficiencyCalibrator.py
└── plot.py

test/
├── test_ascii_reader.py
├── test_cli.py
├── test_iq_writer.py
├── test_json_writer.py
├── test_io_pipeline.py
├── test_iq_curve.py
├── test_reduction_config.py
├── test_config_reader.py
├── test_normalization.py
├── test_pipeline.py
├── test_q_mapping.py
├── test_q_range.py
└── test_radial_average.py
```

模块职责如下：

| 模块 | 职责 | 不应承担的职责 |
|---|---|---|
| `models` | 表示原始测量和归约结果的数据结构 | 文件读取、绘图、CLI、科学工作流编排 |
| `io` | 解析外部文件、解析配置、序列化对象 | q 计算、校正、径向平均 |
| `reduction` | 保存归约配置、科学算法和工作流编排 | 用户交互、文件格式解析 |
| `cli` | 参数解析、日志初始化和工作流入口 | 科学算法实现 |
| `resources` | 随包发布的谱仪固定参数 | 每次实验变化或需重新标定的参数 |
| `config` | 用户针对一次归约填写的配置模板 | 硬编码谱仪固定参数 |
| `reference` | 保存历史算法和界面思路 | 正式导入、安装、测试和生产计算 |

依赖应大体保持为：

```text
CLI → IO / reduction
IO  → models / ReductionConfig
reduction algorithms → models / ReductionConfig
models → NumPy 和 Python 标准库
```

正式代码和测试不得依赖 `reference/`。

## 4. 核心数据模型

### 4.1 `Scan`：一次原始测量事实

正式模型位于 [`models/scan.py`](../src/sans_reduction/models/scan.py)。它表示从一个实验文件读取的一次测量，不负责归一化、校正、q 计算或径向平均。

| 字段 | 类型 | 来源 | 含义 |
|---|---|---|---|
| `scan_id` | `str` | 输入文件名去除扩展名 | Scan 标识符 |
| `source_file` | `Optional[str]` | Reader | 原始文件路径 |
| `end_time` | `Optional[datetime]` | ASCII `date + time` | 带 `UTC+08:00` 的实验结束时间 |
| `motor_positions` | `Optional[Tuple[int, int]]` | ASCII 头部 | 两个名义电机位置，单位 mm |
| `count_time` | `Optional[int]` | ASCII 头部 | 整数测量时间，单位 s |
| `monitor_counts` | `Optional[int]` | ASCII 头部 | 入射束 monitor 计数 |
| `parameters` | `Dict[str, str]` | ASCII 头部 | 未提升的剩余元数据 |
| `detector_data` | `Optional[numpy.ndarray]` | ASCII 矩阵 | 二维探测器数据 |
| `processing_info` | `Dict[str, str]` | 后续处理 | 描述性处理信息，不是状态机 |

#### 4.1.1 元数据提升规则

ASCII 头部并不是一个稳定的固定 schema。为了兼顾类型安全和格式扩展性，只有语义稳定、会参与归约计算的字段被提升到 `Scan` 顶层：

- `motor positions` → `motor_positions`
- `count time` → `count_time`
- `monitor counts` → `monitor_counts`
- `date + time` → `end_time`

其他字段保留原始键名和值，继续存入 `parameters`。成功提升后，原始键会从 `parameters` 删除，避免同一信息出现两个来源。

`Scan.add_parameter()` 拒绝添加上述保留键。不要通过直接修改 `parameters` 绕过这项约束。

#### 4.1.2 电机位置和计数时间的整数化

仪器将电机读回值和计数时间以小数形式写入 ASCII，但归约使用的是名义整数设定值：

```text
motor positions = 499.994942,55.000000 → (500, 55) mm
count time = 28800.000                 → 28800 s
```

Reader 的归一化规则为：

- `motor positions` 必须恰好包含两个数值；
- 每个电机读回值与最近整数的偏差不得超过 `0.01 mm`；
- `count time` 与最近整数的偏差不得超过 `1e-6 s`；
- 超过容差时抛出 `ValueError`，不静默取整；
- `Scan` 和 JSON 只保存归一化后的整数值。

原始小数读回值在提升后不会保留于 `parameters`，因此原始 ASCII 文件仍是精确仪器输出的追溯来源，不能用 JSON 完全替代原始实验记录。

#### 4.1.3 时间约定

ASCII 中的 `date` 和 `time` 表示实验结束时间，时区固定为北京时间 `UTC+08:00`。Reader 将两者合并为带时区的 `datetime`：

```text
date = 2026/5/14
time = 1:28:31

→ 2026-05-14T01:28:31+08:00
```

处理规则：

- 两者都缺失：`end_time=None`。
- 只存在一个：拒绝读取并抛出 `ValueError`。
- 格式非法：拒绝读取，不将错误值静默保留为字符串。

#### 4.1.4 结构校验边界

`Scan.validate()` 当前检查：

- `end_time` 必须是带北京时间偏移的 `datetime`。
- `motor_positions` 必须是恰好包含两个整数的元组，单位 mm。
- `count_time` 必须是整数秒。
- `monitor_counts` 必须是整数。
- `detector_data` 必须存在且为二维数组。

它不检查计数时间是否为正数、monitor 计数是否非负、矩阵是否严格为 128×128，也不判断实验值是否具有科学合理性。这些约束若被确定，应通过独立修改和测试加入，不能假设当前模型已经执行。

### 4.2 `IqCurve`：不可变的一维归约结果

正式模型位于 [`models/iq_curve.py`](../src/sans_reduction/models/iq_curve.py)。它表示二维探测器数据完成归约和径向平均后的一条结果曲线。

| 字段 | 类型 | 约束 |
|---|---|---|
| `source_scan_id` | `str` | 非空 |
| `q` | 一维 `float64` 数组 | 非空、有限、非负、严格递增 |
| `intensity` | 一维 `float64` 数组 | 有限；允许负值 |
| `uncertainty` | 一维 `float64` 数组 | 有限且非负 |
| `n_pixels` | 一维 `int64` 数组 | 整数且非负 |
| `q_unit` | `str` | 默认 `1/angstrom`，非空 |
| `intensity_unit` | `str` | 默认 `relative`，非空 |
| `metadata` | `Mapping[str, Any]` | 用于小型结果元数据 |

四个数组必须等长，每个位置共同描述一个 q-bin。`len(curve)` 返回有效 q-bin 数量。

`IqCurve` 采用冻结数据类，并对输入数组执行防御性复制和只读设置。这保证后续 Writer、绘图或拟合代码不能意外改变已经生成的科学结果。`metadata` 也会深拷贝并冻结顶层映射。

`metadata` 预期保存配置快照、相关 Scan ID、归一化方式和绝对标定状态等小型、可序列化信息。当前构造器只验证其为 `Mapping`，尚未逐项验证 JSON 兼容性，因此写入者仍需负责最终序列化检查。

### 4.3 模型之间的边界

| 对象 | 表示什么 | 是否执行计算 | 创建后修改策略 |
|---|---|---|---|
| `Scan` | 原始测量事实 | 否 | 当前可变，但归约算法不应原地修改原始数据 |
| `ReductionConfig` | 一次归约采用的完整参数 | 否 | 冻结，不可修改 |
| `IqCurve` | 一次归约的最终一维结果 | 否 | 冻结，数组只读 |

## 5. ASCII 输入与结果输出

### 5.1 ASCII Reader

公共入口：

```python
from sans_reduction.io import read_ascii_scan

scan = read_ascii_scan("data/sample.txt")
```

当前输入规则：

1. 头部由 `key=value` 行组成。
2. 头部行允许以 `#` 开头。
3. 只包含 `#` 的分隔行表示矩阵开始。
4. 不含 `=` 的头部行被忽略。
5. 矩阵各行使用逗号分隔，并转换为 NumPy 数组。
6. Reader 以只读模式打开原始文件，不得写回或清空实验数据。

提升字段的转换失败或整数读回值超过容差会立即终止读取。其余头部值保持字符串形式。

### 5.2 JSON Writer

公共入口：

```python
from sans_reduction.io import write_scan_json

write_scan_json(scan, "output/sample.json")
```

Writer 会按需创建输出目录，并将：

- `datetime` 转换为 ISO 8601 字符串；
- 整数 `motor_positions` 转换为 JSON 数组；
- `count_time` 保持为整数秒；
- `detector_data` 转换为嵌套数组；
- `parameters` 和 `processing_info` 保留为对象。

当前 JSON 是 `Scan` 的交换和检查格式，不是最终的 `I(q)` 输出格式。

### 5.3 I(q) ASCII Writer

公共入口：

```python
from sans_reduction.io import write_iq_curve

write_iq_curve(curve, "output/sample.iq")
```

[`write_iq_curve()`](../src/sans_reduction/io/iq_writer.py) 只接受已经满足不变量的 `IqCurve`，不在输出阶段重新计算或改变科学结果。输出采用 UTF-8 和 `\n` 换行，结构为：

```text
# format: carr-sans-reduction-iq-ascii
# format_version: 1
# source_scan_id: "sample_001"
# q_unit: "1/angstrom"
# intensity_unit: "counts_per_hour"
# point_count: 128
# metadata_json: {...}
# columns: q<TAB>intensity<TAB>uncertainty<TAB>n_pixels
0.001<TAB>12.5<TAB>0.4<TAB>16
```

scan ID 和单位按 JSON 字符串编码，避免换行或特殊字符破坏头部；metadata 使用禁止 `NaN`/`Infinity` 的紧凑 JSON。浮点列采用 17 位有效数字，可往返保存 `float64`；像素数保持十进制整数。默认使用独占创建模式保护已有结果，只有 `overwrite=True` 才允许替换。序列化校验在创建目录和文件之前执行，非法 metadata 不会留下空结果文件。

## 6. `ReductionConfig` 配置契约

[`ReductionConfig`](../src/sans_reduction/reduction/config.py) 表示一次归约已经解析完成的科学参数。它是冻结数据类，负责类型标准化、范围校验和字段依赖校验，不负责读取 YAML 或执行归约。

### 6.1 几何参数

| 字段 | 单位 | 必填 | 来源/默认值 |
|---|---|---:|---|
| `wavelength_angstrom` | Å | 是 | 用户模板常用值 `6.0`；每次实验确认 |
| `detector_distance_mm` | mm | 是 | `motor_positions[0] + detector_distance_offset_mm` |
| `beam_center_x_pixel` | pixel | 是 | 外部束流寻心结果；暂缺时使用几何中心 |
| `beam_center_y_pixel` | pixel | 是 | 外部束流寻心结果；暂缺时使用几何中心 |
| `pixel_size_x_mm` | mm | 是 | CARR 谱仪默认 `5.0` |
| `pixel_size_y_mm` | mm | 是 | CARR 谱仪默认 `5.0` |

波长、距离和像素尺寸必须为大于零的有限实数。束流中心必须为有限实数，但不限制在当前探测器矩阵内。

### 6.2 q 分箱与归一化

| 字段 | 默认值 | 规则 |
|---|---|---|
| `q_min_inv_angstrom` | `None` | 可只覆盖下限；非负 |
| `q_max_inv_angstrom` | `None` | 可只覆盖上限；必须大于零 |
| `q_bin_count` | `128` | 整数且至少为 2 |
| `q_binning` | `log` | `log` 或 `linear` |
| `normalization_mode` | `monitor` | `monitor`、`time` 或 `none` |

`q_min_inv_angstrom` 和 `q_max_inv_angstrom` 为手动覆盖项。`None` 表示对应边界应由后续 q-map 和有效像素范围自动确定。对数分箱时，显式的 q 下限不能为零。

### 6.3 校正渠道

以下字段已经定义，但对应科学算法尚未进入正式管线：

| 开关/方法 | 默认值 | 相关标量 |
|---|---:|---|
| `subtract_blocked_beam` | `False` | 当前无标量字段 |
| `subtract_dark_current` | `False` | 当前无标量字段 |
| `apply_sensitivity` | `False` | 当前无标量字段 |
| `apply_solid_angle` | `False` | 当前无标量字段 |
| `apply_transmission` | `False` | `sample_transmission` |
| `subtract_empty_cell` | `False` | 可结合 `empty_cell_transmission` |
| `apply_thickness` | `False` | `sample_thickness_cm` |
| `absolute_scale_method` | `none` | `absolute_scale_factor` 用于 `factor` |

当前条件依赖为：

- 启用 transmission 校正时必须提供 `sample_transmission`。
- 同时启用 transmission 和 empty-cell subtraction 时必须提供 `empty_cell_transmission`。
- 启用厚度校正时必须提供 `sample_thickness_cm`。
- `absolute_scale_method=factor` 时必须提供 `absolute_scale_factor`。

上述可选标量必须是大于零的有限实数。模型当前允许略大于 1 的 transmission 值，因为是否施加更严格的科学范围限制尚未确定。

## 7. 配置来源与解析

配置读取入口位于 [`io/config_reader.py`](../src/sans_reduction/io/config_reader.py)：

```python
from sans_reduction.io import read_reduction_config

config = read_reduction_config(
    "config/reduction.yaml",
    scan=scan,
    overrides={"q_bin_count": 256},
)
```

### 7.1 来源优先级

配置按从低到高的优先级合并：

```mermaid
flowchart LR
    A["谱仪固定 YAML"] --> B["用户 YAML"]
    B --> C["显式 overrides"]
    C --> D["加入 Scan 派生距离"]
    D --> E["注入束流中心"]
    E --> F["ReductionConfig 校验"]
```

即：

```text
instrument YAML < user YAML < explicit overrides
```

高优先级来源会覆盖低优先级同名字段。对于可选字段，高优先级显式 `null` 会清除低优先级的值。

### 7.2 谱仪固定配置

默认文件为 [`resources/instruments/carr.yaml`](../src/sans_reduction/resources/instruments/carr.yaml)，当前只包含：

```yaml
pixel_size_x_mm: 5.0
pixel_size_y_mm: 5.0
```

仅当参数由硬件设计决定，并且不会随实验、样品台安装或标定周期变化时，才应放入谱仪固定配置。

### 7.3 用户配置

模板位于 [`config/reduction.yaml`](../config/reduction.yaml)，用于一次实验或一次归约任务。波长当前使用常用值 `6.0 Å`，距离偏移量暂设为 `1000.0 mm`：

- `wavelength_angstrom: 6.0`（常用值，每次实验仍需确认）
- `detector_distance_offset_mm: 1000.0`（临时开发默认值）

`detector_distance_offset_mm` 定义为：

```text
实际样品—探测器距离 - motor_positions[0]
```

因此解析时：

```text
detector_distance_mm
= scan.motor_positions[0]
+ detector_distance_offset_mm
```

偏移量可能为正或负。`1000.0 mm` 仅用于当前无校正径向平均流程，必须在 metadata 中标记为临时来源；样品台重新安装后应重新标定。硬脂酸银标样的具体标定算法尚未实现。

### 7.4 派生字段不能覆盖

以下字段不允许出现在谱仪 YAML、用户 YAML 或显式 `overrides` 中：

- `detector_distance_mm`
- `beam_center_x_pixel`
- `beam_center_y_pixel`

它们必须分别由 Scan 与标定偏移量计算，或通过 `beam_center` 参数注入。省略 `beam_center` 时，配置读取器按 `((width - 1) / 2, (height - 1) / 2)` 生成临时几何中心；`128×128` 探测器对应 `(63.5, 63.5)`。这样可以避免用户配置与测量事实、寻心结果产生多个相互冲突的来源。

### 7.5 配置错误策略

配置读取器会拒绝：

- 不存在或不是文件的路径；
- 非 `.yaml`/`.yml` 文件；
- 语法非法的 YAML；
- 顶层不是 mapping 的 YAML；
- 未知字段和拼写错误；
- 派生字段的外部覆盖；
- 缺失的距离偏移量；
- 缺失、数量错误或包含非整数值的 `scan.motor_positions`；
- 非二元或包含非有限值的束流中心；
- 无法构成有效 `ReductionConfig` 的最终配置。

读取器复制 `overrides`，不会修改调用者传入的映射。

## 8. 科学和坐标约定

### 8.1 探测器坐标

探测器数组按 NumPy 约定访问：

```python
detector_data[y, x]
```

- 左上像素中心为 `(x=0, y=0)`。
- 束流中心允许亚像素坐标。
- 探测器横向移动后，束流中心可能位于数组范围外，因此 `beam_center_x_pixel` 和 `beam_center_y_pixel` 不应被限制在 `0–127`。

### 8.2 电机位置

- `motor_positions` 固定为两个整数，单位 mm。ASCII 中的小数是电机精度造成的读回偏差，不作为归约中的连续位置使用。
- `motor_positions[0]`：探测器沿入射束方向的名义位置，用于求样品—探测器距离。
- `motor_positions[1]`：探测器横向名义位置，当前不直接进入 q 计算；横向移动通过改变束流中心相对探测器的位置扩展可覆盖 q 范围。

### 8.3 monitor 与计数时间

monitor 是位于前端、探测效率较低的中子监测探测器。`monitor_counts` 用于对入射束流进行归一化，以降低来流波动的影响；它不是样品散射强度。

`monitor_counts` 和 `count_time` 均来自 ASCII 头部，属于测量事实，不放入用户 YAML。`count_time` 在 `Scan` 中表示整数秒。`normalization_mode` 决定后续归约算法选择 monitor、time 或不归一化。

[`normalize_detector_data()`](../src/sans_reduction/reduction/normalization.py) 接收二维强度、对应的逐像素方差以及所选模式，返回不可变的 `NormalizationResult`。输入数组不会被修改，结果数组统一转换为只读 `float64`。

monitor 模式归一到每百万 monitor 计数：

```text
scale = 1_000_000 / monitor_counts
intensity_normalized = intensity * scale
variance_normalized = variance * scale**2
```

time 模式使用以秒表示的计数时间，归一到每小时：

```text
scale = 3_600 / count_time_seconds
intensity_normalized = intensity * scale
variance_normalized = variance * scale**2
```

none 模式使用单位缩放，但仍返回独立数组副本。当前模式所需的分母缺失、非整数或不大于零时会明确报错，不会自动退回其他模式。样品和每个参考 Scan 必须使用各自的 monitor 或计数时间分别归一化。

monitor 的泊松相对尺度误差 `1/sqrt(monitor_counts)` 会单独保存在结果中，不加入逐像素方差。该分母由同一扫描的所有像素共享，将来应在径向平均或最终曲线阶段作为相关尺度误差处理。

### 8.4 pixel-to-q 映射

[`calculate_q_map()`](../src/sans_reduction/reduction/q_mapping.py) 接收探测器矩阵形状和已解析的 `ReductionConfig`，返回同形状、只读的 `float64` 二维数组，单位为 `1/angstrom`。该模块只执行平面探测器几何计算，不读取文件、不访问探测器计数，也不执行 mask、q 分箱或径向平均。

对像素中心 `(x, y)`，首先计算它相对束流中心的物理偏移：

```text
dx = (x - beam_center_x_pixel) * pixel_size_x_mm
dy = (y - beam_center_y_pixel) * pixel_size_y_mm
r  = hypot(dx, dy)
```

设轴向样品—探测器距离为 `L`，则：

```text
two_theta = atan2(r, L)
q = (4 * pi / wavelength_angstrom) * sin(two_theta / 2)
```

实现使用完整三角关系而不是小角近似。束流中心可以是亚像素坐标或位于矩阵范围之外；`motor_positions[1]` 不重复参与计算。第一版假定探测器为垂直于入射束的平面，暂不处理探测器倾斜、重力、波长展宽和几何参数不确定度。

### 8.5 q 范围

[`resolve_q_range()`](../src/sans_reduction/reduction/q_range.py) 根据 q-map 和可选布尔 `valid_pixel_mask` 计算自动覆盖范围。未提供 mask 时使用全部有限像素，因此当前得到的是几何覆盖范围；后续 beamstop、坏像素、灵敏度和用户 mask 可以通过同一参数接入。

线性分箱允许自动下限为零；对数分箱会排除零并使用最小正 q。用户可以只覆盖 q 下限、只覆盖 q 上限或同时覆盖两者。手动边界必须位于 mask 后的自动覆盖范围内，越界时直接报错而不静默裁剪。结果保存自动范围、最终范围以及每侧边界的 `auto` 或 `manual` 来源。

[`create_q_bin_edges()`](../src/sans_reduction/reduction/q_range.py) 根据最终范围、`q_binning` 和 `q_bin_count` 创建只读边界数组。线性模式使用等差边界，对数模式使用等比边界；边界数量始终为 `q_bin_count + 1`。最后一个边界由后续径向平均按照包含右端点的语义处理。

### 8.6 径向平均

[`radial_average()`](../src/sans_reduction/reduction/radial_average.py) 接收二维强度、逐像素方差、q-map 和 q-bin edges，执行无权重算术平均并直接构造 `IqCurve`。当前版本不接受 mask，也不执行背景、灵敏度、立体角、透射率、厚度或绝对强度校正。

对包含 `N` 个像素的非空 bin：

```text
q_bin = sum(q_i) / N
I_bin = sum(I_i) / N
variance_stat = sum(variance_i) / N**2
```

monitor 模式的公共相对尺度误差 `r` 在 bin 层加入：

```text
variance_total = variance_stat + (I_bin * r)**2
uncertainty = sqrt(variance_total)
```

该尺度项在不同 q-bin 之间相关，结果 metadata 会保留这一事实。空 bin 会被删除而不是输出零或 `NaN`；最后一个区间包含其右端点，确保最大 q 像素不会遗漏。输出单位沿用归一化结果，仍是 `counts`、`counts_per_hour` 或 `counts_per_million_monitor`，不能标记为绝对单位 `1/cm`。

### 8.7 简化 reduction pipeline

[`reduce_scan()`](../src/sans_reduction/reduction/pipeline.py) 接收已经解析完成的 `Scan` 和 `ReductionConfig`，按固定顺序编排：

```text
校验 Scan 与配置
→ 原始非负计数作为强度，并以 counts 初始化泊松方差
→ monitor/time/none 归一化
→ calculate_q_map()
→ resolve_q_range()
→ create_q_bin_edges()
→ radial_average()
→ IqCurve
```

pipeline 不读取文件、不解析 YAML、也不写结果文件，这些仍由 `io` 层负责。它不会原地修改 `Scan`；配置快照、归一化参数、自动/手动 q 边界来源、分箱信息和 pipeline 版本会自动写入结果 metadata。调用者可以补充样品或几何来源 metadata，但 `reduction_pipeline`、`reduction_config`、`normalization` 和 `q_range` 四个自动生成字段始终以实际计算值为准。

当前版本只接受非负原始计数并使用 `variance_i = counts_i`。任一 mask、背景/暗场、灵敏度、立体角、透射率、空容器、厚度或绝对标定开关被启用时，pipeline 会抛出 `NotImplementedError`，而不是静默生成缺少所声明处理步骤的结果。

## 9. 公共 API 与当前工作流

当前正式导出接口包括：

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
    DEFAULT_INSTRUMENT_CONFIG_PATH,
    IQ_ASCII_FORMAT_VERSION,
    read_ascii_scan,
    read_config_mapping,
    read_reduction_config,
    write_iq_curve,
    write_scan_json,
)
```

当前可执行的组合流程为：

```python
from sans_reduction.io import (
    read_ascii_scan,
    read_reduction_config,
    write_iq_curve,
    write_scan_json,
)
from sans_reduction.reduction import reduce_scan

scan = read_ascii_scan("data/sample.txt")

config = read_reduction_config(
    "config/reduction.yaml",
    scan=scan,
)

curve = reduce_scan(
    scan,
    config,
    metadata={
        "geometry": {
            "beam_center_source": "detector_geometric_center",
            "detector_distance_offset_mm": 1000.0,
            "detector_distance_offset_source": "temporary_default",
        },
    },
)

write_scan_json(scan, "output/sample.json")
write_iq_curve(curve, "output/sample.iq")
```

这里展示的是当前稳定的简化 Python 工作流。`reduce_scan()` 自动把原始非负计数作为泊松方差初值，并生成未经 mask、校正和绝对标定的相对强度 `IqCurve`。文件读取、配置解析和结果写出仍保持为独立 IO 步骤。

### 9.1 CLI

已实现的命令：

```powershell
sans-reduce convert <input.txt> -o <output.json>
sans-reduce reduce <input.txt> --config <reduction.yaml> -o <output.iq>
```

`reduce` 负责 CLI 边界的文件路径和交互参数，随后严格按以下顺序调用正式 API：

```text
read_ascii_scan()
→ read_reduction_config()
→ reduce_scan()
→ write_iq_curve()
```

`--beam-center X_PIXEL Y_PIXEL` 可注入显式束流中心；省略时由配置读取器使用几何中心。`--instrument-config` 可替换随包谱仪配置。输出默认受覆盖保护，只有 `--overwrite` 才会替换已有文件。CLI 会在 metadata 中记录三个输入文件的绝对路径、束流中心来源和解析后的距离偏移量。

命令成功返回退出码 `0`；预期的文件、配置、输入数据、未实现校正或覆盖冲突错误会记录简洁原因并返回 `1`。普通模式不输出 traceback，`--verbose` 会把异常栈写入 DEBUG 日志以便排查。科学算法仍全部位于 `reduction`，CLI 不复制任何计算逻辑。

### 9.2 日志边界

只有 [`cli.main()`](../src/sans_reduction/cli.py) 调用 `setup_logging()`。其他模块只通过各自的 `logging.getLogger(__name__)` 发送日志，不能调用 `basicConfig()`，从而保证 notebook 或下游程序仍能自行决定日志处理方式。

- INFO：记录命令开始、Scan 摘要、关键配置、曲线摘要和输出完成；
- DEBUG：记录 ASCII/配置读取、归一化比例、q-map 范围、最终 q 边界、分箱和 Writer 细节；
- ERROR：在 CLI 顶层统一记录可预期失败。

终端日志写入标准错误流；`--log-file` 增加 UTF-8 追加模式文件处理器，不替代终端输出。`--verbose` 和 `--log-file` 是全局参数，应位于子命令之前。重复调用 `setup_logging()` 时使用 `force=True` 替换旧处理器，避免测试或嵌入调用产生重复日志。

## 10. 异常处理原则

开发新模块时应保持以下规则：

1. 类型不符合接口契约时使用 `TypeError`。
2. 类型正确但数值、格式或字段组合非法时使用 `ValueError`。
3. 文件不存在时使用 `FileNotFoundError`。
4. 不静默修复损坏的科学元数据。
5. 标定参数不得被无来源的默认值静默替代；开发阶段的临时默认值必须明确标注，并随结果记录来源。
6. 构造成功的数据对象必须满足其结构不变量。
7. 科学合理性校验与数据结构校验应明确分层。
8. 包装底层异常时应保留字段名或配置来源，便于定位错误。

## 11. 测试策略

### 11.1 当前测试分层

| 测试文件 | 覆盖范围 |
|---|---|
| `test_ascii_reader.py` | 头部、矩阵、字段提升、时间和非法输入 |
| `test_cli.py` | reduce/convert、日志、退出码、覆盖和束流中心参数 |
| `test_iq_writer.py` | I(q) 版本头、数值精度、metadata、路径和覆盖保护 |
| `test_json_writer.py` | Scan JSON 结构和目录创建 |
| `test_io_pipeline.py` | ASCII → Scan → JSON 集成流程 |
| `test_iq_curve.py` | IqCurve 类型、不变量和不可变性 |
| `test_reduction_config.py` | 配置默认值、范围和条件依赖 |
| `test_config_reader.py` | YAML 解析、来源优先级和派生参数 |
| `test_normalization.py` | monitor/time/none 归一化与方差传播 |
| `test_pipeline.py` | 简化编排、溯源、失败保护及 I(q) Writer 集成 |
| `test_q_mapping.py` | 像素几何到 q 的映射及边界条件 |
| `test_q_range.py` | 自动 q 范围、手动边界和分箱边界解析 |
| `test_radial_average.py` | 无 mask 径向平均、误差传播与简化端到端流程 |

真实 Silver 文件用于 Reader 行为验证；当前 q 映射、范围解析和径向平均主要使用解析几何与合成数据验证。进入正式数据处理前，还应加入已知标准样品或受控参考数据的科学回归测试。

### 11.2 模块完成标准

一个功能分支合并前至少应满足：

- 新行为具有对应的单元测试；
- 跨模块行为具有必要的集成测试；
- 相关测试和完整测试通过；
- `git diff --check` 通过；
- 工作区不包含测试临时文件；
- 公共接口、单位或配置来源变化已同步更新本文档；
- 未将 `reference/` 中的代码重新引入正式依赖。

推荐运行：

```powershell
.\.venv\Scripts\python.exe -m pytest test -q `
  --basetemp=output\pytest-run -p no:cacheprovider

git diff --check
git status
```

## 12. 开发和 Git 工作流

本项目采用“一个稳定主分支 + 短期主题分支”的轻量策略。

### 12.1 分支规则

- `master` 是唯一长期分支，应保持可安装和测试通过。
- 开始具体任务时，从最新 `master` 创建一个短期分支。
- 一个分支只处理一个主题。
- 不长期维护 `develop`、`release` 或 `hotfix` 分支。
- 未验证的科研算法优先使用 `experiment/` 分支。
- 完成并测试后，以 `--ff-only` 合并回 `master`。
- 合并后使用 `git branch -d` 安全删除本地主题分支。

推荐前缀：

| 前缀 | 用途 | 示例 |
|---|---|---|
| `feature/` | 新功能 | `feature/q-mapping` |
| `fix/` | Bug 修复 | `fix/ascii-parser` |
| `refactor/` | 不以新增功能为目标的结构调整 | `refactor/config-fields` |
| `test/` | 独立测试建设 | `test/reduction-regression` |
| `docs/` | 文档 | `docs/developer-guide` |
| `experiment/` | 尚未完成科学验证的算法 | `experiment/silver-calibration` |
| `chore/` | 工程维护 | `chore/add-ci` |

### 12.2 Commit 约定

提交信息使用中文 Conventional Commits：

```text
<type>(<scope>): <中文描述>
```

示例：

```text
feat(reduction): 实现像素到 q 的映射
fix(io): 修复缺失头字段时的错误信息
test(config): 增加配置来源优先级测试
docs: 更新开发者技术指南
```

公开接口发生不兼容变化时使用 `!`，并在正文说明迁移方法：

```text
refactor(scan)!: 调整 Scan 公共字段
```

## 13. 关键设计决策

### 13.1 不完全扁平化 ASCII 头部

完整扁平化会把不稳定、可能包含空格或发生命名冲突的仪器字段扩散到 `Scan` schema。当前选择“核心字段提升 + 扩展字典”，既为计算字段提供类型和 IDE 支持，又保留仪器格式的扩展能力。

### 13.2 只保留一个正式 `Scan`

旧的 `sans_reduction.scan.Scan` 与当前 IO 管线不兼容，并曾将绘图依赖带入数据模型。该实现已经退出正式包。`EfficiencyCalibrator.py` 和 `plot.py` 被移到 `reference/`，仅供重新设计时参考。

### 13.3 配置与测量事实分离

波长、归约选择和标定偏移属于配置；monitor 计数、计数时间和电机位置属于 Scan；实际距离和束流中心属于派生结果。分离来源可以避免相同物理量被多个文件重复定义。

### 13.4 配置和结果采用不可变设计

归约开始后修改配置，或在输出阶段修改结果数组，都会破坏可重复性。因此 `ReductionConfig` 被冻结，`IqCurve` 同时冻结字段和数组。计算模块应创建新的中间数组和结果对象，而不是修改已有结果。

### 13.5 参考实现与正式代码隔离

历史代码可以保留算法思路，但若继续位于正式包中，会造成错误导入、伪公共 API 和 pytest 收集问题。重新实现效率校准或绘图时，应基于当前模型和测试体系重新设计，而不是直接复制回 `src/`。

### 13.6 区分仪器读回值与归约设定值

电机位置和计数时间在物理语义上是整数设定值，但仪器文件可能包含很小的小数读回偏差。Reader 只在明确容差内将其归一化为整数；超过容差则报错。这既避免把仪器格式细节扩散到归约模型，也防止将真正的非整数输入无条件截断或四舍五入。

## 14. 后续开发顺序

建议按依赖关系逐步实现：

1. **束流中心模块**：默认使用直接束数据，输出 `(x_pixel, y_pixel)`。
2. **距离标定模块**：使用硬脂酸银标样求 `detector_distance_offset_mm`。
3. **q-map 模块**：基础几何计算已实现；合入正式归约前仍需使用已知几何或标准样品进行科学验证。
4. **q 范围解析**：已实现自动覆盖、可选 mask、单侧手动边界和线性/对数分箱边界。
5. **归一化模块**：已实现每百万 monitor 计数、每小时和 none 三种模式，并传播逐像素方差。
6. **基础 mask 与校正管线**：逐项实现已预留开关，明确顺序和误差传播。
7. **径向平均模块**：已实现无 mask 算术平均、逐像素方差传播、monitor 公共尺度误差和空 bin 过滤。
8. **结果构造和 Writer**：已实现 `IqCurve` 和版本化 UTF-8 I(q) ASCII 文件格式。
9. **reduction pipeline**：已实现统一、可测试的无 mask `reduce_scan()` 公共入口。
10. **CLI 接入**：已实现 `sans-reduce reduce` 调用简化 pipeline；批处理仍待实现。

每个科学算法进入 `master` 前，除软件单元测试外，还应有已知标准样品或可信参考实现的结果对比。

## 15. 文档维护规则

以下变化必须同步更新本文档：

- 公共导入路径或函数签名变化；
- `Scan`、`IqCurve` 或 `ReductionConfig` 字段变化；
- 单位、坐标或时间约定变化；
- 配置来源和优先级变化；
- 新校正算法从“预留”变为“已实现”；
- CLI 行为变化；
- 测试门槛或 Git 工作流变化。

README 应继续面向安装和最终用户使用；本文档负责开发者所需的架构、接口、不变量和设计理由。算法公式、标定实验过程或文件格式变得足够复杂后，应在 `docs/` 下拆分专题文档，并从本文档链接过去。
