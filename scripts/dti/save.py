import pandas as pd

input_file  = "E:/data/dti_0929/blast/1e-5/protein_1.csv"
output_file = "E:/data/dti_0929/blast/1e-5/protein_2.csv"

df = pd.read_csv(input_file)
print(f"原始记录数: {len(df)}")
print(f"原始唯一 qseqid: {df['qseqid'].nunique()}")

def keep_by_pident(g):
    g = g.sort_values("bitscore", ascending=False)
    top_pident = g["pident"].max()
    if top_pident >= 95:
        return g[g["pident"] >= 90]
    elif top_pident >= 70:
        return g[g["pident"] >= 60]
    else:
        return g.head(3)

# ★ 关键：用 concat + 列表推导，避免 apply 丢列
df_layered = pd.concat(
    [keep_by_pident(g) for _, g in df.groupby("qseqid")],
    ignore_index=True
)

print(f"\n分层保留后记录数: {len(df_layered)}")
print(f"分层保留后唯一 qseqid: {df_layered['qseqid'].nunique()}")
print(f"保留率: {len(df_layered)/len(df):.1%}")

counts = df_layered["qseqid"].value_counts()
print(f"\n每 query 命中数分布:")
for q in [0.5, 0.75, 0.90, 0.95, 0.99]:
    print(f"  {q:.0%}: {counts.quantile(q):.0f}")
print(f"  最大值: {counts.max()}")

df_layered.to_csv(output_file, index=False, encoding="utf-8-sig")
print(f"\n已导出: {output_file}")