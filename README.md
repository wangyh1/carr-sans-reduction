# carr-sans-reduction

将 CARR 堆 SANS 谱仪的 ASCII 探测器数据规约为一维 `I(q)`，并保存可追溯的 HDF5 快照。主流程支持归一化、相对立体角修正、透射率校正、空 Cell 扣除、厚度归一化、束挡阴影 mask，以及可选的空气直射束 I0 绝对标定。暗计数、探测器灵敏度和独立 blocked-beam 数值扣除尚未实现。

## 安装

在项目根目录创建环境并安装：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

图形界面使用 `python -m pip install -e ".[gui]"` 安装。
开发测试使用 `python -m pip install -e ".[dev,gui]"` 和 `python -m pytest -q`。

## 图形界面与文件选择

Windows 安装 GUI 依赖后，双击项目根目录的 [sans-reduction.bat](sans-reduction.bat) 即可打开工作台。脚本优先使用项目的 `.venv`，也可使用命令行中的 `python`。

也可在已安装 GUI 依赖的环境中运行以下命令，或运行 `sans-reduce-gui`。

```powershell
python -m sans_reduction.gui
```

工作台按“测量、几何标定、MASK、规约设置、结果”组织：

1. 添加测量，手动选择样品及所需参考扫描，填写样品名、厚度、波长和光阑。
2. 在规约设置中确认探测器尺寸、像素尺寸及其来源；按需加载独立 MASK。
3. 每次任务分别完成束心与样探距标定，检查结果后应用到所选测量。束心支持标样衍射环和直射束 ROI 计数质心；样探距支持标样衍射环和明确来源的 `offset + dtz`。`dtz` 是扫描头 `motor positions` 第一项，单位 mm。
4. 设置归一化、校正和 q 分箱，选择输出目录，先预检再规约所选或全部测量。

“保存/读取规约配置”保存可复用的探测器基础参数和处理选项，不保存测量文件列表、MASK 路径或本次标定。新建任务需重新选择文件和应用标定。界面编辑的参数直接用于执行，无须先保存。

工作台的“导入旧版 YAML”菜单可按任意顺序分别导入仪器配置、批次配置和样品信息。仪器配置更新探测器参数和固定 MASK，批次配置更新规约选项，样品信息替换测量表。导入的测量需在当前任务完成标定。也可在 MASK 页单独导入仪器 YAML 中的 MASK 并导出为独立文件。

详细操作、MASK 示例、条件输入和自测步骤见[工作台使用说明](docs/task-workflow.md)。命令行 `reduce-files` 和交互菜单的“选文件规约”也使用同一任务、标定与执行逻辑；参数见 `sans-reduce reduce-files --help`。

### 分享 GUI 源码

保留目录结构，提供 `src/sans_reduction/`、`pyproject.toml`、`README.md`、`LICENSE` 和 `sans-reduction.bat`。接收方使用 Python 3.9 或以上版本，在解压后的根目录执行一次安装，然后双击启动脚本。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[gui]"
```

如需复现实验，再附上对应的 YAML、原始扫描及标定扫描。旧版 YAML 模板可从 `config/` 选取。测量导出 YAML 保存扫描路径，请让路径指向接收方可访问的文件。

### Windows 便携版

将便携版 ZIP 完整解压到路径较短的可写目录，打开解压后的 `sans-reduce-gui` 文件夹，双击 `sans-reduce-gui.exe`。包内包含 Python 和 GUI 依赖，默认输出目录为程序旁的 `output`。

维护者可在具备 PyInstaller、Hatchling、pytest 和 GUI 依赖的 Windows 构建环境运行 `.\scripts\build_release.ps1 -Gui`。脚本测试后将 ZIP 写入 `release/<版本>-gui/`。

## 兼容入口：三份 YAML 批量规约

已有 CLI 工作流仍可使用三份配置模板：

- [`config/carr-sans-30m.yaml`](config/carr-sans-30m.yaml)：仪器几何、位置标定和探测器 mask。
- [`config/batch.yaml`](config/batch.yaml)：本批次的归一化、校正开关、q 分箱及束斑 ROI 参数。
- [`config/sample_info_example.yaml`](config/sample_info_example.yaml)：波长、光阑，以及每条测量的样品、厚度和扫描文件。

先复制并填写样品信息模板，再运行：

```powershell
sans-reduce reduce `
  --instrument-config config/carr-sans-30m.yaml `
  --batch-config config/batch.yaml `
  --sample-info config/my_measurements.yaml
```

在交互终端中不带参数运行 `sans-reduce`，或双击 Windows 单文件夹发行版的
`sans-reduce.exe`，会打开操作菜单；原有带参数命令保持不变。

模板中的 `example_*.txt` 是占位路径，不能直接用于规约。扫描相对路径以样品信息 YAML 所在目录为基准；整数扫描号会按 `<编号>.txt` 解析。三份配置的 `instrument_id` 必须一致。

当前 `batch.yaml` 开启绝对标定，因此每条测量必须提供 `air_direct` 和 `air_direct_attenuator_transmission`。未使用衰减片时明确填 `1.0`；使用衰减片时填实测透过率。绝对标定还要求透射率校正与厚度归一化开启。具体公式及不确定度范围见[开发者指南](docs/developer-guide.md#45-直射束-i0-绝对标定)。

`reduce` 默认处理样品信息中的全部 `measurements`。可用 `--output-dir DIR` 改变输出目录，`--overwrite` 覆盖同名结果；全局 `-v` 和 `--log-file FILE` 放在 `reduce` 之前。完整参数见 `sans-reduce --help` 和 `sans-reduce reduce --help`。

## 兼容入口：诊断命令

以下子命令也使用同一套三级 YAML，通过从零开始的 `--measurement-index` 选择一条测量：

- `calculate-transmission`：计算样品或空 Cell 的透射率；用 `--target sample` 或 `--target empty-cell` 选择。
- `calibrate-beam-center`：从单个强衍射环标定束流中心。
- `calibrate-detector-distance`：在已知束心下标定样探距电机偏移。

报告可用 `--output` 写入文件；省略时输出到终端。标定命令只生成供审核的报告，不自动改写仪器配置。各命令的选项见对应 `--help`，算法和报告契约见[开发者指南](docs/developer-guide.md)。

## 输出

结果按样品名、光阑直径、波长和样品散射数据头中的第一个探测器电机位置命名，例如：

```text
output/GlassyCarbon_8mm_6A_0.5m.dat
output/snapshots/GlassyCarbon_8mm_6A_0.5m.h5
```

`.dat` 文件使用三行表头和 `Q`、`I(Q)`、`Sigma I(Q)` 三列；强度单位取决于配置。启用直射束绝对标定时为 `1/cm`；关闭时保留相应归一化及厚度单位。`.h5` 保存输入、各处理阶段、mask、配置和来源记录，供复核，不是绘图时的首选文件。

科学计算顺序、误差传播、数据契约和 HDF5 字段见[开发者指南](docs/developer-guide.md)。

## 许可证

[MIT](LICENSE)
