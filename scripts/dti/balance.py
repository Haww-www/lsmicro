# 检查数据平衡性

import pandas as pd

df = pd.read_csv("E:/data/dti_0929/blast/1e-5/protein_2.csv")

counts = df["qseqid"].value_counts()
print("唯一 qseqid 数:", len(counts))
print(counts.describe())
print("\nTop 10 出现最多的 qseqid:")
print(counts.head(10))
print("\n分布分位数:")
for q in [0.5, 0.75, 0.9, 0.95, 0.99, 1.0]:
    print(f"  {q:.0%} 分位: {counts.quantile(q):.0f} 条")

# 看一个匹配数最多的 qseqid
q = 211
sub = df[df["qseqid"] == q]
print("行数:", len(sub))
print("唯一 sseqid:", sub["sseqid"].nunique())
print("重复 sseqid 数:", len(sub) - sub["sseqid"].nunique())
print(sub[["qseqid", "sseqid", "pident", "bitscore"]].head(10))