# CARR堆中子小角散射（SANS）谱仪数据处理软件

Author：王禹皓 Yuhao Wang 2540993941@qq.com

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


