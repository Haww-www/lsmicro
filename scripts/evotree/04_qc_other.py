#!/usr/bin/env python3
"""
对 genomeq_other_s03.csv 做质控（支持多物种）

基因组大小质控：
  - 绝对兜底范围：抓单位错/污染/严重缺失
  - 按物种（organism_name）相对质控：组内中位数/IQR，避免用单一物种的标准卡所有物种
"""

# ==================== 文件变量 ====================
INPUT_CSV   = r"E:\data\mst\04_interim\genomeq_other_s03.csv"
OUTPUT_PASS = r"E:\data\mst\04_interim\genomeq_other_pass_s04.csv"
OUTPUT_FAIL = r"E:\data\mst\04_interim\genomeq_other_fail_s04.csv"
# ====================================================

# ==================== 质控条件 ====================
ALLOWED_ASSEMBLY_LEVELS   = ["Complete Genome", "Chromosome", "Scaffold"]

ABS_MIN_GENOME_SIZE       = 100_000
ABS_MAX_GENOME_SIZE       = 20_000_000

GROUP_COL                 = "organism_name"
MIN_GROUP_SIZE            = 3
MAX_REL_DEVIATION         = 0.5
USE_IQR_RULE              = True
IQR_K                     = 3.0

MAX_CONTIG_COUNT          = 500
MIN_CONTIG_N50            = 20_000
MAX_GAP_RATIO             = 0.10

MIN_COMPLETENESS          = None
MAX_CONTAMINATION         = None

MISSING_AS_FAIL           = True
# ====================================================

import math
from collections import Counter
from pathlib import Path
import pandas as pd

NA_LIKE = {"", "na", "nan", "none", "null", "-", "nat"}


def to_num(x):
    if x is None:
        return None
    s = str(x).strip()
    if s.lower() in NA_LIKE:
        return None
    try:
        v = float(s)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    except Exception:
        return None


def compute_size_bounds(df, group_col, abs_min, abs_max,
                        min_group_size, max_rel_dev, use_iqr, iqr_k):
    bounds = {}
    if group_col not in df.columns or "genome_size_ungapped" not in df.columns:
        return bounds

    sizes = df["genome_size_ungapped"].apply(to_num)
    tmp = pd.DataFrame({"group": df[group_col].astype(str).str.strip(), "size": sizes})

    print("\n[group] 按物种计算大小范围：")
    for g, sub in tmp.groupby("group"):
        vals = sub["size"].dropna()
        if len(vals) < min_group_size:
            print(f"  {g}: n={len(vals)} < {min_group_size}，跳过相对判断")
            continue
        med = vals.median()
        q1, q3 = vals.quantile(0.25), vals.quantile(0.75)
        iqr = q3 - q1

        if use_iqr and iqr > 0:
            lower = q1 - iqr_k * iqr
            upper = q3 + iqr_k * iqr
            method = f"IQR(k={iqr_k})"
        else:
            lower = med * (1 - max_rel_dev)
            upper = med * (1 + max_rel_dev)
            method = f"median±{max_rel_dev*100:.0f}%"

        lower = max(lower, abs_min)
        upper = min(upper, abs_max)
        bounds[g] = (lower, upper, method, len(vals))
        print(f"  {g}: n={len(vals)}, median={med:.0f}, range=[{lower:.0f}, {upper:.0f}] ({method})")

    return bounds


def check_row(row, cols, has_gap_inputs, size_bounds):
    reasons = []

    # assembly_level
    if ALLOWED_ASSEMBLY_LEVELS is not None and "assembly_level" in cols:
        val = str(row.get("assembly_level", "")).strip()
        if val not in ALLOWED_ASSEMBLY_LEVELS:
            reasons.append(f"assembly_level='{val}' 不在允许列表")

    # genome_size_ungapped：绝对 + 相对
    if "genome_size_ungapped" in cols and (ABS_MIN_GENOME_SIZE is not None or ABS_MAX_GENOME_SIZE is not None
                                          or size_bounds):
        v = to_num(row.get("genome_size_ungapped"))
        if v is None:
            if MISSING_AS_FAIL:
                reasons.append("genome_size_ungapped 缺失")
        else:
            if ABS_MIN_GENOME_SIZE is not None and v < ABS_MIN_GENOME_SIZE:
                reasons.append(f"genome_size_ungapped {v:.0f} < 绝对下限 {ABS_MIN_GENOME_SIZE}")
            if ABS_MAX_GENOME_SIZE is not None and v > ABS_MAX_GENOME_SIZE:
                reasons.append(f"genome_size_ungapped {v:.0f} > 绝对上限 {ABS_MAX_GENOME_SIZE}")

            g = str(row.get(GROUP_COL, "")).strip()
            if g in size_bounds:
                lower, upper, method, n = size_bounds[g]
                if not (lower <= v <= upper):
                    reasons.append(
                        f"genome_size_ungapped {v:.0f} 超出物种 '{g}' 范围 "
                        f"[{lower:.0f}, {upper:.0f}] ({method}, n={n})"
                    )

    # contig_count
    if MAX_CONTIG_COUNT is not None and "contig_count" in cols:
        v = to_num(row.get("contig_count"))
        if v is None:
            if MISSING_AS_FAIL:
                reasons.append("contig_count 缺失")
        elif v > MAX_CONTIG_COUNT:
            reasons.append(f"contig_count {v:.0f} > {MAX_CONTIG_COUNT}")

    # contig_n50
    if MIN_CONTIG_N50 is not None and "contig_n50" in cols:
        v = to_num(row.get("contig_n50"))
        if v is None:
            if MISSING_AS_FAIL:
                reasons.append("contig_n50 缺失")
        elif v < MIN_CONTIG_N50:
            reasons.append(f"contig_n50 {v:.0f} < {MIN_CONTIG_N50}")

    # gap ratio
    if MAX_GAP_RATIO is not None and has_gap_inputs:
        gs = to_num(row.get("genome_size"))
        gu = to_num(row.get("genome_size_ungapped"))
        if gs is None or gu is None or gs <= 0:
            if MISSING_AS_FAIL:
                reasons.append("genome_size/genome_size_ungapped 缺失，无法算 gap 比例")
        else:
            gap = (gs - gu) / gs
            if gap > MAX_GAP_RATIO:
                reasons.append(f"gap_ratio {gap:.3f} > {MAX_GAP_RATIO}")

    # completeness / contamination
    if MIN_COMPLETENESS is not None and "Completeness" in cols:
        v = to_num(row.get("Completeness"))
        if v is None:
            if MISSING_AS_FAIL:
                reasons.append("Completeness 缺失")
        elif v < MIN_COMPLETENESS:
            reasons.append(f"Completeness {v:.1f} < {MIN_COMPLETENESS}")

    if MAX_CONTAMINATION is not None and "Contamination" in cols:
        v = to_num(row.get("Contamination"))
        if v is None:
            if MISSING_AS_FAIL:
                reasons.append("Contamination 缺失")
        elif v > MAX_CONTAMINATION:
            reasons.append(f"Contamination {v:.1f} > {MAX_CONTAMINATION}")

    return reasons


def main():
    df = pd.read_csv(INPUT_CSV, dtype=str, keep_default_na=False)
    cols = set(df.columns)

    print("=" * 60)
    print(f"[input] {INPUT_CSV}")
    print(f"[input] 行数 {len(df)}, 列数 {len(df.columns)}")

    # 先看物种分布
    if GROUP_COL in cols:
        print(f"\n[info] {GROUP_COL} 分布（前 20）:")
        print(df[GROUP_COL].value_counts().head(20).to_string())

    has_gap_inputs = ("genome_size" in cols) and ("genome_size_ungapped" in cols)

    # 计算每个物种的大小范围
    size_bounds = compute_size_bounds(
        df, GROUP_COL,
        ABS_MIN_GENOME_SIZE, ABS_MAX_GENOME_SIZE,
        MIN_GROUP_SIZE, MAX_REL_DEVIATION,
        USE_IQR_RULE, IQR_K,
    )

    # 逐行质控
    all_reasons = [check_row(row, cols, has_gap_inputs, size_bounds) for _, row in df.iterrows()]
    df["qc_fail_reasons"] = ["; ".join(r) if r else "" for r in all_reasons]

    mask_pass = df["qc_fail_reasons"] == ""
    pass_df = df[mask_pass].copy()
    fail_df = df[~mask_pass].copy()

    print("\n" + "=" * 60)
    print(f"[result] 总行数 {len(df)}")
    print(f"[result] 通过 {len(pass_df)} 行")
    print(f"[result] 未通过 {len(fail_df)} 行")

    if len(fail_df) > 0:
        print("\n[stats] 失败原因统计：")
        counter = Counter()
        for r in fail_df["qc_fail_reasons"]:
            for reason in str(r).split("; "):
                if reason:
                    counter[reason] += 1
        for reason, cnt in counter.most_common(30):
            print(f"  {cnt:>5}  {reason}")

    Path(OUTPUT_PASS).parent.mkdir(parents=True, exist_ok=True)
    pass_df.drop(columns=["qc_fail_reasons"]).to_csv(OUTPUT_PASS, index=False, encoding="utf-8-sig")
    fail_df.to_csv(OUTPUT_FAIL, index=False, encoding="utf-8-sig")

    print(f"\n[done] 通过表 -> {OUTPUT_PASS}  ({len(pass_df)} 行)")
    print(f"[done] 失败表 -> {OUTPUT_FAIL}  ({len(fail_df)} 行, 含 qc_fail_reasons)")


if __name__ == "__main__":
    main()