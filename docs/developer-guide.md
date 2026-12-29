# carr-sans-reduction 开发者指南

本文说明当前简化规约流程的科学假设、数据契约、模块边界和双输出格式。代码、测试与文档应遵守相同契约；存在冲突时须核实科学预期。

## 1. 设计边界

主流程及可选步骤的顺序见第 4 节。样品与空 Cell 独立处理后相减，
直射束 I0 绝对标定在径向平均之前应用。

以下功能仍不参与计算：

- 暗计数扣除；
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
├── interactive.py
├── logging_config.py
├── calibration/
│   ├── beam_center.py
│   ├── detector_distance.py
│   ├── preprocessing.py
│   └── transmission.py
├── models/
│   ├── scan.py
│   ├── iq_curve.py
│   └── workflow.py
├── io/
│   ├── ascii_reader.py
│   ├── ascii_writer.py
│   ├── calibration_writer.py
│   ├── iq_writer.py
│   ├── output_naming.py
│   ├── scan_group.py
│   ├── sensitivity.py
│   ├── workflow_config_reader.py
│   ├── workflow_loader.py
│   └── snapshot_writer.py
└── reduction/
    ├── config.py
    ├── beamstop_mask.py
    ├── mask.py
    ├── normalization.py
    ├── sensitivity_correction.py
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

图形界面与 `reduce-files` 使用内存任务、显式文件选择和本次几何标定，
通过共享 `app.BatchRunner` 调用上述计算模块。`models.task` 定义任务和标定
记录，`io.task_config` 处理独立 MASK 与规约设置，`app.tasks` 处理校验、
标定绑定和冻结；`gui.task_window` 仅组织交互与后台工作线程。详见第 13 节。

兼容命令 `reduce` 仍显式接收仪器 YAML、批次 YAML 和 sample-info YAML，
三者 ID 必须为 `carr-sans-30m`。兼容诊断子命令复用同一套三级 YAML，按测量
索引读取所需扫描。工作台从旧版仪器 YAML 读取探测器参数和固定 mask，
通过独立的规约配置和测量文件恢复处理选项及测量行。跨文件的执行输入要求在预检时核对。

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

#### 分段原始扫描的合并与导出

[`preview_scan_merge`](../src/sans_reduction/app/scan_merge.py) 至少需要两个不同的文件。合并预览使用 `read_ascii_scan(strict=True)` 检查重复头字段、矩阵缺项与行宽。每段必须有两项标称电机位置、非负整数秒数和非负整数监视器计数，矩阵非空且像素计数有限、非负。可识别的样品名、波长、光阑及束挡状态按各自首个已知值核对，缺项由界面提示人工核对。扫描标题仅用于识别文件。

独立导出和规约入口共用 [`combine_scans`](../src/sans_reduction/io/scan_group.py)。矩阵形状和两项标称电机位置一致时，逐像素求和 `C[y, x] = Σᵢ Cᵢ[y, x]`，同时令 `M = Σᵢ Mᵢ`、`t = Σᵢ tᵢ`（s）。在各段独立的泊松计数假设下，合并后的像素方差估计为 `C[y, x]`。后续规约按配置对合计值归一化，monitor 共享尺度不确定度由总监视器计数计算。

[`write_merged_scan`](../src/sans_reduction/io/ascii_writer.py) 从预览的只读 `ScanSnapshot` 写出 UTF-8 文本。表头使用最晚已知的北京时间 `date` 和 `time`（均缺失时省略）、共有且键值一致的普通参数、标称 `motor positions`、合计 `count time` 与 `monitor counts`。分隔线后按原行列顺序写逗号分隔的计数。扫描路径、哈希和 `processing_info` 均不写入合并文件。后续规约快照按实际选入的文件记录输入。

### 3.2 `ReductionInputs`

[`ReductionInputs`](../src/sans_reduction/reduction/result.py) 明确区分科学角色：

```python
ReductionInputs(
    sample_scattering=sample_scan,
    empty_cell_scattering=None,
    blocked_beam=None,
    valid_pixel_mask=None,
    sensitivity_map=None,
)
```

`empty_cell_scattering` 就是背景，不再定义额外 background 字段。启用
`subtract_empty_cell` 时必须提供该输入；未启用时提供输入也会失败，避免
静默忽略。YAML mask 先解析为 `MaskDefinition`，再编译成
`valid_pixel_mask`；该可选二维布尔矩阵以 `True` 表示有效像素，省略时
pipeline 构造全 `True` 矩阵。`apply_sensitivity` 与 `sensitivity_map` 必须同时启用和提供，或同时关闭和省略。

### 3.3 `ReductionResult`

pipeline 返回一个不可变的 [`ReductionResult`](../src/sans_reduction/reduction/result.py)，而不是只返回 `IqCurve`。其中保存：

- 三类输入的只读 `ScanSnapshot`；
- 完整 `ReductionConfig`；
- `raw_counts` 和泊松 `raw_variance`；
- 可选的样品和空 Cell `SensitivityCorrectionResult`，保存归一化前的校正强度、独立方差和共享的 `SensitivityMap`；
- 样品及可选空 Cell 的 `NormalizationResult`；
- 必有样品及可选空 Cell `SolidAngleCorrectionResult`，包含每像素立体角、
  束轴参考立体角、无量纲相对修正因子和修正后的二维强度/方差；
- 可选样品及空 Cell `TransmissionCorrectionResult`；
- 可选 `ThicknessCorrectionResult`，厚度和输出单位均使用 mm；
- 可选 `AbsoluteCalibrationResult`，保存直射束 I0 标定后的二维数据与来源；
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
5. 样品与空 Cell 分别调用 `normalize_scan_counts()`，先做可选的探测器效率校正，再按 monitor、时间或 none 模式归一化；
6. 分别调用 `apply_solid_angle_correction()`，强制对样品和空 Cell
   应用束轴参考的相对立体角修正；
7. 启用透射率矫正时，分别调用 `apply_transmission_correction()`；
8. 启用空 Cell 扣除时，强度相减、独立像素方差相加；
9. 启用厚度归一化时，用 `sample_thickness_mm` 除强度，用其平方除方差；
10. 启用 `auto_mask_beamstop` 时，在扣除后的二维强度上自适应检测束芯暗
   连通域，并与固定 mask 和效率矩阵有效区域合并；
11. 调用 `calculate_q_map()`；
12. 使用最终 mask 调用 `resolve_q_range()` 和 `create_q_bin_edges()`；
13. 启用绝对标定时应用本测量直射束 I0 因子；
14. 使用同一最终 mask 调用 `radial_average()`，传播样品、空 Cell 的
    monitor 尺度项及可选 I0 绝对尺度项；
15. 生成一次北京时间完成时间并构建 `ReductionResult`。

### 4.1 探测器效率校正与归一化

#### 效率校正

仪器 YAML 的 `detector.sensitivity_file` 和任务设置的 `instrument.sensitivity_file` 均相对于各自的 YAML 所在目录解析。批次开关 `apply_sensitivity` 默认关闭。开启时 [`read_sensitivity_map()`](../src/sans_reduction/io/sensitivity.py) 读取无表头、空白分隔的 ASCII `.mask`。文件行列与探测器的 `[y, x]` 对应，不按束心平移、翻转或转置。矩阵形状必须为 `(height, width)`，系数必须为有限正数，唯一的排除标记为 `nan`。与固定 mask 合并后须保留有效像素。

[`C_rowcol.mask`](../config/C_rowcol.mask) 对应 `He3_1932mm_calibration.zip` 中的 `C_rowcol.csv`，为 ³He 探测器 1932 mm 水标定的无量纲行列模型乘法系数。该系数已取归一化相对效率的倒数，直接使用，不重新归一化，也不附加标定水样的径向项。128 × 128 阵列中有 15,120 个有效系数，排除零基行 0、127 及列 120–127。标定距离描述矩阵来源，规约几何仍由本次标定和扫描头确定。

先合并同一角色的兼容重复扫描。对原始像素计数 `N` 和固定乘法系数 `C`，独立泊松方差为 `N`。[`apply_sensitivity_correction()`](../src/sans_reduction/reduction/sensitivity_correction.py) 在每幅图归一化前计算

```text
I_eff = C N
V_eff = C² N
I_norm = scale I_eff
V_norm = scale² V_eff
```

校正不改变单位。未标定像素通过布尔 mask 排除，在二维中间数组中保留该步骤的输入值。样品与空 Cell 散射、空气及样品和空 Cell 直射束、直射束质心、环法标样和背景均使用同一矩阵。没有像素计数参与的 `offset + dtz` 不应用效率校正。monitor 和透射率共享尺度项随各自的已校正信号传播。行列模型没有配套的系数协方差，`Sigma I(Q)` 不含该标定的不确定度。压缩包中的 `rel_sigma_count.csv` 只适用于逐像元模型。

#### 归一化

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

`Omega` 和 `Omega_reference` 单位为 sr，二者之比无量纲，因此修正前后
强度单位保持不变。该步骤始终执行，不读取配置开关，也没有 CLI
停用入口。样品与空 Cell 使用同一几何矩阵；若两次扫描记录的探测器电机
位置不同，pipeline 拒绝逐像素扣除。输出单位依次为 `counts`、
`counts_per_hour` 或 `counts_per_million_monitor`。

这是像素中心微分面积近似，适用于当前平面探测器模型。结果表示归一到束轴
参考像素立体角的相对强度，不是每球面度强度。此步骤本身不产生绝对截面；
后续直射束标定才将输出单位设为 `1/cm`。

### 4.3 透射率矫正

[`apply_transmission_correction()`](../src/sans_reduction/reduction/transmission_correction.py)
作用于已经完成相对立体角修正的二维数据。平板样品的散射出射程比入射程长
`sec(2θ)` 倍，取入射与出射路径的平均，逐像元指数为

```text
sec(2θ) = sqrt(L² + x² + y²) / L
a(x,y)  = [1 + sec(2θ)] / 2
I_corrected = I_relative / T^{a(x,y)}
V_corrected = V_relative / T^{2a(x,y)}
```

`a` 在束轴上等于 1，在最远像元处随样探距变化：0.5 m 约 1.026、4 m 约
1.002、12 m 约 1.000。指数图由
[`calculate_exit_path_exponent_map()`](../src/sans_reduction/reduction/transmission_correction.py)
从同一平板几何生成，样品与空 Cell 共用（两者电机位置必须相同）。
`TransmissionCorrectionResult` 保存只读 `exponent_map`、轴上因子
`correction_factor = 1/T`，以及逐像元因子的
`correction_factor_min`/`correction_factor_max`。

启用 `apply_transmission` 时必须提供正且有限的 `sample_transmission` 及其
相对标准不确定度 `sample_transmission_relative_uncertainty`；同时启用
`subtract_empty_cell` 时，还必须提供 `empty_cell_transmission` 与
`empty_cell_transmission_relative_uncertainty`。样品和空 Cell 分别使用
各自的标量，矫正后才相减。

透射率不确定度是独立于其他修正的那一部分（见 4.5 的共享直射束判定），
它不进入逐像元方差，因为逐像元缩放是确定性的；该值在径向平均时作为相关
尺度项传播：无空 Cell 扣除时与样品 monitor 项按平方和合并，有空 Cell
扣除时样品和空 Cell 各占一个独立分量。

### 4.4 厚度归一化

[`apply_thickness_correction()`](../src/sans_reduction/reduction/thickness_correction.py)
在可选空 Cell 扣除之后执行。厚度使用毫米：

```text
I_per_mm = I / sample_thickness_mm
V_per_mm = V / sample_thickness_mm²
```

输出单位在输入强度单位后追加 `_per_mm`。

### 4.5 直射束 I0 绝对标定

规约选项中的 `absolute_calibration.enabled` 控制绝对标定。启用时必须同时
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

相对立体角、透射率、空 Cell 和厚度步骤完成后，应用：

```text
I0_measured = sum_ROI(C_i × N_air,i) × normalization_scale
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

关闭效率校正时取 `C_i = 1`。I0 的统计相对不确定度（`statistical_relative_uncertainty`）包括直射束 ROI
相对计数方差 `Σ(C_i² N_air,i) / [Σ(C_i N_air,i)]²`、monitor 泊松项（monitor 归一化时）及配置的衰减片透过率不确定度。
当样品与空 Cell 透射率以同一 `air_direct` 为分母时（批量 CLI 的固定做法），
直射束的计数项与 monitor 项在 `(1/T) · (1/I0)` 中相消：把 `T = (S/M_s)/(D/M_d)`
与 `I0 ∝ D/T_att` 代入后，`D` 与 `M_d` 同时从分子和分母消失。加入出射程
角度项后指数为 `a`，该相消降为一阶近似，残余因子为 `(D/M_d)^{a-1}`；
`a-1 = (sec2θ-1)/2` 在最远端 0.5 m 约 2.6%，乘以直射束约 0.9% 的相对
不确定度后残余不超过 0.03%，仍可忽略。此时只有衰减片不确定度仍然有效，
`relative_scale_uncertainty` 因此等于衰减片不确定度，
`reference_is_shared_with_transmission` 记录该判定。
`resolve_absolute_calibration()` 的 `transmission_reference_is_shared`
参数控制这一行为，默认 `False`（保守，按完整统计不确定度传播）。

`TransmissionResult.independent_relative_uncertainty()` 给出上述判定下透射率
保留的相对标准不确定度。共享直射束时，monitor 模式下取 `sqrt(V_S/S² + 1/M_s)`（符号见第 9 节），其余模式只取计数项。独立参考返回完整统计不确定度。批量 CLI 按
`absolute_calibration.enabled` 决定是否共享，并把结果写入
`ReductionConfig`。

样品厚度、像素几何与 ROI 选择的系统不确定度仍未纳入 `Sigma I(Q)`。

SRM3600 仅用于离线核查，不参与标定因子的计算或主规约流程。

### 4.6 q-map 与 q 范围

q-map 使用波长、样品到探测器距离、像素尺寸和束流中心计算每个像素的散射矢量模。像素坐标遵循 NumPy 的 `detector_data[y, x]`。

自动范围来自 mask 后有效、有限 q 值的实际覆盖；log binning 排除 `q=0`。
手动 `q_min` 或 `q_max` 必须落在 mask 后的自动覆盖范围内，不会被静默
裁剪。bin edges 可为线性或对数。

### 4.7 径向平均

当前支持有效像素 mask，但不使用加权平均。mask 只参与像素选择，不修改
任何二维强度或方差数组。每个非空 bin 保存：

- bin 内 q 的算术平均；
- bin 内最终校正强度的算术平均；
- 独立像素方差及共享尺度项得到的 `Sigma I(Q)`；
- 参与像素数。

共享尺度项按来源独立传播：`sample_scattering`、`empty_cell_scattering`
（monitor 分母）、可选 `sample_transmission`、可选 `empty_cell_transmission`，
以及绝对标定因子。每一项按"该来源的 bin 内平均信号 × 相对不确定度"计入
方差，名称与相对不确定度写在 `radial_average.scale_uncertainty_components`
中。

空 bin 从最终 `IqCurve` 删除。尚无 q-resolution 模型，因此不生成 `Sigma Q`。

### 4.8 Mask 定义

独立 MASK 读取器或兼容仪器配置读取器把排除区域解析为不可变
`MaskDefinition`；`compile_valid_pixel_mask()` 根据仪器探测器尺寸生成
`True = 有效` 的二维矩阵。当前支持包含端点的 `rectangle` 和指定宽度的
`edge`，所有启用区域取并集。解析器拒绝重复键、未知字段、重复区域名、
越界坐标、无效边缘宽度和探测器尺寸不匹配。

### 4.9 Beamstop 阴影自动 mask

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
  = configured_valid_pixel_mask AND sensitivity_valid_pixel_mask
    AND NOT beamstop_shadow_mask
```

未启用效率校正时，效率有效域视为全 `True`。各 mask 在 `ReductionResult` 和 HDF5 中分别保存。原始、归一化及扣除后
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
│   ├── sensitivity_coefficients [optional]
│   ├── sensitivity_valid_pixel_mask [optional]
│   ├── sensitivity_correction_json [optional]
│   ├── sensitivity_corrected_intensity [optional]
│   ├── sensitivity_corrected_variance [optional]
│   ├── empty_cell_sensitivity_corrected_* [optional]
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
计算状态，但相应 `provided` 属性为 false。兼容批量 CLI 在 `groups` 下归档
五类测量文件以及仪器、批次、样品信息三份 YAML。文件提供的效率矩阵在启用时归档到 `inputs/source_documents/groups/sensitivity/0000`，写入前核验原始字节 SHA-256。启用绝对标定后，I0 ROI
与因子记录在中间结果中；内嵌 mask 的解析结果不含独立 `version` 字段。

## 7. CLI 输出规则

```powershell
sans-reduce reduce `
  --instrument-config config/carr-sans-30m.yaml `
  --batch-config config/batch.yaml `
  --sample-info config/my_measurements.yaml `
  --output-dir output
```

样品信息模板中的 `example_*.txt` 是占位路径，使用前须替换为实际扫描。
诊断子命令也接收相同三份 YAML，并使用 `--measurement-index` 选择测量。
无参数且标准输入为交互终端时，CLI 进入操作菜单；冻结的 Windows 发行版
以 `.exe` 所在目录解析菜单输入的相对路径，带参数调用仍使用原有解析规则。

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

## 8. 参考信号扩展点

当前主规约仅支持空 Cell 数值扣除；束挡阴影只生成 mask，不是背景信号。
[`reference_subtraction.py`](../src/sans_reduction/reduction/reference_subtraction.py)
提供已归一化校准图像的空 Cell 扣除，主 pipeline 则在立体角和可选透射率
校正后扣除，两者输入阶段不同，不可直接互换。

`blocked_beam` 目前只是预留输入和快照字段，传入扫描或启用对应开关会失败。
以后若实现独立背景扣除，需明确其归一化、几何和方差传播顺序，并同步更新
结果契约、HDF5 格式及测试。

## 9. 透射率计算

[`calculate_transmission()`](../src/sans_reduction/calibration/transmission.py)
接收移开 beamstop 后的直射束 `Scan` 和样品或空 Cell 透射束 `Scan`。
它不接收背景扫描，也不进行暗计数、空 Cell、挡束或局部环带背景扣除。

计算顺序：

1. 校验两幅有限、非负二维计数矩阵的形状一致；
2. 启用效率校正时，分别对两幅图计算 `C N` 和 `C² N`，将矩阵有效域与固定 mask 取交集。使用归一化前的空气直射束强度识别 ROI；
3. 将无效像素替换为有效像素中位数，只在 ROI 检测工作图中使用；
4. 使用 `3×3` 中值滤波抑制孤立热像素，再做轻微高斯平滑；
5. 取平滑图有效像素中位数为分割基线、`99.9` 百分位为稳健峰值，在两者之间按 `threshold_ratio` 计算阈值；
6. 对阈值 mask 做方形核闭运算和孔洞填充；
7. 只保留包含平滑图最大值的八连通区域，并按显式配置选择是否膨胀；
8. 对直射束和透射束应用完全相同的 ROI；
9. 分别按 monitor、time 或 none 模式归一化，ROI 形状与归一化尺度无关；
10. 在 ROI 内分别积分原始计数、未经滤波的归一化强度与独立方差，取两幅图的归一化强度积分之比；
11. 传播探测器泊松方差及 monitor 分母的泊松尺度误差。

monitor 模式的等价标量公式为：

```text
T = (S / M_s) / (D / M_d)
```

其中 `S` 和 `D` 分别表示透射束与空气直射束在同一 ROI 内的 `Σ(C_i N_i)`，对应独立方差 `V_S` 和 `V_D` 为各自的 `Σ(C_i² N_i)`。原始计数积分始终记录 `ΣN_i`。独立泊松假设给出

```text
(sigma_T / T)^2 = V_S/S² + V_D/D² + 1/M_s + 1/M_d
```

`TransmissionResult` 保存只读二维 `roi_mask`、阈值参数、原始/归一化
积分、透射率和统计标准不确定度。透射率计算不生成或保存束流中心。
YAML 格式
`carr-sans-transmission-calculation` 还保存完整 ROI 像素坐标、分割
基线、稳健峰值及形态学参数。`calculate-transmission` 命令通过三级 YAML
选择数据；`sample` 目标读取 `air_direct` 和
`sample_direct`，`empty-cell` 目标读取 `air_direct` 和
`empty_cell_direct`；归一化、ROI 参数和内嵌 mask 分别来自批次与仪器
配置。生成报告不会自动改写配置。批量规约启用 `apply_transmission` 后会
对同一测量自动执行这两种计算，并按第 4.3 节的规则在空 Cell 扣除前矫正
二维数据。

## 10. 束流中心标定

[`calibrate_beam_center()`](../src/sans_reduction/calibration/beam_center.py)
是独立于规约和样探距偏移量标定的流程。它只接收探测器数据、像素尺寸
及可选拟合初值，不接收波长、山嵛酸银晶面间距、电机位置或样探距。它也
可接收 `empty_cell_scattering`、`normalization_mode`、`sensitivity_map` 和
`valid_pixel_mask`，CLI 负责从三级 YAML
准备这些参数。

算法使用单个强衍射环：

1. 对标定扫描和可选空 Cell 分别执行可选的效率校正及所选归一化，再逐像素相减；
2. 合并边界限制与 `valid_pixel_mask`，无效像素不进入后续统计；
3. 在指定或自动物理半径范围内对有效像素径向积分，寻找最显著环峰；
4. 将环分成默认 36 个方位扇区；
5. 每个扇区从局部背景上方提取一个加权环中心点；
6. 使用 `soft_l1` 稳健损失拟合物理坐标下的圆；
7. 更新中心并重新寻峰，直至中心和半径收敛；
8. 从扇区圆拟合残差计算中心统计标准误差和 RMSE。

结果模型 `BeamCenterCalibrationResult` 保存中心、强环半径、FWHM、有效
扇区覆盖率、峰信噪比和收敛状态。YAML 报告还在
`processing` 中保存归一化比例、背景数据源及 mask 像素计数。

三级 YAML 的读取和准备由 `load_workflow_context()`、
`prepare_workflow_measurement()` 与 `resolve_measurement_geometry()` 完成；
前两个函数也由常规批量规约直接复用。束芯标定只调用前两个函数，不要求
当前位置已有束芯标定。

`calibrate-beam-center` 命令从仪器配置读取像素尺寸和
mask，从批次配置读取
`normalization_mode` 和 `subtract_empty_cell`；启用扣除时，从所选测量的
`empty_cell_scattering` 读取背景。未参与标定的直射束文件不会被读取。
YAML Writer 使用临时文件和原子替换，默认保护已有报告。输出中不包含
`detector_distance_mm` 或 `detector_distance_offset_mm`，从数据契约上避免
束流中心标定意外改变机械标定参数。工作台还支持独立的直射束质心方法，见第 13 节。

## 11. 样探距偏移标定

[`calibrate_detector_distance_offset()`](../src/sans_reduction/calibration/detector_distance.py)
是单扫描、固定束心的标定流程。底层 API 要求调用方提供当前
探测器电机位置对应的束心和波长；三级 YAML CLI 从
`Scan.motor_positions[0]` 读取电机位置，从仪器配置精确查找束心，并从
样品信息读取波长。
束心在此过程中不参与拟合，避免距离与中心参数相互补偿。不同探测器位置
可能具有不同束心，因此底层 API 不混合不同位置的扫描。新任务允许将形状和
完整电机位置一致的重复扫描先按原始计数合并，再调用该 API。

对参考晶面间距 \(d\)、环级次 \(n\) 和波长 \(\lambda\)，计算：

```text
two_theta = 2 * asin(n * wavelength / (2 * d_spacing))
sample_detector_distance_mm = ring_radius_mm / tan(two_theta)
detector_distance_offset_mm
  = sample_detector_distance_mm - detector_motor_position_mm
```

当前前向探测器几何要求 `0 < two_theta < 90 degree`，不满足时立即拒绝标定。

每个输入扫描先执行与束流中心标定相同的可选效率校正、独立归一化、可选空 Cell 扣除和
mask 过滤，再按固定束心构造物理半径图。随后对径向强度曲线去除残余慢变
背景并定位最显著峰，再用“线性背景 + Gaussian 峰”的 `soft_l1` 稳健
拟合求环半径、FWHM 和统计标准误差。此处的慢变背景拟合不能替代实验空
Cell 扣除。波长、晶面间距、像素尺寸和电机位置的系统误差不包含在当前
不确定度中。

默认参考是山嵛酸银 `d = 58.38 Å` 的一阶环。`calibrate-detector-distance`
命令直接使用仪器配置中与当前头文件电机位置匹配的束芯，以及样品信息
中的波长；缺少匹配束芯时命令失败。
输出 `DetectorDistanceOffsetCalibrationResult` 报告保存数据源、固定束心、
参考参数、环拟合质量、样探距、偏移、不确定度和处理 provenance。Writer
默认保护已有文件，兼容 CLI 不直接修改所选配置；该入口审核后可将
`calibration.detector_distance_offset_mm` 显式写入实际仪器配置的
`detector.detector_distance_offset_mm`。

工作台的距离环法使用输入框中的晶面间距，报告记录实际输入值。输入值可手填，
也可选择层状粉末的 `d₀₀₁` 预设：山嵛酸银（AgBh）58.38 Å 或硬脂酸银（AgSt）
48.68 Å。对高阶环，仍使用该层间距并单独填写环级次。固定波长、环半径及环级次时，
较大的参考间距对应较大的样探距。[Huang 等的 AgBh 粉末衍射测量](https://doi.org/10.1107/S0021889892009762)、
[Nyam-Osor 等的 AgSt 小角散射标定研究](https://doi.org/10.1088/1742-6596/351/1/012024)。

本次任务应用标定记录即可执行，不要求写回仪器配置。工作台的两种环法默认向
`run_calibration()` 传入 `monitor` 归一化方式。offset + dtz 方法使用本次任务
输入的已核准 offset，并与独立完成的束心标定配合使用。工作台将报告中的
`offset_source` 记为“手动输入”。`reduce-files` 通过 `--offset-source` 提供来源。

## 12. 测试

```powershell
python -m pytest -q
```

测试覆盖配置解析、各数值步骤、合成衍射环标定、Writer 和 CLI。
数值测试自行生成扫描，不依赖仓库外的具体实验数据文件；
`test/test_workflow_config.py` 另校验仓库跟踪的三份配置模板。

## 13. 文件选择任务与持久化契约

`InstrumentProfile` 保存固定探测器参数、可选效率矩阵路径、来源和仪器标识，不含历史束心、
样探距或 mask。CARR 的 `dtz_index` 必须为整数 `0`，即头信息第一项，单位 mm。
工作台启动和新建任务时通过 `import_legacy_instrument()` 加载应用目录下的
`config/carr-sans-30m.yaml`。仪器 YAML 导入时以文件绝对路径记录 `source`，
读取规约配置时沿用其中的来源。手动应用不同的参数时记录“手动输入”，
重复应用相同数值时保留原来源和任务修订号。
`MeasurementDraft` 保存稳定 ID、样品属性、实验条件、显式文件路径和可选标定
记录；不完整草稿允许编辑，但不能冻结执行。路径在进入任务时解析为绝对路径。

`CalibrationRecord` 绑定方法、数值、探测器参数、适用 dtz、MASK 定义摘要、
标定文件原始字节 SHA-256 和报告。依赖计数的标定还绑定效率校正开关，启用时核对矩阵路径和文件哈希。距离环法额外绑定波长与具体束心记录 ID；
offset 方法独立于 MASK、波长和束心。标定应用范围由用户选择，逐行检查探测器
和 dtz，禁止最近位置匹配。新建和导入的测量行均需应用本次标定。

`freeze_task()` 校验所选测量并生成不可变 `TaskSnapshot`。可选参考角色仅在相应
校正开启时要求存在。`BatchRunner.preflight()` 复用公共读取、归一化参考准备及
输出检查，不写结果；`run()` 使用同一准备流程和 `reduce_scan()`。界面、菜单和
CLI 不维护独立公式。线程接收冻结任务，执行前及写出前检查来源哈希；归档时还
检查实际读到的原始字节。任务修改不会改变已产生的 `ReductionResult`。

新任务快照在既有 metadata JSON 中保存完整内存选项、测量属性、标定及来源
摘要；`source_documents/groups` 保存实际参与计算的扫描、几何标定扫描和独立
MASK 文件。透射率报告保存在 `transmission_measurements`，完整 mask 定义与
最终布尔数组仍按原契约归档。未保存的界面参数与已保存参数同样可追溯。

### 13.1 直射束 ROI 质心

工作台将留空的直射束 ROI 按当前探测器形状 `(height, width)` 展开为
`(0, width - 1, 0, height - 1)`。标定报告记录实际使用的闭区间边界。
对 ROI 与有效像素 mask 的交集，令原始计数为 `N_i`，效率乘法系数为 `C_i`（关闭时取 1）。质心与统计误差为

```text
S = sum(C_i * N_i)
cx = sum(C_i * N_i * x_i) / S
cy = sum(C_i * N_i * y_i) / S
Var(cx) ≈ sum(C_i² * N_i * (x_i - cx)^2) / S^2
Var(cy) ≈ sum(C_i² * N_i * (y_i - cy)^2) / S^2
```

最后两式由独立泊松计数和一阶误差传播得到，报告为像素单位的标准误差。
均匀归一化因子在质心比值中抵消。此方法不执行额外归一化或背景扣除。`total_counts` 保留原始计数和，启用效率校正时 `corrected_total_counts` 保存 `S`。ROI 必须位于探测器内，包含可定位的束斑且总计数为正。
方法适用于完整、未饱和、背景可忽略的直射束；上述统计误差不描述背景、遮挡或
截断造成的系统偏差，也不传播为规约 `Sigma I(Q)` 或虚构的 `Sigma Q`。

### 13.2 独立文件和版本

| 契约 | 当前版本及范围 |
| --- | --- |
| 规约设置 | `format: carr-sans-reduction-settings`，`schema_version: 1`；`instrument` 为基础参数，`options` 为 `BatchConfig` 字段及嵌套绝对标定选项 |
| 独立 MASK | `format: carr-sans-mask`，`version: 1`；`detector_shape` 与 `regions`，使用已有 MaskDefinition 语义 |
| 内存任务快照来源 | `task_format_version: 1`，保存在结果 metadata 中 |
| 直射束质心报告 | `format: carr-sans-direct-center`，关闭效率校正时为 1，启用时为 2 |
| 透射率报告 | 关闭效率校正时为 1，启用时为 2 |
| 衍射环束心和距离报告 | 关闭效率校正时为 2，启用时为 3 |
| offset 距离报告 | `format: carr-sans-distance-from-offset`，`format_version: 1` |

设置读取拒绝未知键、重复键、无效版本、类型、范围和开关依赖。MASK 独立于
规约设置；设置不保存测量列表、MASK 路径、束心或距离结果。文件写入采用同目录
临时文件和原子替换，默认不覆盖。

规约算法和 HDF5 快照格式各为 13。效率校正中间数据集为可选项，曲线读取器仍可读取格式 12 的结果组。仪器和规约设置 YAML 均为版本 1，允许省略 `sensitivity_file`。批次 YAML 版本 2 使用 `apply_sensitivity` 开关，启用后执行预检要求提供矩阵。启用效率校正的标定报告在 `processing.sensitivity_correction` 中保存运算、有效域统计及矩阵来源。
