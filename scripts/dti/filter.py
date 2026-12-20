# 根据条件筛选数据

import pandas as pd

# ==================== 配置 ====================
input_file  = "E:/data/dti_0929/blast/1e-5/protein.csv"
output_file = "E:/data/dti_0929/blast/1e-5/protein_1.csv"

# ==================== 筛选条件（按需修改）====================
MIN_PIDENT   = 30
MIN_LENGTH   = None
MAX_EVALUE   = None
MIN_BITSCORE = 100
MAX_GAPOPEN   = None       # 最大 gap 开放数
# 如果某项不想限制，设为 None

# ==================== 读取 ====================
df = pd.read_csv(input_file)
print(f"原始记录数: {len(df)}")

# ==================== 筛选 ====================
mask = pd.Series(True, index=df.index)

if MIN_PIDENT is not None:
    mask &= df["pident"] >= MIN_PIDENT
if MIN_LENGTH is not None:
    mask &= df["length"] >= MIN_LENGTH
if MAX_EVALUE is not None:
    mask &= df["evalue"] <= MAX_EVALUE
if MIN_BITSCORE is not None:
    mask &= df["bitscore"] >= MIN_BITSCORE
if MAX_GAPOPEN is not None:
    mask &= df["gapopen"] <= MAX_GAPOPEN

filtered = df[mask].copy()
print(f"筛选后记录数: {len(filtered)}")

# ==================== 导出 ====================
filtered.to_csv(output_file, index=False, encoding="utf-8-sig")
print(f"已导出: {output_file}")