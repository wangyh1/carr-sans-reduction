import matplotlib.pyplot as plt

from sans_reduction.scan import Scan
from sans_reduction.plot import plot2d
from sans_reduction.EfficiencyCalibrator import EfficiencyCalibrator

calibrator = EfficiencyCalibrator('../test/test_data/Ban_8mm_500_4500rpm_8h_20260512_182304.txt')
before_calibrate = Scan('../test/test_data/Silver_8mm_500_4500rpm_8h_20260513_172825.txt')
after_calibrate = calibrator.calibrate(before_calibrate.get_data())

# 需要处理前后结果选这个
fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(20, 8))
fig_temp1, ax1 = plot2d(before_calibrate.get_data(), 'Before Calibrated', ax=ax1)
fig_temp2, ax2 = plot2d(after_calibrate, 'After Calibrated', ax=ax2)
plt.tight_layout()
plt.show()

# 只需要处理后结果选这个
# fig, ax = plot2d(after_calibrate, 'After Calibrated')
# plt.show()
