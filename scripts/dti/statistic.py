# 统计除了 ssqeid 和 qseqid 之外的所有数值

import pandas as pd

# ==================== 配置 ====================
input_file  = "E:/data/dti_0929/blast/1e-5/protein.csv"
output_file = "E:/data/dti_0929/blast/1e-5/blast_sta.txt"

# ==================== 读取 CSV ====================
df = pd.read_csv(input_file)

# 需要排除的非数值列
exclude_cols = {"qseqid", "sseqid"}

# 只保留数值列
num_cols = [
    c for c in df.columns
    if c not in exclude_cols and pd.api.types.is_numeric_dtype(df[c])
]

print(f"参与统计的列: {num_cols}")

# ==================== 统计 ====================
stats = df[num_cols].describe().T   # 转置，方便逐列查看
# describe() 默认包含: count, mean, std, min, 25%, 50%, 75%, max
# 再补充中位数（已有 50%）、总和等
stats["median"] = df[num_cols].median()
stats["sum"]    = df[num_cols].sum()
stats["range"]  = stats["max"] - stats["min"]

# 重命名列以便阅读
stats = stats.rename(columns={
    "count": "数量",
    "mean":  "均值",
    "std":   "标准差",
    "min":   "最小值",
    "25%":   "25分位",
    "50%":   "50分位",
    "75%":   "75分位",
    "max":   "最大值",
    "median":"中位数",
    "sum":   "总和",
    "range": "极差",
})

# ==================== 导出 ====================
with open(output_file, "w", encoding="utf-8") as f:
    f.write(f"输入文件: {input_file}\n")
    f.write(f"总记录数: {len(df)}\n")
    f.write(f"统计列: {', '.join(num_cols)}\n")
    f.write("=" * 80 + "\n\n")
    f.write(stats.to_string())
    f.write("\n")

# 顺便输出到控制台
print(f"总记录数: {len(df)}")
print(stats.to_string())
print(f"\n已保存: {output_file}")