import matplotlib.pyplot as plt

from sans_reduction.scan import Scan
from sans_reduction.plot import plot2d

data_2d = Scan('test_data/Silver_8mm_500_4500rpm_8h_20260513_172825.txt')

fig, ax = plot2d(data_2d.get_data(), 'Visualizer Test')
plt.show()
