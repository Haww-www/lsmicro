import pandas as pd

# ============ 1. 读数据 ============
blast = pd.read_csv("E:/data/dti_0929/blast/1e-5/protein_2.csv")
pairs = pd.read_csv("E:/data/dti_0929/blast/1e-5/known_pairs.csv")
# pairs: drug_id, tid, sseqid

print(f"BLAST 行数: {len(blast)}")
print(f"药靶对数: {len(pairs)}")

# ============ 2. sseqid → [drug] 映射 ============
pairs_uniq = pairs[["drug_id", "sseqid"]].drop_duplicates()
sseq2drugs = (pairs_uniq.groupby("sseqid")["drug_id"]
                        .apply(list).to_dict())
print(f"可映射 sseqid 数: {len(sseq2drugs)}")

# ============ 3. 只保留能映射的 BLAST 行 ============
blast = blast[blast["sseqid"].isin(sseq2drugs)].copy()
print(f"过滤后 BLAST 行数: {len(blast)}")

# ============ 4. 归一化权重（每个 query 的 bitscore 和为 1）============
blast["w"] = blast["bitscore"] / blast.groupby("qseqid")["bitscore"].transform("sum")

# ============ 5. 展开：每行 (qseqid, sseqid, w) → (qseqid, drug, w) ============
# 用 explode 把 sseqid 对应的多个 drug 摊开
blast["drug_id"] = blast["sseqid"].map(sseq2drugs)
exploded = blast[["qseqid", "drug_id", "w"]].explode("drug_id")
exploded = exploded.dropna(subset=["drug_id"])
print(f"展开后行数: {len(exploded)}")

# ============ 6. 按 (qseqid, drug_id) 聚合得分 ============
scores = (exploded.groupby(["qseqid", "drug_id"], as_index=False)["w"]
                   .sum()
                   .rename(columns={"w": "score"}))
print(f"聚合后行数: {len(scores)}")

# ============ 7. 每个 query 取 Top-K ============
TOPK = 10
scores = scores.sort_values(["qseqid", "score"], ascending=[True, False])
scores["rank"] = scores.groupby("qseqid").cumcount() + 1
topk = scores[scores["rank"] <= TOPK].copy()

print(f"Top-{TOPK} 行数: {len(topk)}")
print(f"有预测的 query 数: {topk['qseqid'].nunique()}")

# ============ 8. 导出 ============
topk[["qseqid", "rank", "drug_id", "score"]].to_csv(
    "E:/data/dti_0929/blast/1e-5/query_drug_predictions.csv",
    index=False, encoding="utf-8-sig"
)
print("已导出")