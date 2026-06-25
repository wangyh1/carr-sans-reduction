from typing import Optional, Tuple

import matplotlib.colors as mcolors
import matplotlib.pyplot as plt
import numpy as np


def plot2d(data, title: str = "2D Visualization",
           show_colorbar: bool = True,
           fig_size: Tuple[int, int] = (10, 8),
           log_scale: bool = True,
           cmap: str = "jet",
           xlabel: str = "x",
           ylabel: str = "y",
           save_path: Optional[str] = None,
           dpi: int = 150,
           ax = None
):
    """绘制二维热力图

    Args:
        data: 2D numpy array
        title: 图标题
        show_colorbar: 是否显示颜色条
        fig_size: 图尺寸
        log_scale: 是否采用对数色标
        cmap: colormap
        xlabel: x轴名称
        ylabel: y轴名称
        save_path: 保存路径
        dpi: 图片分辨率
        ax: matplotlib轴对象，如果为None则创建新图

    Returns:
        fig, ax
    """

    # 数据检查
    if data.ndim != 2:
        raise ValueError(
            f"Expected 2D array, got {data.ndim}D"
        )

    if data.size == 0:
        raise ValueError("Input data is empty")

    if ax is None:
        fig, ax = plt.subplots(figsize=fig_size, dpi=dpi)
    else:
        fig = ax.get_figure()

    masked_data = np.ma.masked_invalid(data)
    masked_data = np.ma.masked_less_equal(masked_data, 0)

    try:
        if log_scale:
            valid = masked_data.compressed()
            if len(valid) == 0:
                raise ValueError("No positive values for LogNorm")
            norm = mcolors.LogNorm(vmin=valid.min(), vmax=valid.max())
            im = ax.imshow(masked_data, cmap=cmap, origin='lower', aspect='auto', norm=norm)
        else:
            im = ax.imshow(masked_data, cmap=cmap, origin='lower', aspect='auto')

    except Exception as e:
        if ax is None:
            plt.close(fig)
        raise RuntimeError(f"Plot failed: {e}")

    # 设置标题和标签
    ax.set_title(title, fontsize=14)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)

    # 添加颜色条
    if show_colorbar:
        cbar = plt.colorbar(im, ax=ax)
        cbar.set_label('Intensity')
        if log_scale:
            cbar.ax.yaxis.set_major_locator(plt.LogLocator(base=10))

    ax.grid(False)
    if ax is None:
        plt.tight_layout()

    if save_path:
        fig.savefig(save_path, bbox_inches="tight")
        print(f"2D fig Saved -> {save_path}")

    return fig, ax


if __name__ == "__main__":
    from scan import Scan

    data_2d = Scan('../test_data/Silver_8mm_500_4500rpm_8h_20260513_172825.txt')

    fig, ax = plot2d(data_2d.get_data(), 'Visualizer Test')
    plt.show()
