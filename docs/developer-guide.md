# carr-sans-reduction 开发者指南

本文说明当前简化规约流程的数据契约、模块边界和双输出格式。科学假设以代码和测试为最终依据。

## 1. 设计边界

当前 pipeline 只完成：

```text
样品原始计数 ─→ 泊松方差 ─→ 独立归一化 ─→ I·Ω₀/Ω ─→ 可选 I/T ─┐
                                                                   ├→ 可选空 Cell 扣除
空 Cell 计数 ─→ 泊松方差 ─→ 独立归一化 ─→ I·Ω₀/Ω ─→ 可选 I/T ─┘
→ 可选按样品厚度（mm）归一化
→ 可选 beamstop 阴影自动 mask
→ q-map
→ 配置 mask 与自动 mask 合并
→ 最终 mask 后的 q 范围和 bin edges
→ 可选应用本测量空气直射束 I0 的绝对标定
→ 最终 mask 后的无权径向平均
→ I(q)
```

以下功能仍不参与计算：

- dark current 和探测器灵敏度校正；
- 独立 blocked-beam 测量的数值扣除；
- q 分辨率及 `Sigma Q`。

配置中启用未实现步骤，或向 pipeline 传入 blocked beam 测量，都会抛出
`NotImplementedError`。立体角修正始终执行，没有 YAML flag 或 CLI
停用选项。批量 CLI 会从样品信息中的直射束文件自动计算透射率，并将标量
写入本次解析后的 `ReductionConfig`；独立透射率命令仍用于诊断报告。
绝对标定开启时，CLI 使用每条样品测量的 `air_direct` 和衰减片透过率计算
I0，再按对应样探距求乘法因子。I0 ROI 与透射率 ROI 分别配置。

## 2. 模块结构

```text
src/sans_reduction/
├── cli.py
├── logging_config.py
├── calibration/
│   ├── beam_center.py
│   ├── detector_distance.py
│   └── transmission.py
├── models/
│   ├── scan.py
│   ├── iq_curve.py
│   └── workflow.py
├── io/
│   ├── ascii_reader.py
│   ├── calibration_writer.py
│   ├── iq_writer.py
│   ├── output_naming.py
│   ├── scan_group.py
│   ├── workflow_config_reader.py
│   ├── workflow_loader.py
│   └── snapshot_writer.py
└── reduction/
    ├── config.py
    ├── beamstop_mask.py
    ├── mask.py
    ├── normalization.py
    ├── solid_angle_correction.py
    ├── q_mapping.py
    ├── q_range.py
    ├── radial_average.py
    ├── reference_subtraction.py
    ├── absolute_calibration.py
    ├── result.py
    ├── thickness_correction.py
    ├── transmission_correction.py
    └── pipeline.py
```

批量规约显式接收仪器 YAML、批次 YAML 和 sample-info YAML。
三者 ID 必须为 `carr-sans-30m`。标定子命令暂时仍显式接收其专用配置。

IO 模块负责文件格式，reduction 模块负责科学计算，models 只保存基础数据。pipeline 是编排入口，不承担命令行解析或路径命名。

## 3. 核心数据契约

### 3.1 `Scan`

[`Scan`](../src/sans_reduction/models/scan.py) 表示一次已解析测量，保存：

- `scan_id`、原始路径、北京时间结束时间；
- 两个整数电机位置；
- 整数计数时间和 monitor counts；
- 其余头部参数；
- 二维探测器矩阵；
- 解析或处理信息。

ASCII Reader 将接近整数的仪器浮点文本按既定容差提升为整数，原始文件仍是仪器记录的真值来源。

### 3.2 `ReductionInputs`

[`ReductionInputs`](../src/sans_reduction/reduction/result.py) 明确区分科学角色：

```python
ReductionInputs(
    sample_scattering=sample_scan,
    empty_cell_scattering=None,
    blocked_beam=None,
    valid_pixel_mask=None,
)
```

`empty_cell_scattering` 就是背景，不再定义额外 background 字段。启用
`subtract_empty_cell` 时必须提供该输入；未启用时提供输入也会失败，避免
静默忽略。YAML mask 先解析为 `MaskDefinition`，再编译成
`valid_pixel_mask`；该可选二维布尔矩阵以 `True` 表示有效像素，省略时
pipeline 构造全 `True` 矩阵。

### 3.3 `ReductionResult`

pipeline 返回一个不可变的 [`ReductionResult`](../src/sans_reduction/reduction/result.py)，而不是只返回 `IqCurve`。其中保存：

- 三类输入的只读 `ScanSnapshot`；
- 完整 `ReductionConfig`；
- `raw_counts` 和泊松 `raw_variance`；
- 样品及可选空 Cell 的 `NormalizationResult`；
- 必有样品及可选空 Cell `SolidAngleCorrectionResult`，包含每像素立体角、
  束轴参考立体角、无量纲相对修正因子和修正后的二维强度/方差；
- 可选样品及空 Cell `TransmissionCorrectionResult`；
- 可选 `ThicknessCorrectionResult`，厚度和输出单位均使用 mm；
- 最终 `reduced_intensity` 和 `reduced_variance`；
- 配置 `configured_valid_pixel_mask`、可选 `BeamstopMaskResult` 和最终只读
  `valid_pixel_mask`；
- `q_map`、`ResolvedQRange` 和 `q_bin_edges`；
- 最终 `IqCurve`；
- 标题和唯一一次生成的带时区完成时间；
- 完整 provenance。

输入 scan、字典或工作数组在规约后被修改，不会反向改变结果对象。

## 4. 简化 pipeline

[`reduce_scan()`](../src/sans_reduction/reduction/pipeline.py) 的公共接口为：

```python
result = reduce_scan(
    ReductionInputs(sample_scattering=scan),
    config,
    metadata={"operator": "..."},
)
```

执行顺序：

1. 校验 `ReductionInputs`、`Scan`、`ReductionConfig` 和 metadata；
2. 校验空 Cell 开关与输入的对应关系，并拒绝尚未实现的参考输入和校正开关；
3. 将有限、非负探测器数据复制为 `float64 raw_counts`；
4. 令 `raw_variance = raw_counts`，采用独立泊松像素方差；
5. 分别对样品和可选空 Cell 调用 `normalize_detector_data()`；
6. 分别调用 `apply_solid_angle_correction()`，强制对样品和空 Cell
   应用束轴参考的相对立体角修正；
7. 启用透射率矫正时，分别调用 `apply_transmission_correction()`；
8. 启用空 Cell 扣除时，强度相减、独立像素方差相加；
9. 启用厚度归一化时，用 `sample_thickness_mm` 除强度，用其平方除方差；
10. 启用 `auto_mask_beamstop` 时，在扣除后的二维强度上自适应检测束芯暗
   连通域，并与配置有效像素 mask 合并；
11. 调用 `calculate_q_map()`；
12. 使用最终 mask 调用 `resolve_q_range()` 和 `create_q_bin_edges()`；
13. 使用同一最终 mask 调用 `radial_average()`，分别传播样品和空 Cell 的
    monitor 相关尺度误差；
14. 生成一次北京时间完成时间并构建 `ReductionResult`。

### 4.1 归一化

- monitor：`scale = 1_000_000 / monitor_counts`；
- time：`scale = 3_600 / count_time_seconds`；
- none：`scale = 1`。

强度乘 `scale`，独立像素方差乘 `scale²`。monitor 分母的共享泊松不确定度单独记录为 `1/sqrt(monitor_counts)`，径向平均时作为相关尺度项合并，避免把同一分母误当作独立像素噪声。

### 4.2 立体角修正

[`apply_solid_angle_correction()`](../src/sans_reduction/reduction/solid_angle_correction.py)
将探测器视为垂直入射束的平面矩形像素。对面积
`A = pixel_size_x_mm * pixel_size_y_mm`、样探距 `L` 和像素中心径向偏移
`r`：

```text
Omega = A * L / (L² + r²)^(3/2)
Omega_reference = A / L²
C_relative = Omega_reference / Omega = (1 + r²/L²)^(3/2)
I_relative = I_normalized * C_relative
V_relative = V_normalized * C_relative²
```

### 4.3 厚度归一化

[`apply_thickness_correction()`](../src/sans_reduction/reduction/thickness_correction.py)
在可选空 Cell 扣除之后执行。厚度只接受毫米：

```text
I_per_mm = I / sample_thickness_mm
V_per_mm = V / sample_thickness_mm²
```

输出单位在输入强度单位后追加 `_per_mm`。旧的
`sample_thickness_cm` 字段不再接受，也不做隐式单位换算。

`Omega` 和 `Omega_reference` 单位为 sr，二者之比无量纲，因此修正前后
强度单位保持不变。该步骤始终执行，不读取配置开关，也没有 CLI
停用入口。样品与空 Cell 使用同一几何矩阵；若两次扫描记录的探测器电机
位置不同，pipeline 拒绝逐像素扣除。输出单位依次为 `counts`、
`counts_per_hour` 或 `counts_per_million_monitor`。

这是像素中心微分面积近似，适用于当前平面探测器模型。结果表示归一到束轴
参考像素立体角的相对强度，不是每球面度强度；在完成灵敏度和绝对标定
之前，不能解释为 `cm^-1` 绝对微分散射截面。

### 4.3 透射率矫正

[`apply_transmission_correction()`](../src/sans_reduction/reduction/transmission_correction.py)
作用于已经完成相对立体角修正的二维数据：

```text
I_corrected = I_relative / T
V_corrected = V_relative / T²
```

启用 `apply_transmission` 时必须提供正且有限的 `sample_transmission`。
如果还启用 `subtract_empty_cell`，也必须提供
`empty_cell_transmission`；样品和空 Cell 分别使用各自的标量，矫正后
才相减。当前 `ReductionConfig` 没有透射率不确定度字段，因此 `T` 被视为
精确量。monitor 的相对尺度不确定度在乘以 `1/T` 后保持不变，径向平均
使用矫正后的样品和空 Cell 强度分别传播。

### 4.4 直射束 I0 绝对标定

批次 YAML 中的 `absolute_calibration.enabled` 控制绝对标定。启用时必须同时
启用透射率校正与厚度归一化；每条样品测量必须提供 `air_direct` 与
`air_direct_attenuator_transmission`。未用衰减片时明确填写 `1.0`；使用衰减片
时填写实测透过率 `0 < T_att <= 1`。可选填写
`air_direct_attenuator_relative_standard_uncertainty`，默认 `0.0`。旧的
`absolute_scale`、参考曲线拟合和标样列表不再接受。

I0 ROI 与透射率 ROI 使用同一束斑识别算法，但各自配置。批次模板
[`config/batch.yaml`](../config/batch.yaml)
为 I0 使用 2 次 ROI 扩张，透射率使用 0 次；前者纳入直射束尾部，后者用于
稳定计算样品与空气直射束之比。每条样品关联自身的空气直射束；多个散射
探测器位置可以复用该文件，各位置仍分别按自身样探距 L 计算参考像素立体角。

现有规约先按透射率校正、扣除空 Cell，再除以样品厚度（mm）；相对立体角
校正把每像素强度统一到束轴参考像素。最后应用：

```text
I0_measured = sum_ROI(air_direct counts) × normalization_scale
I0 = I0_measured / T_att
Omega0(L) = pixel_size_x × pixel_size_y / L²
C(L) = 10 / [I0 × Omega0(L)]
I_absolute = C(L) × I_before_absolute
Var_pixel_absolute = C(L)² × Var_pixel_before_absolute
```

`10` 把按 mm 归一化的强度换算成按 cm 归一化；样品透射率已在前一步应用，
这里不重复除以透射率。`ResolvedAbsoluteCalibration` 保存 I0、ROI、衰减片
输入与因子，`AbsoluteCalibrationResult` 保存应用后的二维强度和方差。
快照的 `absolute_calibration_json` 与 `absolute_calibration_roi_mask` 可供复核。

I0 的相对尺度标准不确定度包括直射束 ROI 泊松计数、monitor 泊松项
（monitor 归一化时）及配置的衰减片透过率不确定度，并作为共享尺度项进入
一维 `Sigma I(Q)`。样品透射率统计不确定度及其与 I0 共用直射束的协方差、
样品厚度、像素几何和 ROI 选择的系统不确定度尚未纳入该列。

SRM3600 仅用于离线核查，不参与标定因子的计算或主规约流程。

### 4.5 q-map 与 q 范围

q-map 使用波长、样品到探测器距离、像素尺寸和束流中心计算每个像素的散射矢量模。像素坐标遵循 NumPy 的 `detector_data[y, x]`。

自动范围来自 mask 后有效、有限 q 值的实际覆盖；log binning 排除 `q=0`。
手动 `q_min` 或 `q_max` 必须落在 mask 后的自动覆盖范围内，不会被静默
裁剪。bin edges 可为线性或对数。

### 4.6 径向平均

当前支持有效像素 mask，但不使用加权平均。mask 只参与像素选择，不修改
任何二维强度或方差数组。每个非空 bin 保存：

- bin 内 q 的算术平均；
- bin 内相对立体角修正后强度的算术平均；
- 独立像素方差传播及共享 monitor 尺度项得到的 `Sigma I(Q)`；
- 参与像素数。

空 bin 从最终 `IqCurve` 删除。尚无 q-resolution 模型，因此不生成 `Sigma Q`。

### 4.7 Mask 定义

仪器配置读取器把 `detector.mask.regions` 解析为不可变
`MaskDefinition`；`compile_valid_pixel_mask()` 根据仪器探测器尺寸生成
`True = 有效` 的二维矩阵。当前支持包含端点的 `rectangle` 和指定宽度的
`edge`，所有启用区域取并集。解析器拒绝重复键、未知字段、重复区域名、
越界坐标、无效边缘宽度和探测器尺寸不匹配。

### 4.8 Beamstop 阴影自动 mask

`auto_mask_beamstop: true` 启用无仪器尺寸参数的
`detect_beamstop_mask()`。检测在空 Cell 扣除后、q-map 之前执行：

1. 对 `reduced_intensity` 做仅供检测使用的 `3×3` 中值滤波；
2. 从束流中心附近的自动 seed 开始逐像素扩大圆形窗口；
3. 每个窗口从有效像素自身计算 Otsu 阈值；
4. 对低强度像素开闭运算、填孔，并选择与 seed 相交的八连通域；
5. 要求候选不接触窗口边界、外侧高强度像素比例至少为 75%、阴影和外环
   差异至少为 `5σ`，且连续两次扩窗面积保持稳定；
6. 窗口最大只扩展到束芯内接探测器半径的一半，防止大尺度散射起伏被当作
   beamstop；
7. 对结果向外膨胀一个像素作为边缘安全量。

这些是固定算法契约，不是需要用户输入的仪器参数。检测失败会抛出
`BeamstopDetectionError`。最终 mask 为：

```text
valid_pixel_mask
  = configured_valid_pixel_mask AND NOT beamstop_shadow_mask
```

三个 mask 在 `ReductionResult` 和 HDF5 中分别保存。原始、归一化及扣除后
的二维强度和方差均不会因 mask 被改成零或 `NaN`。

## 5. 用户 `.dat` 契约

[`write_iq_curve()`](../src/sans_reduction/io/iq_writer.py) 接收完整 `ReductionResult`，只输出用户需要的信息：

```text
<generated_output_stem> I(Q), reduction completed at <ISO-8601 time>
Q<TAB>I(Q)<TAB>Sigma I(Q)
<q unit><TAB><I unit><TAB><I unit>
<q><TAB><I><TAB><dI>
```

约束：

- 后缀必须为 `.dat`；
- UTF-8，固定三行普通表头；
- 没有 `#`、键值对、JSON metadata 或 `# columns:`；
- 不输出 `n_pixels` 或虚假的 `Sigma Q`；
- 数值使用十位小数的科学计数法；
- 默认禁止覆盖，写入过程使用同目录临时文件和原子替换。

这种格式以 Origin 等绘图软件的直接导入为优先目标。

## 6. 开发 HDF5 快照契约

[`write_reduction_snapshot()`](../src/sans_reduction/io/snapshot_writer.py) 写出版本化 HDF5。默认 CLI 路径为：

```text
output/snapshots/<generated_output_stem>.h5
```

结构概览：

```text
/
├── attrs
│   ├── format
│   ├── format_version
│   ├── sample_scan_id
│   ├── title
│   └── reduction_completed_at
├── inputs/
│   ├── sample_scattering/
│   │   ├── scan_metadata_json
│   │   └── detector_data
│   ├── empty_cell_scattering/
│   ├── blocked_beam/
│   └── source_documents/
│       ├── raw_scan/{text + path/hash/size attrs}
│       ├── configuration/{...}
│       ├── mask/{...}
│       └── groups/<role>/<index>/{...}
├── configuration/
│   ├── resolved_reduction_config_json
│   └── resolved_mask_definition_json
├── intermediate/
│   ├── raw_counts
│   ├── raw_variance
│   ├── normalized_intensity
│   ├── normalized_variance
│   ├── solid_angle_sr
│   ├── relative_solid_angle_correction_factor
│   ├── solid_angle_corrected_intensity
│   ├── solid_angle_corrected_variance
│   ├── solid_angle_correction_json
│   ├── transmission_corrected_intensity [optional]
│   ├── transmission_corrected_variance [optional]
│   ├── transmission_correction_json [optional]
│   ├── empty_cell_transmission_corrected_* [optional]
│   ├── empty_cell_solid_angle_corrected_* [optional]
│   ├── thickness_normalized_* [optional]
│   ├── thickness_correction_json [optional]
│   ├── absolute_calibrated_intensity [optional]
│   ├── absolute_calibrated_variance [optional]
│   ├── absolute_calibration_roi_mask [optional]
│   ├── absolute_calibration_json [optional]
│   ├── configured_valid_pixel_mask
│   ├── beamstop_shadow_mask
│   ├── beamstop_detection_json
│   ├── valid_pixel_mask
│   ├── q_map
│   ├── q_bin_edges
│   ├── normalization_json
│   └── resolved_q_range_json
├── result/
│   ├── q
│   ├── intensity
│   ├── uncertainty
│   ├── n_pixels
│   └── curve_metadata_json
└── provenance/
    ├── reduction_provenance_json
    ├── software_versions_json
    └── command_line_json
```

数值数组使用 gzip、shuffle 和 Fletcher32。JSON dataset 使用严格 JSON，禁止 `NaN` 和 `Infinity`。原始文档按字节读取后以 UTF-8 保存，因此保留原换行形式；SHA-256 对原字节计算。

Python 库调用可省略原始扫描、空 Cell、配置和 mask 的源文件路径，此时快照仍保存
计算状态，但相应 `provided` 属性为 false。批量 CLI 在 `groups` 下归档
五类测量文件以及仪器、批次、样品信息三份 YAML。启用绝对标定后，I0 ROI
与因子记录在中间结果中；内嵌 mask 的解析结果不含独立 `version` 字段。

## 7. CLI 输出规则

```powershell
sans-reduce reduce `
  --instrument-config carr-sans-30m.yaml `
  --batch-config batch.yaml `
  --sample-info sample_info.yaml `
  --output-dir output
```

CLI 从样品名、样品光阑直径、波长和样品散射头中的探测器电机位置计算
两个路径：

```text
output/<sample>_<aperture>mm_<wavelength>A_<position>m.dat
output/snapshots/<same-stem>.h5
```

数值格式去除无意义末尾零且不使用科学计数法。重复 stem、路径分隔符、
控制字符或 Windows 非法文件名字符都会失败。批次先解析全部配置、扫描、
名称和目标；任一目标已存在且未指定 `--overwrite` 时不开始数值规约。

规约成功后先写详细快照，再写体积小且结构简单的用户曲线。两个 Writer 都先完成临时文件，再原子替换最终路径。

## 8. 透射率矫正、空 Cell 扣除与参考信号扩展点

当前空 Cell 扣除顺序为：

```text
sample raw counts ─→ independent normalization ─→ / Ω ─→ optional / T_sample ─┐
                                                                              ├→ sample - empty Cell
empty Cell counts ─→ independent normalization ─→ / Ω ─→ optional / T_empty ─┘
→ optional / sample_thickness_mm
```

样品与空 Cell 使用各自的 monitor counts 或计数时间，以及各自的透射率。
矫正后的逐像素强度相减，两个独立且经过 `1/T²` 缩放的泊松方差相加；
monitor 分母引入的相关尺度误差在径向平均时分别传播。厚度归一化作用于
扣除后的样品信号和各尺度不确定度分量。

- CLI 从 sample-info 的 `empty_cell_scattering` 数组读取背景文件；
- `subtract_empty_cell: true` 与 `empty_cell_scattering` 必须同时存在；
- 样品和空 Cell 探测器矩阵形状及探测器电机位置必须一致；
- HDF5 保存空 Cell 原始数据、归一化结果、可选透射率矫正中间量、最终
  扣除矩阵和 `subtraction_status=applied`；
- blocked beam 仍保留组和 `subtraction_status=not_implemented`。

提供 blocked beam scan 或启用对应开关仍会立即失败。

## 9. 透射率计算

[`calculate_transmission()`](../src/sans_reduction/calibration/transmission.py)
接收移开 beamstop 后的直射束 `Scan` 和样品或空 Cell 透射束 `Scan`。
它不接收背景扫描，也不进行暗计数、空 Cell、挡束或局部环带背景扣除。

计算顺序：

1. 校验两幅有限、非负二维计数矩阵的形状一致；
2. 合并可选 `valid_pixel_mask`；
3. 将无效像素替换为有效像素中位数，只在 ROI 检测工作图中使用；
4. 使用 `3×3` 中值滤波抑制孤立热像素，再做轻微高斯平滑；
5. 取平滑图有效像素中位数为分割基线、`99.9` 百分位为稳健峰值，在两者之间按 `threshold_ratio` 计算阈值；
6. 对阈值 mask 做方形核闭运算和孔洞填充；
7. 只保留包含平滑图最大值的八连通区域，并按显式配置选择是否膨胀；
8. 对直射束和透射束应用完全相同的 ROI；
9. 使用 `normalize_detector_data()` 按 monitor、time 或 none 模式分别归一化；
10. 从未经滤波、未经背景扣除的原始计数分别积分 ROI，计算归一化积分之比；
11. 传播探测器泊松方差及 monitor 分母的泊松尺度误差。

monitor 模式的等价标量公式为：

```text
T = (S / M_s) / (D / M_d)
```

其中 `S` 和 `D` 是同一 ROI 内的透射束与直射束原始总计数。独立泊松
假设下：

```text
(sigma_T / T)^2 = 1/S + 1/D + 1/M_s + 1/M_d
```

`TransmissionResult` 保存只读二维 `roi_mask`、阈值参数、原始/归一化
积分、透射率和统计标准不确定度。透射率计算不生成或保存束流中心。
YAML 格式
`carr-sans-transmission-calculation` 还保存完整 ROI 像素坐标、分割
基线、稳健峰值及形态学参数。CLI：

```powershell
sans-reduce calculate-transmission `
  --instrument-config config/carr-sans-30m.yaml `
  --batch-config config/batch.yaml `
  --sample-info config/sample_info_example.yaml `
  --measurement-index 0 `
  --target sample `
  -o transmission.yaml
```

CLI 通过三级 YAML 选择数据。`sample` 目标读取 `air_direct` 和
`sample_direct`，`empty-cell` 目标读取 `air_direct` 和
`empty_cell_direct`；归一化、ROI 参数和内嵌 mask 分别来自批次与仪器
配置。生成报告不会自动改写配置。批量规约启用 `apply_transmission` 后会
对同一测量自动执行这两种计算，并按第 4.3 节的规则在空 Cell 扣除前矫正
二维数据。

## 10. 束流中心标定

[`calibrate_beam_center()`](../src/sans_reduction/calibration/beam_center.py)
是独立于归约和样探距偏移量标定的高频流程。它只接收探测器数据、像素尺寸
及可选拟合初值，不接收波长、山嵛酸银晶面间距、电机位置或样探距。它也
可接收 `empty_cell_scattering`、`normalization_mode` 和
`valid_pixel_mask`；底层单扫描 API 保持不变，CLI 负责从三级 YAML
准备这些参数。

算法使用单个强衍射环：

1. 按所选模式分别归一化标定扫描和可选空 Cell，再逐像素相减；
2. 合并边界限制与 `valid_pixel_mask`，无效像素不进入后续统计；
3. 在指定或自动物理半径范围内对有效像素径向积分，寻找最显著环峰；
4. 将环分成默认 36 个方位扇区；
5. 每个扇区从局部背景上方提取一个加权环中心点；
6. 使用 `soft_l1` 稳健损失拟合物理坐标下的圆；
7. 更新中心并重新寻峰，直至中心和半径收敛；
8. 从扇区圆拟合残差计算中心统计标准误差和 RMSE。

结果模型 `BeamCenterCalibrationResult` 保存中心、强环半径、FWHM、有效
扇区覆盖率、峰信噪比和收敛状态。格式版本 2 的 YAML 报告还在
`processing` 中保存归一化比例、背景数据源及 mask 像素计数。CLI：

三级 YAML 的读取和准备由 `load_workflow_context()`、
`prepare_workflow_measurement()` 与 `resolve_measurement_geometry()` 完成；
前两个函数也由常规批量规约直接复用。束芯标定只调用前两个函数，不要求
当前位置已有束芯标定。

```powershell
sans-reduce calibrate-beam-center `
  --instrument-config config/carr-sans-30m.yaml `
  --batch-config config/batch.yaml `
  --sample-info config/sample_info_example.yaml `
  --measurement-index 0 `
  -o beam_center.yaml
```

命令完全由四个工作流选择参数定位数据。CLI 从仪器配置读取像素尺寸和
mask，从批次配置读取
`normalization_mode` 和 `subtract_empty_cell`；启用扣除时，从所选测量的
`empty_cell_scattering` 读取背景。未参与标定的直射束文件不会被读取。
YAML Writer 使用临时文件和原子替换，默认保护已有报告。输出中不包含
`detector_distance_mm` 或 `detector_distance_offset_mm`，从数据契约上避免
高频束流中心标定意外改变低频机械标定参数。

## 11. 样探距偏移标定

[`calibrate_detector_distance_offset()`](../src/sans_reduction/calibration/detector_distance.py)
是单扫描、固定束心的低频机械标定流程。底层 API 要求调用方提供当前
探测器电机位置对应的束心和波长；三级 YAML CLI 从
`Scan.motor_positions[0]` 读取电机位置，从仪器配置精确查找束心，并从
样品信息读取波长。
束心在此过程中不参与拟合，避免距离与中心参数相互补偿。不同探测器位置
可能具有不同束心，因此 API 和 CLI 都不接受多扫描输入。

对参考晶面间距 \(d\)、环级次 \(n\) 和波长 \(\lambda\)，计算：

```text
two_theta = 2 * asin(n * wavelength / (2 * d_spacing))
sample_detector_distance_mm = ring_radius_mm / tan(two_theta)
detector_distance_offset_mm
  = sample_detector_distance_mm - detector_motor_position_mm
```

当前前向探测器几何要求 `0 < two_theta < 90 degree`，不满足时立即拒绝标定。

每个输入扫描先执行与束流中心标定相同的独立归一化、可选空 Cell 扣除和
mask 过滤，再按固定束心构造物理半径图。随后对径向强度曲线去除残余慢变
背景并定位最显著峰，再用“线性背景 + Gaussian 峰”的 `soft_l1` 稳健
拟合求环半径、FWHM 和统计标准误差。此处的慢变背景拟合不能替代实验空
Cell 扣除。波长、晶面间距、像素尺寸和电机位置的系统误差不包含在当前
不确定度中。

默认参考是山嵛酸银 `d = 58.38 Å` 的一阶环。CLI：

```powershell
sans-reduce calibrate-detector-distance `
  --instrument-config config/carr-sans-30m.yaml `
  --batch-config config/batch.yaml `
  --sample-info config/sample_info_example.yaml `
  --measurement-index 0 `
  -o detector_distance.yaml
```

距离标定直接使用仪器配置中与当前头文件电机位置匹配的束芯，以及样品信息
中的波长；缺少匹配束芯时命令失败。
输出 `DetectorDistanceOffsetCalibrationResult` 报告保存数据源、固定束心、
参考参数、环拟合质量、样探距、偏移、不确定度和处理 provenance。Writer
默认保护已有文件，CLI 不直接修改所选配置；审核后将
`calibration.detector_distance_offset_mm` 显式写入实际仪器配置的
`detector.detector_distance_offset_mm`。

## 12. 测试

```powershell
python -m pytest -q
```

测试覆盖：三级配置与内嵌 mask 读取、数据模型、归一化、q-map、q 范围、径向平均、
pipeline、带背景扣除和 mask 的单环束流中心拟合、固定束心样探距偏移拟合、
YAML/HDF5 Writer、CLI 路径命名、覆盖保护和日志。

关键文件：

- `test/test_pipeline.py`：完整结果及未实现步骤保护；
- `test/test_workflow_config.py`：三级 YAML、内嵌 mask 和几何解析；
- `test/test_iq_writer.py`：三行表头、三列数据和覆盖规则；
- `test/test_snapshot_writer.py`：HDF5 结构、原文/哈希和全中间量；
- `test/test_beam_center_calibration.py`：合成环和实际 Silver 数据标定；
- `test/test_detector_distance_calibration.py`：单扫描合成环、实际 Silver 数据和偏移报告；
- `test/test_calibration_writer.py`：标定 YAML 格式和覆盖保护；
- `test/test_batch_cli.py`：批量规约、自动命名、溯源和输出保护；
- `test/test_cli.py`：束流中心、样探距和透射率诊断命令。
