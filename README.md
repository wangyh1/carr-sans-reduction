# carr-sans-reduction

将 CARR 堆 SANS 谱仪产生的 ASCII 原始探测器数据规约为一维 `I(q)` 曲线，并同时保存可追溯的开发快照。

当前版本已经走通强制相对立体角修正、有效像素 mask、透射率矫正、空 Cell
扣除和 beamstop 阴影自动 mask，但尚无绝对强度标定。结果适合开发验证，
尚不能直接作为正式实验结论或发表数据。

## 当前流程

```text
样品散射 ASCII ─→ 原始计数及泊松方差 ─→ 独立归一化 ─→ I·Ω₀/Ω ─→ 可选 I/T ─┐
                                                                              ├→ 可选空 Cell 扣除
空 Cell ASCII ───→ 原始计数及泊松方差 ─→ 独立归一化 ─→ I·Ω₀/Ω ─→ 可选 I/T ─┘
  → 可选按样品厚度（mm）归一化
  → 仪器、批次、样品信息三级 YAML 配置解析
  → 可选 beamstop 阴影自动检测并与配置 mask 合并
  → q-map
  → 最终 mask 后的自动 q 范围及手动边界解析
  → 最终 mask 后的无权径向平均
  → ReductionResult
       ├─ output/<sample>_<aperture>mm_<wavelength>A_<position>m.dat
       └─ output/snapshots/<同名 stem>.h5
```

已实现的核心模块包括：

- ASCII 原始数据读取和 `Scan` 建模；
- 仪器、批次和样品信息三级 YAML 的显式读取与交叉校验；
- 同批次多样品、多探测器位置以及重复扫描合并；
- 基于探测器几何的 q-map；
- 自动 q 覆盖范围及手动 q 边界；
- 按百万 monitor 计数、按一小时或不归一化；
- 平面矩形像素立体角计算、束轴参考的相对立体角修正和方差传播；
- 样品与空 Cell 独立透射率矫正及方差传播；
- 独立归一化后的空 Cell/背景扣除及方差传播；
- 扣除后按样品厚度（mm）归一化及方差传播；
- 由移开 beamstop 的直射束和透射束计算样品或空 Cell 透射率；
- 基于单个强衍射环的束流中心标定；
- 使用该探测器位置对应束心的单扫描样探距电机偏移标定；
- 仪器配置内嵌 mask、有效像素编译及 mask 后的径向平均；
- 无需 beamstop 直径、搜索半径或阈值输入的束挡阴影自动 mask；
- 完整 `ReductionResult` 及双结果输出；
- `reduce` CLI 与分级日志。

尚未实现：暗计数、灵敏度、独立 blocked-beam 测量数值扣除
以及绝对强度标定。相关配置一旦启用会明确失败，不会被静默忽略。立体角
修正是规约的固定步骤，没有 YAML 开关或 CLI 停用选项。

## 安装

```bash
python -m venv .venv
```

Windows PowerShell：

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

开发测试：

```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
```

HDF5 开发快照由 `h5py` 写出，已列入项目依赖。

## 使用 CLI

```powershell
sans-reduce reduce `
  --instrument-config config/instrument.yaml `
  --batch-config config/batch.yaml `
  --sample-info config/sample_info.example.yaml
```

该命令处理样品信息文件中的全部 `measurements`。默认结果例如：

```text
output/GlassyCarbon_8mm_6A_0m.dat
output/GlassyCarbon_8mm_6A_0.5m.dat
output/snapshots/GlassyCarbon_8mm_6A_0m.h5
output/snapshots/GlassyCarbon_8mm_6A_0.5m.h5
```

输出 stem 自动按以下规则生成：

```text
{sample_name}_{sample_aperture_diameter_mm}mm_
{wavelength_angstrom}A_{detector_motor_position_mm / 1000}m
```

其中探测器电机位置只从样品散射数据头的 `motor positions[0]` 读取。
同一测量内的多个散射扫描必须具有相同位置。数值使用英文小数点并去掉
无意义的末尾零，因此 `500 mm → 0.5m`、`2000 mm → 2m`。重名结果会
直接报错，不会自动加序号或覆盖。

`reduce` 不接受 `--wavelength`、`--beam-center`、`--mask`、
`--empty-cell` 或旧的 `--config`。可选 CLI 参数只有：

- `-o, --output-dir DIR`：修改输出根目录；
- `--overwrite`：允许替换该批次所有同名 `.dat` 与 `.h5`；
- `-v`：DEBUG 日志，必须放在 `reduce` 子命令之前；
- `--log-file FILE`：追加保存 UTF-8 日志，同样是全局参数。

```powershell
sans-reduce -v --log-file logs/reduce.log reduce `
  --instrument-config config/instrument.yaml `
  --batch-config config/batch.yaml `
  --sample-info config/sample_info.example.yaml `
  --output-dir output `
  --overwrite
```

mask 直接放在仪器配置的 `detector.mask` 中，不再有独立版本字段。矩形
采用包含端点的 `(x, y)` 像素坐标；探测器 `shape` 顺序为
`[rows, columns]`，并且必须与样品探测器矩阵完全一致。

```yaml
detector:
  shape: [128, 128]
  mask:
    regions:
      - name: bad-column
        type: rectangle
        enabled: true
        x_range: [112, 112]
        y_range: [47, 95]
      - name: detector-edge
        type: edge
        enabled: true
        width_pixels: 2
```

当前 schema 支持 `rectangle` 和 `edge`。未知字段、重复键、重复区域名、
越界坐标和不匹配的探测器尺寸都会被拒绝，不会自动裁剪。

规约可在空 Cell 扣除之后自动识别束芯周围的低强度 beamstop 阴影：

```yaml
auto_mask_beamstop: true
```

算法从束流中心附近的最多 `3×3` seed 开始，逐像素扩大检测窗口；每个窗口
使用数据自身的 Otsu 阈值，只保留与束芯相连、被高强度像素环包围且连续
两次扩窗保持稳定的暗连通域。检测窗口最多扩大到束芯内接探测器半径的一半，
防止把大尺度散射起伏误认成束挡。检测结果填孔、闭运算并向外安全膨胀一个
像素。无需配置 beamstop 直径、搜索半径、seed 半径或阈值。阴影不显著时
规约会明确失败，不会静默猜测或退回原 mask。

概念上的无效区域并集按有效 mask 语义实现为：

```text
final_valid_mask
  = configured_valid_mask AND NOT beamstop_shadow_mask
```

自动检测只生成 mask，不修改扣除后的二维强度或方差。`subtract_blocked_beam`
仍保留给未来独立 blocked-beam 测量的数值扣除，不控制本功能。

空 Cell 扣除由批次配置统一启用：

```yaml
subtract_empty_cell: true
```

每条样品信息记录直接关联对应文件：

```yaml
- sample_name: GlassyCarbon
  sample_thickness_mm: 1.07
  sample_scattering: [../data/sample.txt]
  empty_cell_scattering: [../data/empty_cell.txt]
  sample_direct: [../data/sample_direct.txt]
  empty_cell_direct: [../data/empty_cell_direct.txt]
  air_direct: [../data/air_direct.txt]
```

所有扫描字段始终使用数组；多个文件会在探测器形状和电机位置一致性校验
后合并计数、monitor 和计数时间。相对路径以样品信息 YAML 所在目录为
基准。整数扫描号 `1419` 等价于相对路径 `1419.txt`。

批次配置启用 `apply_transmission: true` 时，规约自动用 `air_direct` 作为
入射直射束，分别与 `sample_direct` 和 `empty_cell_direct` 计算透射率。
`calculate-transmission` 子命令仍可用于独立诊断：

```powershell
sans-reduce calculate-transmission `
  data/trans_direct.txt `
  data/trans_sample.txt `
  --config config/DefaultConfig.yaml `
  --mask config/mask.yaml `
  --output output/sample_transmission.yaml
```

束斑 ROI 只从直射束构造，并原样用于两次测量。程序使用配置中的
`normalization_mode` 分别归一化两幅探测器矩阵，不进行暗计数、空 Cell、
挡束或局部环带背景扣除。monitor 模式下：

```text
T = (transmitted_roi_counts / transmitted_monitor)
    / (direct_roi_counts / direct_monitor)
```

ROI 检测先用 `3×3` 中值滤波抑制孤立热像素，再做默认
`sigma=0.5 pixel` 的轻微高斯平滑。阈值位于有效像素中位基线与稳健束斑
峰值之间，默认比例为 `0.3`；随后使用 `2×2` 闭运算、填孔，并只保留
包含平滑束斑峰值的八连通区域。可用 `--threshold-ratio`、
`--morphology-size`、`--smoothing-sigma-pixels` 和
`--roi-dilation-iterations` 调整。默认不膨胀 ROI；如有充分依据可显式
增加膨胀次数。`--mask` 中的无效像素不会参与 ROI 识别或积分。

滤波和平滑只用于确定 ROI，报告中的原始及归一化积分始终来自未经滤波、
未经背景扣除的探测器计数。报告还保存 ROI 全部像素坐标、分割参数、
透射率及泊松统计不确定度。省略 `--output` 时报告输出到 stdout；已有
报告默认受保护。

报告中的 `transmission.value` 可审核后写入配置的 `sample_transmission`
或 `empty_cell_transmission`。归约中启用样品透射率矫正：

```yaml
apply_transmission: true
sample_transmission: 0.82
```

如果还启用空 Cell 扣除，必须同时配置空 Cell 透射率：

```yaml
apply_transmission: true
sample_transmission: 0.82
subtract_empty_cell: true
empty_cell_transmission: 0.96
```

归约先分别归一化样品和空 Cell，并对每个扫描应用相对立体角因子
`C_relative`，再执行 `I_corrected = I_normalized·C_relative/T` 和
`V_corrected = V_normalized·C_relative²/T²`，最后才做空 Cell 相减。
当前配置只保存透射率标量，因此归约将该值视为精确量，不额外传播透射率
测量不确定度；monitor 分母的相关尺度误差仍会在径向平均中分别传播。

束流中心标定不需要波长或样探距，但必须显式指定提供像素尺寸的配置：

```powershell
sans-reduce calibrate-beam-center `
  data/Silver_8mm_500_4500rpm_18.5h.txt `
  --config config/DefaultConfig.yaml `
  --empty-cell data/empty_cell.txt `
  --mask config/mask.yaml `
  --output output/beam_center.yaml
```

程序使用所选配置中的像素尺寸和归一化模式。启用
`subtract_empty_cell: true` 时，必须通过 `--empty-cell` 提供背景扫描；
标定扫描和空 Cell 会分别归一化后逐像素相减。`--mask` 指定的无效像素
不会参与寻峰、径向统计或圆拟合。随后程序以探测器几何中心为初值，将
强环分为 36 个方位扇区并进行稳健圆拟合。省略 `--output` 时，YAML
报告输出到 stdout。可选参数：

- `--empty-cell FILE`：提供空 Cell/背景扫描，必须与配置开关一致；
- `--mask FILE`：提供版本化 YAML mask；
- `--initial-center X Y`：指定拟合初值；
- `--ring-radius-range-mm MIN MAX`：限制强环物理半径搜索范围；
- `--sectors N`：修改方位扇区数；
- `--overwrite`：允许替换已有标定报告。

报告只包含束流中心、统计标准误差和环拟合质量，不计算或修改样探距及其
偏移量。审核报告中的 `beam_center.x_pixel` 和 `beam_center.y_pixel`
应写入仪器配置中对应电机位置的 `position_calibrations`。

样探距偏移标定每次只接收一个硬脂酸银扫描，并需要显式提供该探测器电机
位置下已标定的束心和入射波长：

```powershell
sans-reduce calibrate-detector-distance `
  data/Silver_8mm_500_4500rpm_18.5h.txt `
  --config config/DefaultConfig.yaml `
  --empty-cell data/empty_cell.txt `
  --mask config/mask.yaml `
  --wavelength 5.0 `
  --beam-center 59.90 65.64 `
  --output output/detector_distance.yaml
```

程序默认使用硬脂酸银 `48.68 Å` 的一阶衍射环，并使用所选配置中的像素尺寸。
程序拟合物理环半径、推导实际样探距，再减去文件头中的第一个电机位置。
不同探测器位置的束流中心可能不同，因此不跨位置合并输入或共享束心。
背景扣除、归一化和 mask 的输入语义与束流中心标定相同。
可选参数：

- `--empty-cell FILE`：提供空 Cell/背景扫描，必须与配置开关一致；
- `--mask FILE`：提供版本化 YAML mask；
- `--d-spacing ANGSTROM`：覆盖参考晶面间距；
- `--ring-order N`：选择衍射环级次；
- `--ring-radius-range-mm MIN MAX`：限制参考环搜索范围；
- `--overwrite`：允许替换已有标定报告。

报告中的 `calibration.detector_distance_offset_mm` 对应所选配置顶层同名
字段。命令只生成管理员审核用报告，不会自动改写配置 YAML；审核后应由
管理员显式更新配置。两种标定报告的 `format_version` 均为 `2`；
`processing` 节记录归一化比例、空 Cell 数据源及有效/屏蔽像素数。

## 用户曲线 `.dat`

用户文件只包含标题、规约完成时间、物理量、单位以及最终三列曲线：

```text
sample I(Q), reduction completed at 2026-07-22 14:35:20+08:00
Q                   I(Q)                Sigma I(Q)
1/angstrom          counts              counts
1.8010000000e-03    2.5180000000e+02    3.2000000000e+00
```

实际文件使用 Tab 分隔。头部不使用键值对、`#` 注释或 `# columns:` 前缀，便于 Origin 等软件按三行表头读取。数值区只有：

1. `Q`；
2. `I(Q)`；
3. `Sigma I(Q)`。

当前没有计算真实 `Sigma Q`，因此不会伪造该列；内部像素数等开发信息也不会混入用户文件。

## 开发快照 `.h5`

开发快照默认位于 `output/snapshots/`，用于归档和复现。主要内容包括：

- 样品及可选空 Cell `Scan` 的全部字段和原始探测器矩阵；
- 全部原始 ASCII、三份 YAML 的原文、路径、大小和 SHA-256；
- 完整解析后的 `ReductionConfig`；
- 原始计数、原始方差、样品与空 Cell 的归一化结果、每像素立体角、束轴
  参考立体角、相对修正因子、修正后的二维强度和方差、可选透射率矫正、
  空 Cell 扣除和每 mm 厚度归一化中间量；
- 配置有效像素矩阵、自动 beamstop 阴影矩阵、最终有效像素矩阵、q-map、
  解析后的 q 范围、q bin edges；
- 最终 q、I、dI、`n_pixels`；
- 规约完成时间、CLI 参数、软件版本和完整 provenance；
- 空 Cell/背景扣除状态和 blocked beam 预留接口状态。

快照是面向项目开发者的机器可读格式；用户绘图和后续拟合应优先读取同名 `.dat`。

## 配置

规约使用三份职责独立的 YAML：

1. [`config/instrument.yaml`](config/instrument.yaml)：跨批次稳定的仪器
   ID、像素尺寸、探测器尺寸、样探距偏移、内嵌 mask，以及各探测器电机
   位置对应的束芯标定；
2. [`config/batch.yaml`](config/batch.yaml)：本批次共用的归一化模式、
   q 分 bin、校正开关和透射率 ROI 参数；这里禁止波长、探测器电机位置
   和束芯字段；
3. [`config/sample_info.example.yaml`](config/GlassyCarbon2605.yaml)：
   波长、样品光阑直径，以及每个测量的样品名、厚度和五组数据文件。

三份文件的 `instrument_id` 必须全部为 `carr-sans-30m`。样品厚度在配置、
计算和输出单位中始终使用 `mm`。样品散射、空 Cell 散射、样品直射、
空 Cell 直射和空气直射与 `sample_name` 同级，不再嵌套。

探测器距离当前按下式得到：

```text
detector_distance_mm
  = scan.motor_positions[0] + detector_distance_offset_mm
```

其中 `scan.motor_positions[0]` 来自样品散射数据头。开发示例配置中的
偏移量当前为 `688 mm`。可使用
`calibrate-detector-distance` 生成审核用偏移标定报告，再由管理员将审核值
写入实际使用的仪器配置。束流中心按该电机位置在
`position_calibrations` 中精确查找；缺少对应标定时规约失败，不会退回
几何中心。

三种归一化模式：

- `monitor`：缩放至 `1,000,000` monitor counts；
- `time`：缩放至 `3600 s`，即一小时；
- `none`：保持原始 counts。

启用 `apply_thickness` 后，程序在可选空 Cell 扣除之后执行：

```text
I_per_mm = I / sample_thickness_mm
V_per_mm = V / sample_thickness_mm²
```

因此最终单位例如为 `counts_per_million_monitor_per_mm`。相对立体角修正
使用无量纲因子，不会给强度单位追加 `_per_sr`。

## Python API

```python
from sans_reduction.io import (
    read_batch_config,
    read_instrument_config,
    read_sample_info,
)

instrument = read_instrument_config("config/instrument.yaml")
batch = read_batch_config("config/batch.yaml")
sample_info = read_sample_info("config/GlassyCarbon2605.yaml")
```

完整批次编排由 CLI 完成；底层仍可组合 `resolve_scan_paths`、
`combine_scans`、`resolve_workflow_reduction_config` 和 `reduce_scan` 构建
定制工作流。

透射率计算 API 直接接收两个 `Scan`，不接收背景扫描：

```python
from sans_reduction.calibration import calculate_transmission
from sans_reduction.io import read_ascii_scan

direct = read_ascii_scan("data/trans_direct.txt")
transmitted = read_ascii_scan("data/trans_sample.txt")
transmission = calculate_transmission(
    direct,
    transmitted,
    normalization_mode="monitor",
    valid_pixel_mask=valid_pixel_mask,
)
print(
    transmission.transmission,
    transmission.statistical_standard_uncertainty,
)
```

`valid_pixel_mask` 中 `True` 表示有效像素。启用自动 beamstop mask 后，
结果中的 `configured_valid_pixel_mask` 保存调用方 mask，
`beamstop_detection.beamstop_mask` 以 `True` 表示自动阴影，
`valid_pixel_mask` 保存两者合并后的最终有效像素。mask 只限制 q 覆盖和
径向平均，不会把原始、归一化或扣除后的二维数组改成零或 `NaN`。
`empty_cell_scattering` 就是背景，不存在另一套独立“背景”输入。启用
`apply_transmission` 时样品归一化结果除以 `sample_transmission`；若同时
启用 `subtract_empty_cell`，空 Cell 归一化结果也除以
`empty_cell_transmission`，再逐像素相减并传播独立泊松方差。
`blocked_beam` 仍是未实现的预留接口。

更详细的数据契约与 HDF5 结构见 [`docs/developer-guide.md`](docs/developer-guide.md)。

## 许可证

[MIT](LICENSE)
