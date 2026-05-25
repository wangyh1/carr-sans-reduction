import numpy as np

from Visualizer import *


class Scan:
    """小角中子散射实验数据类。

    该类用于存储和处理小角中子散射实验数据，包含实验参数信息和数据矩阵。
    实验参数信息以键值对形式存储，数据部分以numpy数组格式存储。
    """
    def __init__(self, file_path=None):
        """初始化Sans对象。

        Args:
            file_path (str, optional): 数据文件路径，如果提供则直接解析该文件
        """
        self.header = {}
        self.data = np.array([])

        if file_path:
            self.parse_file(file_path)

    def parse_file(self, file_path):
        """解析实验数据文件。

        该方法读取并解析数据文件，将实验参数信息存储为字典，
        数据部分存储为numpy数组。文件格式为：以#开头的文件头，用"######"
        作为分隔符，后跟128行128列的数据，数据以逗号分隔。

        Args:
            file_path (str): 数据文件的路径

        Raises:
            FileNotFoundError: 当文件不存在时抛出
            ValueError: 当文件格式不正确时抛出
        """
        try:
            with open(file_path, 'r', encoding='utf-8') as file:
                lines = file.readlines()
        except FileNotFoundError:
            raise FileNotFoundError(f"文件 {file_path} 不存在")
        except UnicodeDecodeError:
            raise ValueError(f"File {file_path} is not utf-8.")

        # 去除每行末尾的换行符和空行
        lines = [line.strip() for line in lines if line.strip()]

        # 找到分隔符的位置
        separator_index = -1
        for i, line in enumerate(lines):
            if line.startswith('######'):
                separator_index = i
                break

        if separator_index == -1:
            raise ValueError("文件中未找到分隔符 '######'")

        # 解析文件头（以#开头的行）
        header_lines = []
        for i in range(separator_index):
            line = lines[i]
            if line.startswith('#'):
                key, value = line[1:].split('=', 1)
                self.header[key.strip()] = value.strip()
                clean_header = line[1:].strip()
                header_lines.append(clean_header)
            else:
                raise ValueError(f"实验信息行格式错误: {line} (行号: {i + 1})")

        # 解析数据部分
        data_lines = lines[separator_index + 1:]

        if len(data_lines) != 128:
            raise ValueError(f"{file_path}数据行数不正确，期望128行，实际{len(data_lines)}行")

        data_matrix = []
        for i, line in enumerate(data_lines):
            # 按逗号分割数据
            values = line.split(',')

            if len(values) != 128:
                raise ValueError(f"{file_path}第{i + 1}行数据列数不正确，期望128列，实际{len(values)}列")

            try:
                row = [int(val.strip()) for val in values]
                data_matrix.append(row)
            except ValueError as e:
                raise ValueError(f"第{i + 1}行数据格式错误: {e}")

        # 将数据转换为numpy数组
        self.data = np.array(data_matrix)

    def get_header(self):
        """获取文件头信息。

        Returns:
            dict: 包含文件头键值对的字典
        """
        return self.header.copy()

    def get_data(self):
        """获取数据矩阵。

        Returns:
            numpy.ndarray: 128x128的数据矩阵
        """
        return self.data.copy()

    def print_summary(self):
        """打印数据摘要信息。
        """
        print(f"文件头键值对数量: {len(self.header)}")
        print("文件头内容:")
        for key, value in self.header.items():
            print(f"  {key}: {value}")

        print(f"\n数据矩阵尺寸: {self.data.shape}")

    def visualize(self, show_colorbar=True, fig_size=(10, 8), log_scale=True):
        """绘制数据的2D热力图象。

        Args:
            show_colorbar (bool): 是否显示颜色条
            fig_size (tuple): 图像尺寸
            log_scale (bool): 是否对颜色强度使用对数刻度

        Returns:
            matplotlib.figure.Figure: 生成的图像对象
        """
        return plot2d(self.get_data(), self.get_header()['scan title'], show_colorbar, fig_size, log_scale)


    def save_to_file(self, output_file_path):
        """将数据保存到文件。

        Args:
            output_file_path (str): 输出文件路径
        """
        with open(output_file_path, 'w', encoding='utf-8') as file:
            # 写入文件头
            for key, value in self.header.items():
                file.write(f"# {key} = {value}\n")

            # 写入分隔符
            file.write("##############################\n")

            # 写入数据
            for row in self.data:
                row_str = ','.join([str(val) for val in row])
                file.write(row_str + '\n')


if __name__ == "__main__":
    scan = Scan('../test_data/Silver_8mm_500_4500rpm_8h_20260513_172825.txt')
    fig = scan.visualize()
    plt.show()
