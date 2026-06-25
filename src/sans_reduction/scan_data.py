"""SANSData - 统一的 SANS 二维数据模型。

每个 SANSData 对象封装：
  - 二维计数矩阵 (data)
  - 二维误差矩阵 (error)，始终伴随 data 传递
  - 元数据字典 (metadata)：监控器计数、波长、距离等
"""


import copy
from dataclasses import dataclass, field
from typing import Optional

import numpy as np


@dataclass
class SANSData:
    """SANS 二维探测器数据容器。"""

    data: np.ndarray                          # 2D 计数矩阵 (rows, cols)
    error: np.ndarray                         # 2D 误差矩阵，与 data 同形状
    metadata: dict = field(default_factory=dict)

    # ── 常用元数据快捷属性 ──────────────────────────────

    @property
    def shape(self) -> tuple[int, int]:
        return self.data.shape

    @property
    def monitor(self) -> float:
        return float(self.metadata.get("monitor", 1.0))

    @monitor.setter
    def monitor(self, value: float):
        self.metadata["monitor"] = value

    @property
    def wavelength(self) -> float:
        """中子波长 (Å)。"""
        return float(self.metadata.get("wavelength_A", 5.0))

    @wavelength.setter
    def wavelength(self, value: float):
        self.metadata["wavelength_A"] = value

    @property
    def sdd(self) -> float:
        """样品-探测器距离 (cm)。"""
        return float(self.metadata.get("sdd_cm", 400.0))

    @sdd.setter
    def sdd(self, value: float):
        self.metadata["sdd_cm"] = value

    @property
    def pixel_size(self) -> float:
        """像素尺寸 (mm)。"""
        return float(self.metadata.get("pixel_size_mm", 5.0))

    @pixel_size.setter
    def pixel_size(self, value: float):
        self.metadata["pixel_size_mm"] = value

    @property
    def transmission(self) -> float:
        return float(self.metadata.get("transmission", 1.0))

    @transmission.setter
    def transmission(self, value: float):
        self.metadata["transmission"] = value

    @property
    def thickness(self) -> float:
        """样品厚度 (cm)。"""
        return float(self.metadata.get("thickness_cm", 0.1))

    @thickness.setter
    def thickness(self, value: float):
        self.metadata["thickness_cm"] = value

    @property
    def sample_name(self) -> str:
        return self.metadata.get("sample_name", "Unknown")

    @sample_name.setter
    def sample_name(self, value: str):
        self.metadata["sample_name"] = value

    @property
    def filename(self) -> str:
        return self.metadata.get("filename", "")

    @filename.setter
    def filename(self, value: str):
        self.metadata["filename"] = value

    @property
    def measure_time(self) -> float:
        """测量时长 (s)。"""
        return float(self.metadata.get("measure_time_s", 0.0))

    # ── 工厂方法 ─────────────────────────────────────

    @classmethod
    def from_array(cls, data: np.ndarray, metadata: Optional[dict] = None) -> SANSData:
        """从 numpy 数组创建，自动生成泊松误差。"""
        data = np.asarray(data, dtype=np.float64)
        error = np.sqrt(np.maximum(data, 0))
        return cls(data=data, error=error, metadata=metadata or {})

    @classmethod
    def zeros_like(cls, other: SANSData) -> SANSData:
        return cls(
            data=np.zeros_like(other.data),
            error=np.zeros_like(other.error),
            metadata=copy.deepcopy(other.metadata),
        )

    # ── 算术运算（带误差传递） ────────────────────────

    def copy(self) -> SANSData:
        return SANSData(
            data=self.data.copy(),
            error=self.error.copy(),
            metadata=copy.deepcopy(self.metadata),
        )

    def subtract(self, other: SANSData, scale: float = 1.0) -> SANSData:
        """self - scale * other，误差平方和传递。"""
        new_data = self.data - scale * other.data
        new_error = np.sqrt(self.error ** 2 + (scale * other.error) ** 2)
        result = self.copy()
        result.data = new_data
        result.error = new_error
        return result

    def divide_scalar(self, value: float) -> SANSData:
        """除以标量，误差同比缩放。"""
        if value == 0:
            raise ZeroDivisionError("除数不能为零")
        result = self.copy()
        result.data = self.data / value
        result.error = self.error / abs(value)
        return result

    def multiply_scalar(self, value: float) -> SANSData:
        """乘以标量。"""
        result = self.copy()
        result.data = self.data * value
        result.error = self.error * abs(value)
        return result

    def divide_elementwise(self, other: SANSData) -> SANSData:
        """逐元素除法 self/other，误差按相对误差传播。"""
        safe_other = np.where(other.data != 0, other.data, np.nan)
        ratio = self.data / safe_other
        rel_err_self = np.where(self.data != 0, self.error / np.maximum(np.abs(self.data), 1e-300), 0)
        rel_err_other = np.where(other.data != 0, other.error / np.abs(other.data), 0)
        new_error = np.abs(ratio) * np.sqrt(rel_err_self ** 2 + rel_err_other ** 2)
        new_error = np.nan_to_num(new_error, nan=0.0)
        result = self.copy()
        result.data = np.nan_to_num(ratio, nan=0.0)
        result.error = new_error
        return result

    def apply_mask(self, mask: np.ndarray) -> SANSData:
        """将 mask=True 的像素置零。"""
        result = self.copy()
        result.data = np.where(mask, 0.0, self.data)
        result.error = np.where(mask, 0.0, self.error)
        return result

    def __repr__(self):
        name = self.sample_name or self.filename or "SANSData"
        return f"<SANSData '{name}' shape={self.shape}>"
