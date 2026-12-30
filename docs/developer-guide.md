# CARR SANS 开发者指南

本指南描述 0.4.0 的实现边界、科学模型和持久化契约。安装及操作入口见 [README](../README.md)，逐页操作和实验检查见[工作台使用说明](task-workflow.md)。

## 1. 从入口追踪一次规约

源码根目录为 `src/sans_reduction/`。两条规约路径都提交 `BatchRequest`，由 `BatchRunner` 解析为 `WorkflowContext` 并调用同一个规约入口。

```text
gui.task_window / app.file_command → freeze_task → BatchRequest(snapshot=...)
cli.reduce_command → BatchRequest(instrument_config=..., batch_config=..., sample_info=...)

BatchRunner.run()
  1. workflow_contexts() 或 load_workflow_context()
  2. prepare_workflow_measurement() → 解析几何、透射率和 I0 → 输出预检
  3. reduce_scan() → ReductionResult → write_reduction_snapshot() → write_iq_curve()
```

| 层 | 负责的状态与接口 | 修改时的边界 |
| --- | --- | --- |
| `models` | `Scan`、`IqCurve`、`workflow` 配置模型、`task` 草稿及标定记录 | 校验类型、形状、范围和开关依赖，保持与 Qt 无关 |
| `io` | ASCII、YAML、效率矩阵、扫描组、曲线、报告和 HDF5 | 解析文件、解析相对路径、序列化和原子写入 |
| `calibration` | 直射束质心、衍射环拟合、透射率和 ROI | 返回带诊断信息的结果，标定函数不改写配置 |
| `reduction` | `ReductionConfig`、各数值步骤、`pipeline.reduce_scan` | 只接收解析后的值和矩阵，返回完整结果 |
| `app` | 任务冻结、依赖核验、扫描合并预览、批次调度、目标检查、进度和来源 | 统一执行策略，向调用方报告已完成项和错误 |
| `cli`、`interactive`、`gui` | 参数、交互、显示及事件转换 | 复用应用层。Qt 依赖和控件状态留在 GUI 内 |

`gui.task_window.MainWindow` 用 `TaskStore` 管理草稿与修订号。耗时读取、标定和规约交给后台 `Job`，通过信号返回进度及结果。效率矩阵预览使用线程池，并检查请求身份，防止过期结果覆盖新选择。卡片、标题、页边距和控件样式集中在 `gui/widgets/panels.py`。二维显示由 `DetectorView` 和 `DetectorSplitter` 处理，色标切换只影响显示。

### 任务与三份 YAML 的差别

- **文件选择任务**　`TaskDraft` 保存一个 `InstrumentProfile`、一套 `BatchConfig`、测量行和可选的独立 MASK。`MeasurementDraft` 有稳定 ID，每行独立保存实验条件、扫描引用及束心和距离记录。草稿允许缺项，执行时只冻结指定 ID 对应的行。
- **配置批次**　`load_workflow_context()` 读取仪器、批次、样品信息。各测量共享样品信息中的实验条件。按样品扫描的电机位置精确查找 `position_calibrations`，以仪器偏移量确定距离。找不到位置时不得套用最近的标定。
- **适配**　`app.tasks.workflow_contexts()` 为冻结任务的每行构造独立上下文，用已应用的束心和 `L − dtz` 恢复该行几何。导入仪器文件的 `import_legacy_instrument()` 只把固定参数、效率矩阵路径和固定 MASK 带入任务。历史位置标定不会自动变成任务记录。
- **预检**　`BatchRunner.preflight()` 读取和校验输入，准备几何、透射率、绝对标定及输出路径，不写结果。正式运行重新准备。三份 YAML 批量入口检查全部已声明的扫描路径，任务入口按启用的科学角色选择参考文件。束挡识别和 q 覆盖等依赖处理后图像的检查仍在 `reduce_scan()` 内执行。

## 2. 输入、单位和可追溯性

### 2.1 坐标系与扫描

`detector_data[y, x]` 的形状为 `(height, width)`，束心为 `(cx, cy)`，像素尺寸依次为 X、Y。像素索引从零开始，矩形和质心 ROI 均含两端。长度、厚度和电机位置用 mm，计数时间用 s，波长及晶面间距用 Å，q 用 Å⁻¹。扫描头的第一项电机位置是 `dtz`，CARR 任务的 `dtz_index` 固定为 0。

`io.ascii_reader.read_ascii_scan()` 按 UTF-8 读取 `key=value` 头、全 `#` 分隔行及逗号分隔矩阵。日期与时间按北京时间解释。两项电机读数和计数时间分别按 0.01 mm、10⁻⁶ s 的近整数容差校验，monitor 读作整数。用于计数统计的矩阵必须非空、二维、有限且非负。

`io.scan_group.combine_scans()` 先校验组内各段形状与完整电机位置一致，再按角色合并。独立扫描的原始像素计数、monitor 和计数时间分别求和。某段缺少可选计数时间或 monitor 时，对应合计为缺失，由归一化模式决定是否拒绝。合并保留最晚的已知结束时间和各段一致的普通头字段。禁止先归一化再平均。

独立合并入口 `app.scan_merge.preview_scan_merge()` 还要求至少两个不同的文件，以严格模式检查重复头字段、缺项和行宽，要求完整的电机位置、计数时间及 monitor。已知的样品名、波长、光阑和束挡状态要一致，缺失条件列入预览提示。`io.ascii_writer.write_merged_scan()` 从预览的只读 `ScanSnapshot` 写出合计值。导出的 ASCII 不嵌入原始路径、哈希或内部处理记录。后续若只读取合并文件，快照追溯到这份文件。

### 2.2 配置序列化

| 文档 | 版本字段 | 载荷与解析器 |
| --- | --- | --- |
| 仪器 YAML | `schema_version: 1` | `detector`、内嵌 MASK、可选 `sensitivity_file` 和位置标定。由 `io.workflow_config_reader` 读取 |
| 批次 YAML | `schema_version: 2` | 归一化、q、开关、`transmission` 和 `absolute_calibration`。自动 q 边界写作 `auto` |
| 样品信息 YAML | `schema_version: 1` | `experimental_conditions` 与非空 `measurements`，由 `io.workflow_config_reader` 读取 |
| `carr-sans-reduction-settings` | `schema_version: 1` | `instrument` 为基础参数及来源，`options` 按 `BatchConfig` 字段保存。无测量列表、MASK 或几何记录 |
| `carr-sans-measurements` | `schema_version: 1` | 每行保存样品属性、实验条件、衰减片信息和五类引用。读取时创建新 ID，不恢复标定 |
| `carr-sans-mask` | `version: 1` | `detector_shape` 和 `regions`，区别于仪器文件中内嵌的区域列表 |

后三种文档由 `io.task_config` 读写。解析时拒绝重复键、未知字段、无效版本、类型和范围。仪器标识为 `carr-sans-30m`，跨配置必须一致。扫描的相对路径以声明它的样品信息或测量 YAML 所在目录为基准，整数引用映射到 `<编号>.txt`。效率矩阵相对声明它的仪器或规约配置 YAML 解析。任务内部文件引用为绝对路径。

`app.batch._required_roles()` 总是选取 `sample_scattering`。空 Cell 扣除加入 `empty_cell_scattering`。透射率校正加入 `air_direct` 和 `sample_direct`，同时扣空 Cell 时再加入 `empty_cell_direct`。I0 绝对标定要求透射率校正、厚度归一化和显式的空气直射束衰减片透过率。暗计数和独立 blocked-beam 数值扣除未实现，必须拒绝启用。

### 2.3 标定记录与冻结

`run_calibration()` 返回候选 `CalibrationRecord`。`apply_calibration()` 检查选中的行并返回更新后的任务。计算完成、导出报告和应用记录是三个独立动作。`check_record()` 按方法核验依赖。

所有方法均核对探测器参数和 dtz。下表列出各方法的额外依赖。

| 方法 | 额外依赖与来源 |
| --- | --- |
| `direct_center`、`ring_center` | MASK 定义摘要、标定输入哈希、效率开关，启用时核对矩阵路径和哈希 |
| `ring_distance` | 上述依赖、样品波长、已应用的束心记录 ID |
| `offset_plus_dtz` | 记录核准的 offset 和来源。距离记录独立于 MASK、波长、束心和效率开关 |

`freeze_task()` 对所选行校验测量、实验条件、标定及探测器，汇集参与计算的扫描、标定来源、独立 MASK 和启用的效率矩阵的原始字节 SHA-256，形成 `TaskSnapshot`。执行时 `verify_sources()` 复查文件，快照写入器还对实际读取的字节核验预期摘要。任务元数据使用 `task_format_version: 1`，记录运行时参数，即使设置未保存也可复核。

## 3. 数值处理与误差传播

`reduce_scan(inputs, config, *, metadata=..., absolute_calibration=...)` 消费 `ReductionInputs`、解析后的 `ReductionConfig` 和可选的 `ResolvedAbsoluteCalibration`。空 Cell 扫描与扣除开关必须匹配，`sensitivity_map` 与效率开关必须匹配。传入 `blocked_beam` 会失败。直射束参考已在应用层解析为校正参数。

```text
样品散射和空 Cell 散射各自处理
  原始计数 → 效率校正 → 归一化 → 相对立体角修正 → 透射率校正
两路信号合并
  样品减空 Cell → 厚度归一化 → 束挡检测与有效域合并
  → q 图、范围与边界 → I0 绝对标定 → 径向平均
```

相对立体角修正必做。未启用的可选步骤跳过。下文中 `I` 表示当前阶段强度，`V` 只含独立像素方差，`u` 表示共享的相对标准不确定度。确定性乘因子 `f` 使强度乘 `f`、方差乘 `f²`。共享尺度项留到分箱后合成。

### 3.1 计数、效率与归一化

原始计数 `N` 复制为 `float64`。采用独立泊松近似，`V_raw = N`。效率文件是无表头、空白分隔的二维 ASCII 矩阵。有限正数为乘法系数 `C`，`nan` 表示无标定像素。文件按原行列对齐，无翻转、转置、平移或再次归一化。关闭时取 `C = 1`。

```text
I_eff = C N                  V_eff = C² N
I_norm = s I_eff             V_norm = s² V_eff
```

| 模式 | s | 输出单位 | 共享尺度项 |
| --- | --- | --- | --- |
| `monitor` | 10⁶ / M，M 为正的 monitor 计数 | `counts_per_million_monitor` | 1 / √M |
| `time` | 3600 / t，t 为正的计数秒数 | `counts_per_hour` | 0 |
| `none` | 1 | `counts` | 0 |

散射、透射束、空气直射束、环法标样和背景、直射束质心共用同一效率定义。未标定像素在效率步骤保留输入数值，由有效域排除。随附 [C_rowcol.mask](../config/C_rowcol.mask) 为 ³He 探测器在 1932 mm 水标定得到的行列模型乘法系数。128 × 128 中有 15,120 个有效系数，排除第 0、127 行和第 120 至 127 列。该距离仅标识矩阵来源。行列模型的系数协方差未包含在曲线误差中。

### 3.2 平面几何与相对立体角

以像素中心近似垂直入射束的平面探测器。设像素尺寸为 `px, py`、样探距为 `L > 0`、波长为 `λ`。几何和 q 映射共用同一束心。

```text
X = (x − cx) px                 Y = (y − cy) py
r = √(X² + Y²)                  2θ = atan2(r, L)
q = (4π / λ) sin(θ)
Ω = px py L / (L² + r²)^(3/2)  Ω₀ = px py / L²
F = Ω₀ / Ω                     I_rel = F I_norm       V_rel = F² V_norm
```

`Ω` 与 `Ω₀` 单位为 sr，比值无量纲。相对修正保留归一化单位。样品与空 Cell 必须满足逐像素相减的几何兼容性。

### 3.3 直射束积分与透射率

`calibration.transmission.calculate_transmission()` 在效率处理后、归一化前的空气直射束上分割束斑。检测工作图用有效像素中位数填补无效位置，再做 3 × 3 中值滤波和高斯平滑。阈值为有效区域中位数与 99.9 百分位之间按 `threshold_ratio` 插值得到的值。闭运算、填孔后取包含平滑峰值的八连通域，按配置膨胀并限制到有效像素。积分使用未经滤波的数据。

透射束和空气直射束共用同一 ROI。以 `S, D` 表示两者各自的 `Σ(Cᵢ Nᵢ)`，`V_S, V_D` 是相应的 `Σ(Cᵢ² Nᵢ)`。原始计数积分仍为 `ΣNᵢ`。各扫描独立归一化，尺度因子为 `s_S, s_D`。

```text
T = (s_S S) / (s_D D)
u_T² = V_S/S² + V_D/D² + u_monitor,S² + u_monitor,D²
```

此处给出单次比值的完整统计误差。样品和空 Cell 分别解析正的透射率。平板出射程模型在每个像素应用指数 `a`。

```text
a = (1 + √(L² + r²) / L) / 2
I_T = I_rel / T^a             V_T = V_rel / T^(2a)
```

`TransmissionCorrectionResult.correction_factor` 为轴上的 `1/T`，实际空间变化由 `exponent_map` 及因子最小、最大值描述。透射率的共享不确定度单独传递。透射率计算不扣除局部背景，也不求束心。

### 3.4 空 Cell、厚度和有效像素

样品与空 Cell 分别完成上述步骤。若两者统计独立，扣除和厚度处理满足

```text
I_sub = I_sample − I_empty    V_sub = V_sample + V_empty
I_mm  = I_sub / h             V_mm  = V_sub / h²
```

禁用扣除时保留样品信号和方差。有限负强度是有效结果。厚度 `h` 为正，单位 mm，输出单位追加 `_per_mm`。`reference_subtraction.py` 处理归一化参考信号，其输入阶段与主流程的扣除位置不同。

`compile_valid_pixel_mask()` 将启用的 `rectangle` 和 `edge` 排除区取并集，生成 `True = 有效` 的布尔矩阵。拒绝重复区域名、越界、无效宽度、形状不符或全排除。效率校正开启时再与矩阵有效域相交。

`detect_beamstop_mask()` 在上述有效域内使用扣除和厚度步骤之后、绝对标定之前的图像。检测副本经 3 × 3 中值滤波，从束心附近的种子向外扩展圆窗，在有效像素上按 Otsu 阈值分割暗区。开闭运算、填孔后提取与种子相交的八连通分量。候选需脱离窗口边界，外环高强度比例至少 75%，对比度至少 5σ，连续两次扩窗通过面积稳定性检查。搜索半径上限为束心到探测器边界内接半径的一半。结果向外膨胀一像素，无法可靠识别时抛出 `BeamstopDetectionError`。

```text
valid_pixel_mask = configured_valid_pixel_mask
                 AND sensitivity_valid_pixel_mask
                 AND NOT beamstop_shadow_mask
```

效率关闭时相应有效域等价于全真，束挡检测关闭时阴影等价于全假。最终掩膜同时用于 q 覆盖和径向平均。不得通过清零或写入 NaN 改变二维数据。

### 3.5 直射束 I0 绝对标定

`resolve_absolute_calibration()` 以该测量的空气直射束和相同效率矩阵为输入。I0 与透射率复用束斑识别算法，分别配置 ROI。默认膨胀次数为 I0 两次、透射率零次。设 I0 区域内的效率校正计数和为 `D₀`，对应独立方差和为 `V₀`，衰减片透过率为 `0 < T_att ≤ 1`。

```text
I0_measured = s_D D₀
I0 = I0_measured / T_att
K = 10 / (I0 Ω₀)
I_abs = K I_mm                V_abs = K² V_mm
u_I0² = V₀/D₀² + u_monitor,D² + u_att²
```

因子 10 把按 mm 归一化的强度换算为 `1/cm`。每个探测器位置按本行的实际距离计算 `Ω₀`，无需再次除以样品透射率。缺失衰减片透过率必须报错。可选的衰减片相对标准不确定度默认 0。

**共享参考的近似范围。** `statistical_relative_uncertainty` 保存完整的 I0 统计相对不确定度，`relative_scale_uncertainty` 保存传播到曲线的有效分量。批次开启绝对标定时，同一 `air_direct` 同时出现在 T 分母和 I0 中。`BatchRunner` 将参考标为共享，`TransmissionResult.independent_relative_uncertainty()` 只保留透射束自身的计数和 monitor 项，绝对尺度仅保留 `u_att`。独立参考按各自的完整统计项传播。

当两个积分区域相同且 `a = 1` 时，空气直射束项可精确抵消。离轴时存在 `(s_D D)^(a−1)` 残余，ROI 不同时还涉及重叠像素的协方差。当前共享处理是近似，未逐像素计算这些残余及完整协方差。不得把近似写成对任意几何和 ROI 的精确抵消。

### 3.6 分箱和曲线标准不确定度

`resolve_q_range()` 以最终有效域内有限 q 的覆盖范围确定自动边界。对数分箱先排除 `q = 0`。手动边界必须在覆盖范围内且上限大于下限。`create_q_bin_edges()` 生成线性或对数边界。分箱左闭右开，最后一个包含最右边界。

`radial_average()` 对每个非空 bin 的 n 个有效像素作算术平均。令 `A_k` 为共同受尺度 k 影响的二维信号，`u_k` 为该尺度的相对标准不确定度。

```text
q_bin = Σ qᵢ / n              I_bin = Σ Iᵢ / n
V_independent = Σ Vᵢ / n²
V_scale = (I_bin u_global)² + Σₖ (mean_bin(A_k) u_k)²
Sigma I(Q) = √(V_independent + V_scale)
```

- 无空 Cell 时，样品 monitor 和可选透射率项按平方和并入全局相对尺度。
- 有空 Cell 时，样品、负的空 Cell 信号分别承担自身 monitor 和透射率项。各分量随厚度和绝对因子同步缩放，不能用扣除后的净信号替代各自的信号。
- 绝对标定的有效尺度并入全局项。当前透射率误差使用分组标量近似，未按像素指数对 T 求导。曲线不保存跨 bin 协方差矩阵。

空 bin 被移除，`n_pixels` 保存各输出点的有效像素数。厚度、像素几何、束心、ROI 选择及效率系数的系统误差未计入 `Sigma I(Q)`。没有 q 分辨率模型，不生成 `Sigma Q`。

## 4. 几何标定与报告

### 4.1 直射束质心

`calibration.direct_center.calibrate_direct_center()` 要求显式闭区间 `(x_min, x_max, y_min, y_max)`。GUI 适配器将空 ROI 展开为 `(0, width−1, 0, height−1)`。算法在 ROI 与有效域的交集上计算，要求总权重为正。对任一坐标 `z ∈ {x, y}` 有

```text
W = Σ Cᵢ Nᵢ
c_z = Σ Cᵢ Nᵢ zᵢ / W
Var(c_z) ≈ Σ Cᵢ² Nᵢ (zᵢ − c_z)² / W²
```

误差由独立泊松计数作一阶传播，报告标准误差的单位为像素。统一归一化因子在比值中抵消。该方法要求束斑完整、未饱和、背景可忽略，不拟合或扣除背景。遮挡、截断与背景偏差不在统计误差内。`total_counts` 保留原始计数和，启用效率时 `corrected_total_counts` 保存 W。

### 4.2 衍射环束心

两种环法共用 `calibration.preprocessing`。标样与可选背景分别进行效率校正和归一化，再相减并限制到有效域。工作台的环法默认值为 `monitor`，文件命令适配器默认值为 `none`，三份 YAML 诊断入口取批次选项。这些入口差异由适配层决定。

`calibrate_beam_center()` 用物理半径提取单个强环，默认划分 36 个方位扇区。各扇区在局部背景上方提取加权中心点，使用 `soft_l1` 拟合平面圆，更新圆心并重新寻峰。中心统计误差来自扇区拟合残差。半径、FWHM、有效扇区覆盖、峰信噪比、RMSE 和收敛标志用于审核。未收敛的结果不能绑定到任务。此拟合无需预先给出距离、波长或参考 d 值。

### 4.3 固定束心测距与已知偏移

`calibrate_detector_distance_offset()` 固定已知束心，在物理半径方向定位峰，以高斯峰加线性背景做稳健拟合。设参考层间距为 d，环级次为 m，拟合半径为 R。

```text
2θ = 2 asin(m λ / (2d))       0 < 2θ < π/2
L = R / tan(2θ)               offset = L − dtz
σ_L = σ_R / tan(2θ)
```

参考常量为[山嵛酸银 AgBh](https://doi.org/10.1107/S0021889892009762) 58.38 Å 和[硬脂酸银 AgSt](https://doi.org/10.1088/1742-6596/351/1/012024) 48.68 Å。高阶环使用相同的层间距，另传环级次。距离误差只传播半径拟合的统计项。局部背景拟合不能取代实验空 Cell 数据。

`offset_plus_dtz` 直接从样品扫描头取位置，计算 `L = offset + dtz > 0`。记录 `offset_source`，不对探测器计数做拟合。工作台写入“手动输入”，文件命令由调用方提供来源。

### 4.4 报告版本

| format | 不使用效率矩阵时的 format_version | 启用效率校正时 |
| --- | --- | --- |
| `carr-sans-transmission-calculation` | 1 | 2 |
| `carr-sans-direct-center` | 1 | 2 |
| `carr-sans-beam-center-calibration` | 2 | 3 |
| `carr-sans-detector-distance-offset-calibration` | 2 | 3 |
| `carr-sans-distance-from-offset` | 1 | 1，不依赖计数 |

启用效率校正的计数报告在 `processing.sensitivity_correction` 中记录矩阵来源与有效域。任务几何报告另含 `dependencies`，保存所依赖的探测器参数、位置、MASK、来源摘要以及适用的波长和束心记录 ID。诊断报告不回写配置。

## 5. 结果、写入与读回

### 5.1 批次完整性

`ReductionResult` 保存只读的输入 `ScanSnapshot`、解析配置、各阶段强度与独立方差、掩膜、q 图与边界、`IqCurve`、来源、标题及带时区的完成时间。结果对象复制外部数组和可变元数据。后续修改草稿、原始对象或显示参数不得改变已生成的结果。

`io.output_naming.build_output_stem()` 从样品名、光阑直径、波长和样品散射电机位置生成 `<sample>_<aperture>mm_<wavelength>A_<dtz/1000>m`。数值用十进制定点文本并去掉无意义的尾零。`app.output_paths` 拒绝不安全文件名、目录目标和未授权覆盖。准备阶段检查重复目标，任务入口跨行检查时使用 `casefold()`。

每条测量的两个写入器消费同一 `ReductionResult`。先写 `snapshots/<stem>.h5`，再写 `<stem>.dat`。各文件分别通过同目录临时文件原子发布，两个文件之间没有跨文件事务。第二步失败时可能已有快照。仅在两份文件都写完后追加 `MeasurementOutcome` 并发出 `BatchStage.WRITE`。取消在检查点生效，调用方可通过 `BatchRunner.outcomes` 获取已完成项，不删除已写结果。

### 5.2 DAT 格式

`io.iq_writer` 按 UTF-8 写入三行普通表头和三列数据。下方的 `<TAB>` 表示一个制表符。

```text
<title>, reduction completed at <带时区的完成时间>
Q<TAB>I(Q)<TAB>Sigma I(Q)
1/angstrom<TAB><强度单位><TAB><强度单位>
<q><TAB><I><TAB><标准不确定度>
```

标题为 `<scan_id> I(Q)`，时间用 `isoformat(sep=" ", timespec="seconds")`。数值列统一为 `.10e`。表头无注释前缀。像素数、调试信息和结构化元数据留在快照内。

### 5.3 HDF5 格式

根属性 `format` 为 `carr-sans-reduction-snapshot`，`format_version` 为 13，另有 `sample_scan_id`、`title`、`reduction_completed_at`。下面列出定位一次规约所需的主要数据集。可选阶段按启用情况写出。

| 路径 | 内容 |
| --- | --- |
| `inputs/{sample_scattering,empty_cell_scattering,blocked_beam}` | 输入角色、提供状态，已提供扫描的 `scan_metadata_json` 与 `detector_data`。blocked beam 组为占位 |
| `inputs/source_documents` | 单文件来源和 `groups/<role>/<四位索引>`。源文件保存 `text`、绝对路径、字节数及 SHA-256 |
| `configuration` | `resolved_reduction_config_json`、`resolved_mask_definition_json` |
| `intermediate` | `raw_counts`、`raw_variance`、各阶段强度、方差、参数和单位。空 Cell 使用 `empty_cell_` 前缀 |
| `intermediate` 中的效率与几何 | `sensitivity_coefficients`、`sensitivity_valid_pixel_mask`、`sensitivity_correction_json`、`solid_angle_sr`、`relative_solid_angle_correction_factor` |
| `intermediate` 中的绝对标定 | `absolute_calibration_roi_mask`、`absolute_calibration_json`、`absolute_calibrated_intensity`、`absolute_calibrated_variance` |
| `intermediate` 中的最终二维量 | `reduced_intensity`、`reduced_variance`、`configured_valid_pixel_mask`、`beamstop_shadow_mask`、`valid_pixel_mask`、`q_map`、`q_bin_edges`、`resolved_q_range_json` |
| `result` | `q`、`intensity`、`uncertainty`、`n_pixels` 和 `curve_metadata_json`，组属性保存 q 和强度单位 |
| `provenance` | `reduction_provenance_json`、`software_versions_json`、`command_line_json` |

三份 YAML 模式归档仪器、批次、样品信息和声明的扫描组。任务模式归档参与执行的角色、`geometry_calibration` 标定来源及独立 MASK。若使用来自文件的效率矩阵，单独归档到 `groups/sensitivity/0000`。原始字节先计算摘要，再按 UTF-8 解码保存，保留换行。库调用未提供某项源文档时，通过 `provided` 标记缺失。

数值数组启用 gzip、shuffle 和 Fletcher32。JSON 数据集使用严格 JSON，拒绝非有限数。无标定系数的 NaN 保留在数值矩阵中。`io.snapshot_reader.read_iq_curve()` 校验格式标识并从结果组重建曲线，可读取结果组兼容的格式 12 快照。`read_measurement_summary()` 读取摘要。读取曲线不等同于恢复可编辑任务。

## 6. 开发验证与发行

### 修改范围与回归检查

软件版本从 `pyproject.toml` 的 `project.version` 发布，运行时通过安装元数据读取。`SIMPLIFIED_PIPELINE_VERSION` 和 `REDUCTION_SNAPSHOT_FORMAT_VERSION` 当前各为 13，分别标识计算语义与存储格式。变更参数含义、数值模型或字段时，独立评估算法、快照、YAML 和标定报告的兼容性。

| 变更范围 | 重点回归测试 |
| --- | --- |
| 配置、路径和任务冻结 | `test_workflow_config.py`、`test_workflow_config_writer.py`、`test_tasks.py` |
| 原始计数合并与效率校正 | `test_ascii_reader.py`、`test_scan_merge.py`、`test_sensitivity.py` |
| 拟合及参考量 | `test_beam_center_calibration.py`、`test_detector_distance_calibration.py`、`test_transmission.py`、`test_absolute_calibration.py` |
| 主链、有效域与误差 | `test_pipeline.py`、`test_beamstop_mask.py`、`test_q_range.py`、`test_radial_average.py` 和各校正单元测试 |
| 输出与调用入口 | `test_iq_writer.py`、`test_snapshot_writer.py`、`test_batch_cli.py`、`test_interactive.py`、`test_task_gui.py` |

数值测试用合成矩阵独立推导预期值。例如两个像素的原始计数为 4、9，效率系数为 2、1，单看效率步骤，强度为 8、9，方差为 16、9。把这两组值直接送入同一 bin 的平均测试，均值为 8.5，独立方差为 6.25。若再传入 10% 的全局相对不确定度，总方差为 `6.25 + 0.85²`。这个例子隔离验证乘法尺度和共享误差，不包含几何校正。

在开发环境执行完整测试。GUI 测试需要 Qt，缺少依赖时要检查跳过项。

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,gui]"
.\.venv\Scripts\python.exe -m pytest -q
```

### Windows 构建

使用已安装运行依赖、Qt、pytest、Hatchling 和 PyInstaller 的构建环境。脚本会将当前源码安装到指定解释器中，建议为发行单独准备虚拟环境。

```powershell
.\scripts\build_release.ps1 -Gui -Python .venv\Scripts\python.exe
```

`scripts/build_release.ps1` 从项目元数据读取版本，检查版本目录不存在，核对安装版本并运行完整测试，再调用 `sans-reduce-gui.spec`。GUI 构建复制包元数据、配置模板、效率矩阵、许可证和离线文档。程序以 `--selftest` 在 Qt 离屏平台构造主窗口，退出码和日志标记通过后生成 `release/<版本>/carr-sans-reduction-<版本>-windows.zip`。

省略 `-Gui` 时使用 `sans-reduce.spec` 构建控制台程序，通过 `--help` 验证启动。两种目标使用同一版本目录保护机制，已有目录时脚本拒绝写入。交付前核对压缩包内容、安装版本和解压后程序的启动日志。离屏启动检查不覆盖真实仪器数据或桌面交互验收。
