import pandas as pd
import glob
import os

# 设置目录路径
directory = "E:/数据备份/0526/new/split"

# 1. 获取目录下所有csv文件
csv_files = glob.glob(os.path.join(directory, "*.csv"))

print(f"找到 {len(csv_files)} 个CSV文件")

# 2. 读取并拼接所有csv文件
all_dfs = []
for file in csv_files:
    df = pd.read_csv(file)
    all_dfs.append(df)
    print(f"已读取: {os.path.basename(file)}, 行数: {len(df)}")

# 3. 拼接所有数据框
merged_df = pd.concat(all_dfs, ignore_index=True)

print(f"\n拼接后的总行数: {len(merged_df)}")
print(f"列名: {list(merged_df.columns)}")

# 4. 保存拼接后的结果（可选）
output_path = "E:/数据备份/0526/new/split/ppi_protein.csv"
merged_df.to_csv(output_path, index=False)
print(f"\n已保存到: {output_path}")

# 查看前几行
print("\n前5行数据:")
print(merged_df.head())