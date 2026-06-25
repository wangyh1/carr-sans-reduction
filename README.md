# CARR堆中子小角散射（SANS）谱仪数据处理软件

Author：王禹皓 Yuhao WANG (2540993941@qq.com)
> 将CARR堆SANS谱仪上得到的原始探测器数据批量处理为 I(q) 曲线。

## 功能特性

<!-- TODO: 列出已实现/计划实现的功能 -->
- 解析原始 txt 数据文件（头文件参数 + 128×128 探测器矩阵）
- 计算 q 值并进行径向平均，输出 I(q) 曲线
- 支持命令行调用（sans-reduce）
- TODO: 背景扣除 / mask / 透过率校正（如适用）

## 安装

### 环境要求

- Python `>=` 3.9

### 安装步骤
 
```bash
git clone <TODO: 仓库地址>
cd carr-sans-reduction
pip install -e .
```
 
`-e`（editable 模式）安装后，代码修改会立即生效，不用重新安装，适合开发阶段。给同组人用时也可以去掉 `-e` 做正式安装。
 
## 使用示例
 
### 命令行调用
 
```bash
sans-reduce <输入文件路径> -o <输出文件路径>
```
 
例如：
 
```bash
sans-reduce data/sample_raw.txt -o outputs/sample_Iq.txt
```
 
<!-- TODO: 根据实际CLI参数补充示例，比如批处理整个文件夹、自定义bin数量、指定mask文件等 -->

### 日志
 
默认输出 INFO 级别日志到终端（stderr，不影响 stdout 输出）。排查问题时可以加 `-v` 输出更详细的 DEBUG 日志，也可以用 `--log-file` 把日志同时写入文件，方便批处理时回溯某次运行记录：
 
```bash
sans-reduce data/sample_raw.txt -o outputs/sample_Iq.txt -v --log-file logs/run.log
```
 
查看所有可用参数：
 
```bash
sans-reduce --help
```
 
## 输入文件格式
 
<!-- TODO: 按实际确定的格式填写 -->
 
原始数据文件为 `.txt` 格式，结构如下：
 
1. **头部**（第 1–N 行）：键值对形式，每行一个参数
```
   wavelength = TODO（单位）
   sample_detector_distance = TODO（单位）
   beam_center_x = TODO
   beam_center_y = TODO
   pixel_size = TODO（单位）
```
2. **数据矩阵**（第 N+1 行起）：128 × 128 个数值，TODO（分隔符说明，例如空格/逗号分隔）
## 输出文件格式
 
<!-- TODO: 按实际确定的格式填写 -->
 
输出为 `.txt` / `.csv` 文件，包含以下列：
 
| 列名 | 说明     | 单位            |
|------|----------|-----------------|
| q    | 散射矢量 | TODO（如 Å⁻¹）  |
| I    | 散射强度 | TODO            |
| dI   | 强度误差 | TODO（如适用）  |
 
## 项目结构
 
```
src/sans_reduction/
├── cli.py          # 命令行入口
├── io.py           # 文件读写
├── reduction.py    # 核心算法：q计算、径向平均
└── corrections.py  # 背景/mask等校正
```
 
## 依赖
 
详见 `pyproject.toml`，主要依赖：
 
- numpy
- scipy
- matplotlib
## 开发 / 测试
 
```bash
pip install -e ".[dev]"
pytest
```
 
## 许可证
 
本项目采用 [MIT License](LICENSE)。
 
## 致谢 / 引用
 
<!-- TODO: 如果用到了某个公式/算法/论文，可以在此说明 -->

---
以下为草稿


#### 3.1.1 H2O 标准法

$$
\frac{dΣ}{dΩ}(q) = \frac{1}{η·d·T_s·M_s} \times ( \frac{I_s-I_{bg}}{M_s} - T_s·\frac{I_{ec}-I_{bg}}{M_{ec}} ) / ( \frac{I_w-I_{bg}}{M_w} - T_w·\frac{I_{ec}-I_{bg}}{M_{ec}} ) \times \frac{dΣ}{dΩ}_{water}
$$

其中：

* $I_s$ = 样品散射数据
* $I_{ec}$ = 空样品盒散射数据
* $I_{bg}$ = 暗电流 / blocked beam 数据
* $I_w$ = H₂O 标准样品散射数据
* $M_s$, $M_{ec}$, $M_w$ = 各自的监控器计数
* $T_s$, $T_w$ = 样品和水标准样品的透射率
* $η$ = 探测器效率
* $d$ = 样品厚度
* $dΣ/dΩ_{water}$ = H₂O 的已知微分散射截面

#### 3.1.2 直射束法（Direct Beam / Empty Beam Flux）

根据 NIST NCNR SANS reduction help 与 ORNL drtSANS 文档，样品散射强度与绝对微分截面的关系可写为：

$$
I(q) = φ · A · d · T · \frac{dΣ}{dΩ}(q) · ΔΩ · ε · t
$$

记：

$$
K = φ · A · ΔΩ · ε · t
$$

则直射束法绝对标定公式为：

$$
\frac{dΣ}{dΩ}(q) = \frac{I(q)}{K · d · T}
$$

其中：

* $I(q)$ = 已完成暗电流、本底、空盒、透射、灵敏度等修正后的样品散射强度
* $K$ = 由衰减直射束/空束流测量得到的绝对比例因子
* $d$ = 样品厚度 (cm)
* $T$ = 样品透射率
* $φ$ = 样品位置的入射中子通量
* $A$ = 入射束在样品位置的有效截面积
* $ΔΩ$ = 单像素对应的立体角
* $ε$ = 探测器效率
* $t$ = 有效计数时间（或等效 monitor 归一化后的计数时间）

对于采用空束流法自动求 $K$/$κ$ 的实现，应在直射束中心 ROI 内积分衰减空束流，结合衰减器透过率、计数时间、monitor 计数、像素尺寸、样品-探测器距离等信息自动求得比例因子。


