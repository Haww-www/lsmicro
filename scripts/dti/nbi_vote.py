import pandas as pd
import numpy as np
import os

# ================== 配置 ==================
MAPPING_FILE = "E:/data/dti_0929/nbi/blast_chembl_id.csv"
NBI_FILE     = "E:/data/dti_0929/nbi/merged_predictions.csv"
BLAST_FILE   = "E:/data/dti_0929/blast/1e-5/protein_2.csv"
OUTPUT_FILE  = "E:/data/dti_0929/nbi/final_query_drug.csv"

# 各文件的列名
MAPPING_SSEQID = "sseqid"       # blast_chembl_id.csv 里的 sseqid
MAPPING_TARGET = "target_id"    # blast_chembl_id.csv 里的 target_id

NBI_DRUG   = "Drug"             # merged_predictions.csv 里的 drug 列
NBI_TARGET = "Target"           # merged_predictions.csv 里的 target 列
NBI_SCORE  = "Score"            # merged_predictions.csv 里的 score 列

BLAST_QUERY  = "qseqid"
BLAST_SSEQID = "sseqid"
BLAST_BIT    = "bitscore"

TOP_K_PER_QUERY = 20
CHUNK_SIZE      = 200_000

# ================== Step 1: 加载映射表 ==================
print("[1/4] 加载 sseqid → target 映射...")
mapping = pd.read_csv(MAPPING_FILE, usecols=[MAPPING_SSEQID, MAPPING_TARGET])
mapping = mapping.dropna().drop_duplicates()
print(f"  映射表: {len(mapping)} 行")
print(f"  唯一 sseqid: {mapping[MAPPING_SSEQID].nunique()}")
print(f"  唯一 target: {mapping[MAPPING_TARGET].nunique()}")

# 注意：一个 sseqid 可能对应多个 target
sseq2targets = (
    mapping.groupby(MAPPING_SSEQID)[MAPPING_TARGET]
           .apply(list).to_dict()
)

# ================== Step 2: 加载 NBI 结果 ==================
print("\n[2/4] 加载 NBI 预测...")
nbi = pd.read_csv(NBI_FILE, usecols=[NBI_DRUG, NBI_TARGET, NBI_SCORE])
nbi = nbi.dropna().drop_duplicates()
print(f"  NBI 行数: {len(nbi)}")
print(f"  唯一 target: {nbi[NBI_TARGET].nunique()}")
print(f"  唯一 drug: {nbi[NBI_DRUG].nunique()}")

# 建 target → [(drug, score), ...] 映射
target2drugs = (
    nbi.groupby(NBI_TARGET)[[NBI_DRUG, NBI_SCORE]]
       .apply(lambda g: list(zip(g[NBI_DRUG], g[NBI_SCORE])))
       .to_dict()
)
print(f"  可映射 target 数: {len(target2drugs)}")

# ================== Step 3: 流式处理 BLAST ==================
print("\n[3/4] 处理 BLAST 并累加...")

def process_chunk(chunk):
    """每个 chunk: qseqid, sseqid, bitscore → qseqid, drug, score"""
    chunk = chunk[[BLAST_QUERY, BLAST_SSEQID, BLAST_BIT]].dropna()

    # ① sseqid → [target, ...]（可能多个）
    chunk["targets"] = chunk[BLAST_SSEQID].map(sseq2targets)
    chunk = chunk.dropna(subset=["targets"])
    chunk = chunk.explode("targets")        # 一个 sseqid 展开成多行

    # ② target → [(drug, score), ...]
    chunk["drug_scores"] = chunk["targets"].map(target2drugs)
    chunk = chunk.dropna(subset=["drug_scores"])
    chunk = chunk.explode("drug_scores")     # 一个 target 展开成多个药

    # ③ 拆出 drug 和 nbi_score
    chunk["drug"]  = chunk["drug_scores"].apply(lambda x: x[0])
    chunk["nbi_s"] = chunk["drug_scores"].apply(lambda x: x[1])

    # ④ 权重 = bitscore × nbi_score
    chunk["weight"] = chunk[BLAST_BIT].astype(float) * chunk["nbi_s"].astype(float)

    # ⑤ 按 (qseqid, drug) 聚合
    grouped = chunk.groupby([BLAST_QUERY, "drug"], as_index=False)["weight"].sum()
    grouped = grouped.rename(columns={BLAST_QUERY: "qseqid", "weight": "score"})
    return grouped

buffer = []
total_chunks = 0
for chunk in pd.read_csv(BLAST_FILE, chunksize=CHUNK_SIZE,
                          usecols=[BLAST_QUERY, BLAST_SSEQID, BLAST_BIT]):
    total_chunks += 1
    result = process_chunk(chunk)
    if len(result) > 0:
        buffer.append(result)
    if total_chunks % 5 == 0:
        print(f"  已处理 {total_chunks} 个 chunk")

print(f"  合并 {len(buffer)} 个中间结果...")
all_scores = pd.concat(buffer, ignore_index=True)
print(f"  合并前: {len(all_scores):,} 行")

# 跨 chunk 再聚合一次
final = all_scores.groupby(["qseqid", "drug"], as_index=False)["score"].sum()
print(f"  聚合后: {len(final):,} 行")

# ================== Step 4: Top-K ==================
print(f"\n[4/4] 每个 query 取 Top-{TOP_K_PER_QUERY}...")
final = final.sort_values(["qseqid", "score"], ascending=[True, False])
final["rank"] = final.groupby("qseqid").cumcount() + 1
final = final[final["rank"] <= TOP_K_PER_QUERY].copy()

# 归一化分数（每个 query 的 Top-1 分数 = 1）
max_score = final.groupby("qseqid")["score"].transform("max")
final["score_norm"] = final["score"] / max_score

# ================== 导出 ==================
final[["qseqid", "rank", "drug", "score", "score_norm"]].to_csv(
    OUTPUT_FILE, index=False, encoding="utf-8-sig"
)

print(f"\n✅ 完成")
print(f"  总预测数:   {len(final):,}")
print(f"  唯一 query: {final['qseqid'].nunique():,}")
print(f"  唯一 drug:  {final['drug'].nunique():,}")
print(f"  输出文件:   {OUTPUT_FILE}")