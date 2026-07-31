# 玻璃态碳绝对强度标定

## 配置层级

绝对标度属于一次规约批次的处理策略，因此参考曲线在批次配置中选择，而不
写入仪器配置或普通样品信息。项目提供专用文件：

`config/batch_glassy_carbon_absolute.yaml`

该文件只用于规约 SRM 3600 玻璃态碳标准样。普通未知样品不得直接选用
`reference_curve`，否则程序会把未知样品自身拟合到玻璃态碳曲线。

## 参考曲线

`reference_data/SRM3600_SANS_Reference_Values_div_6.409.dat` 来自 NIST 工作簿
`3600_DataFile_2016-05-16.xlsx` 的 `Reference Values!A6:G187`：q 保持不变，
参考强度和全部绝对不确定度列 B:G 均除以 6.409。文件含 182 个点，q 范围为
0.008398–0.2475 Å⁻¹。

这些是 SANS 参考值，不是认证值。组合标准相对不确定度约为 5.13%，扩展相对
不确定度约为 10.06%（k=2）。

## 标定算法

程序在配置的 0.05–0.15 Å⁻¹ 区间内对参考曲线作 log(q)-log(I) 插值，并以
参考/实测强度比的逆相对方差加权几何平均值作为乘法因子：

```text
ln(C) = sum[w * ln(I_reference / I_measured)] / sum(w)
I_absolute = C * I_measured
Var(I_absolute) = C^2 * Var(I_measured)
```

输出单位为 `1/cm`。HDF5 快照记录 C、拟合 q 范围、点数、RMS 和最大相对
残差、参考文件绝对路径与 SHA-256，以及标准和扩展不确定度。

## 运行

```powershell
sans-reduce reduce `
  --instrument-config config/carr-sans-30m.yaml `
  --batch-config config/batch_glassy_carbon_absolute.yaml `
  --sample-info config/GlassyCarbon2605.yaml `
  --output-dir output/absolute_srm3600
```

当前仪器流水线采用相对于束轴像素的立体角修正，因此标定因子依赖探测器距离
（以及相同的波长、光阑、归一化和修正设置）。不同几何位置应分别用对应的
玻璃态碳测量得到因子。随后规约普通样品时，在该几何位置的批次配置中使用：

```yaml
absolute_scale_method: factor
absolute_scale_factor: <对应位置的玻璃态碳拟合因子>
```
