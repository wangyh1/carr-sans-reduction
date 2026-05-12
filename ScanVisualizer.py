import numpy as np
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm

from Scan import Scan


class ScanVisualizer:
    """实验数据可视化类。

    该类将Scan对象中的数据以热力图的形式展示。
    """

    def __init__(self, scan):
        """初始化可视化器。

        Args:
            scan (Scan): SansData对象
        """
        self.sans_data = scan
        self.title = scan.get_header()['scan title']
        self.data = scan.get_data()

    def visualize_data(self, show_colorbar=True, fig_size=(10, 8), log_scale=True):
        """绘制数据的2D热力图象。

        Args:
            show_colorbar (bool): 是否显示颜色条
            fig_size (tuple): 图像尺寸
            log_scale (bool): 是否对颜色强度使用对数刻度

        Returns:
            matplotlib.figure.Figure: 生成的图像对象
        """
        fig, ax = plt.subplots(figsize=fig_size)

        # 选择是否使用对数映射
        if log_scale:
            # 确保数据中没有负值或零，因为对数不能处理这些值
            positive_data = np.abs(self.data) + 1e-9  # 添加小的正数避免log(0)
            im = ax.imshow(positive_data, cmap='jet', aspect='auto', origin='lower', norm=LogNorm())
        else:
            im = ax.imshow(self.data, cmap='jet', aspect='auto', origin='lower')

        # 设置标题和标签
        ax.set_title(self.title)
        ax.set_xlabel('x')
        ax.set_ylabel('y')

        # 添加颜色条
        if show_colorbar:
            cbar = plt.colorbar(im, ax=ax)
            cbar.set_label('intensity')
            if log_scale:
                cbar.ax.yaxis.set_major_locator(plt.LogLocator(base=10))

        plt.tight_layout()
        return fig


if __name__ == "__main__":

    path = 'data/Ga/exp4_scan1315_20260331_130234.txt'
    sans_data = Scan(path)
    visualizer = ScanVisualizer(sans_data)

    fig = visualizer.visualize_data()
    plt.show()
