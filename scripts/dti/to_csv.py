# 将 blast 结果转换成 csv 格式

import glob
import os
import pandas as pd

# ==================== 配置 ====================
input_path = "E:/data/dti_0929/blast/1e-5/*.tsv"
output_file = "E:/data/dti_0929/blast/1e-5/protein.csv"

# BLAST outfmt 6 默认 12 列表头
columns = [
    "qseqid", "sseqid", "pident", "length",
    "mismatch", "gapopen", "qstart", "qend",
    "sstart", "send", "evalue", "bitscore"
]

# ==================== 读取 tsv 文件 ====================
files = glob.glob(input_path)
if not files:
    raise FileNotFoundError(f"未找到匹配的文件: {input_path}")

print(f"共找到 {len(files)} 个 tsv 文件")

# 读取每个文件，跳过以 # 开头的注释行
dfs = []
for f in files:
    df = pd.read_csv(
        f,
        sep="\t",
        header=None,
        names=columns,
        comment="#",      # 跳过注释行
        dtype=str,        # 先按字符串读，避免混合类型警告
        engine="python"
    )
    df["source_file"] = os.path.basename(f)   # 记录来源文件（可选）
    dfs.append(df)
    print(f"  已读取 {os.path.basename(f)}: {len(df)} 行")

# ==================== 合并文件 ====================
merged = pd.concat(dfs, ignore_index=True)

# 数值列转回数值类型
for col in ["pident", "length", "mismatch", "gapopen",
            "qstart", "qend", "sstart", "send", "bitscore"]:
    merged[col] = pd.to_numeric(merged[col], errors="coerce")
merged["evalue"] = pd.to_numeric(merged["evalue"], errors="coerce")

print(f"合并后总行数: {len(merged)}")

# ==================== 导出 CSV ====================
merged.to_csv(output_file, index=False, encoding="utf-8-sig")
print(f"已导出: {output_file}")