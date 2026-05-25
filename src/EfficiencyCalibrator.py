import numpy as np
import os

from Scan import Scan
from Visualizer import plot2d


class EfficiencyCalibrator:
    """A calibrator for detector efficiency."""

    def __init__(self, efficiency_path):
        """Initialize calibrator."""

        self.efficiency_data = Scan(efficiency_path).get_data()
        self.calibrate_matrix = self.efficiency_data.mean() / self.efficiency_data

    def calibrate(self, data):
        """calibrate efficiency."""

        result = data * self.calibrate_matrix

        return result


if __name__ == "__main__":
    import matplotlib.pyplot as plt

    calibrator = EfficiencyCalibrator('../test_data/Ban_8mm_500_4500rpm_8h_20260512_182304.txt')
    before_calibrate = Scan('../test_data/Silver_8mm_500_4500rpm_8h_20260513_172825.txt')
    after_calibrate = calibrator.calibrate(before_calibrate.get_data())

    fig, ax = plot2d(after_calibrate, 'after calibrated')
    plt.show()
