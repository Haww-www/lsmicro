#!/usr/bin/env python3
"""
读取 genomeq_clean_s02.csv，按 refseq_category 拆成两张表：
  - 参考基因组：refseq_category == 'reference genome'
  - 其他基因组：其余（'na'、空、nan 等）

不依赖 is_reference 列。
"""

# ==================== 用户配置区 ====================
INPUT_CSV         = r"E:\data\mst\04_interim\genomeq_clean_s02.csv"
OUTPUT_REFERENCE  = r"E:\data\mst\04_interim\genomeq_reference_s03.csv"
OUTPUT_OTHER      = r"E:\data\mst\04_interim\genomeq_other_s03.csv"
# ====================================================

import sys
import pandas as pd
from pathlib import Path

REF_CATEGORIES = {"reference genome", "representative genome"}


def main():
    print("=" * 60)
    print(f"[input] {INPUT_CSV}")
    inp = pd.read_csv(INPUT_CSV, dtype=str, keep_default_na=False)
    print(f"[input] 行数 {len(inp)}, 列数 {len(inp.columns)}")

    if "refseq_category" not in inp.columns:
        sys.exit("[error] 缺少 refseq_category 列，无法拆分")

    # ---------- 查看取值分布 ----------
    print("\n[info] refseq_category 取值分布:")
    print(inp["refseq_category"].value_counts(dropna=False).to_string())

    # ---------- 按 refseq_category 判断 ----------
    cat = inp["refseq_category"].astype(str).str.strip().str.lower()
    mask = cat.isin(REF_CATEGORIES)

    ref_df = inp[mask].copy()
    other_df = inp[~mask].copy()

    # ---------- 打印拆分结果 ----------
    print("\n" + "=" * 60)
    print(f"[split] 参考基因组: {len(ref_df)} 行")
    print(f"[split] 其他基因组: {len(other_df)} 行")
    print(f"[split] 合计: {len(ref_df) + len(other_df)} 行（原 {len(inp)} 行）")

    # ---------- 保存 ----------
    for df, out_path, label in [
        (ref_df, OUTPUT_REFERENCE, "参考基因组"),
        (other_df, OUTPUT_OTHER, "其他基因组"),
    ]:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(out_path, index=False, encoding="utf-8-sig")
        print(f"\n[done] {label} -> {out_path}")
        print(f"       行数 {len(df)}, 列数 {len(df.columns)}")

    # ---------- 预览 ----------
    print("\n" + "=" * 60)
    show_cols = [c for c in ["id", "assembly_accession", "strain_name", "refseq_category"] if c in inp.columns]

    print("[preview] 参考基因组前 5 行:")
    print(ref_df[show_cols].head(5).to_string(index=False) if show_cols else ref_df.head(5).to_string(index=False))

    print("\n[preview] 其他基因组前 5 行:")
    print(other_df[show_cols].head(5).to_string(index=False) if show_cols else other_df.head(5).to_string(index=False))

    # ---------- 其他基因组的 refseq_category 分布 ----------
    print("\n[info] 其他基因组中 refseq_category 分布:")
    print(other_df["refseq_category"].value_counts(dropna=False).to_string())


if __name__ == "__main__":
    main()