#!/usr/bin/env python3
"""
从 country.csv 中筛选出质控通过的 accession 对应的行，输出新 CSV

逻辑：
  1. 读 trace_candidates_pass_s05.csv，取唯一 assembly_accession
  2. 读 country.csv，按 accession 列筛选匹配行
  3. 可选：只保留 COUNTRY_KEEP_COLS 指定的列
  4. 输出 annotation_country_s08.csv
  5. 打印匹配统计、未匹配清单
"""

# ==================== 用户配置区 ====================
PASS_CSV    = r"E:\data\mst\06_single_mst\trace_candidates_pass_s05.csv"
COUNTRY_CSV = r"E:\data\mst\03_raw_data\country.csv"
OUTPUT_CSV  = r"E:\data\mst\04_interim\annotation_country_s08.csv"

# 两个文件里 accession 的列名
PASS_ACC_COL    = "assembly_accession"
COUNTRY_ACC_COL = "assembly_accession"   # country.csv 里若不是这个名字，改这里

# country.csv 要保留的列；None = 保留全部列
# 例如：["assembly_accession", "organism_name", "country", "year"]
COUNTRY_KEEP_COLS = None

# 是否保留 country.csv 中匹配行的原始顺序
KEEP_COUNTRY_ORDER = True

# 是否输出去重后的 accession 表（方便核对）
WRITE_UNIQUE_ACC = False
UNIQUE_ACC_CSV   = r"E:\data\mst\04_interim\annotation_country_s08_pass_acc.csv"
# ====================================================

import sys
from pathlib import Path
import pandas as pd

NA_LIKE = {"", "na", "nan", "none", "null", "-", "nat"}


def clean_acc(x):
    """标准化 accession：去空格、去引号、保留原样（大小写不动）"""
    if pd.isna(x):
        return ""
    s = str(x).strip().strip('"').strip("'")
    if s.lower() in NA_LIKE:
        return ""
    return s


def main():
    # ---------- 1. 读 pass 表 ----------
    print("=" * 60)
    print(f"[read] {PASS_CSV}")
    if not Path(PASS_CSV).exists():
        sys.exit(f"[error] 文件不存在: {PASS_CSV}")
    pass_df = pd.read_csv(PASS_CSV, dtype=str, keep_default_na=False)
    print(f"[pass] {len(pass_df)} 行, {len(pass_df.columns)} 列")

    if PASS_ACC_COL not in pass_df.columns:
        sys.exit(f"[error] pass 表缺少列: {PASS_ACC_COL}，当前列: {list(pass_df.columns)}")

    pass_accs_all = pass_df[PASS_ACC_COL].apply(clean_acc).tolist()
    pass_accs = [a for a in pass_accs_all if a]
    pass_accs_unique = list(dict.fromkeys(pass_accs))  # 去重保序
    pass_set = set(pass_accs_unique)

    print(f"[pass] accession 总数 {len(pass_accs)}，唯一 {len(pass_accs_unique)}")

    if not pass_set:
        sys.exit("[error] pass 表里没有有效 accession")

    # ---------- 2. 读 country 表 ----------
    print(f"\n[read] {COUNTRY_CSV}")
    if not Path(COUNTRY_CSV).exists():
        sys.exit(f"[error] 文件不存在: {COUNTRY_CSV}")
    country_df = pd.read_csv(COUNTRY_CSV, dtype=str, keep_default_na=False)
    print(f"[country] {len(country_df)} 行, {len(country_df.columns)} 列")
    print(f"[country] 列: {list(country_df.columns)}")

    if COUNTRY_ACC_COL not in country_df.columns:
        sys.exit(f"[error] country 表缺少列: {COUNTRY_ACC_COL}，当前列: {list(country_df.columns)}")

    # ---------- 3. 筛选 ----------
    country_df["__acc_clean"] = country_df[COUNTRY_ACC_COL].apply(clean_acc)
    mask = country_df["__acc_clean"].isin(pass_set)
    filtered = country_df[mask].copy()

    print(f"\n[filter] 匹配行数: {len(filtered)}")
    print(f"[filter] country 表中唯一匹配 accession: {filtered['__acc_clean'].nunique()}")

    # ---------- 4. 可选保留列 ----------
    if COUNTRY_KEEP_COLS is not None:
        missing = [c for c in COUNTRY_KEEP_COLS if c not in filtered.columns]
        if missing:
            print(f"[warn] 以下保留列不存在，已忽略: {missing}")
        keep = [c for c in COUNTRY_KEEP_COLS if c in filtered.columns]
        filtered = filtered[keep + ["__acc_clean"]]
        print(f"[cols] 只保留 {len(keep)} 列: {keep}")

    # ---------- 5. 清理辅助列 ----------
    if "__acc_clean" in filtered.columns and COUNTRY_ACC_COL != "__acc_clean":
        filtered = filtered.drop(columns=["__acc_clean"])

    if not KEEP_COUNTRY_ORDER:
        filtered = filtered.sort_values(COUNTRY_ACC_COL).reset_index(drop=True)

    # ---------- 6. 保存 ----------
    Path(OUTPUT_CSV).parent.mkdir(parents=True, exist_ok=True)
    filtered.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    print(f"\n[done] 输出 -> {OUTPUT_CSV}")
    print(f"[done] 行数 {len(filtered)}, 列数 {len(filtered.columns)}")

    # ---------- 7. 未匹配清单 ----------
    country_accs = set(country_df["__acc_clean"]) - {""}
    unmatched = sorted(pass_set - country_accs)
    if unmatched:
        print(f"\n[warn] {len(unmatched)} 个 pass accession 在 country.csv 中未找到:")
        for a in unmatched[:30]:
            print(f"  {a}")
        if len(unmatched) > 30:
            print(f"  ... 还有 {len(unmatched)-30} 个")

        unmatched_csv = Path(OUTPUT_CSV).with_name(
            Path(OUTPUT_CSV).stem + "_unmatched.csv"
        )
        pd.DataFrame({"assembly_accession": unmatched}).to_csv(
            unmatched_csv, index=False, encoding="utf-8-sig"
        )
        print(f"[done] 未匹配清单 -> {unmatched_csv}")
    else:
        print("\n[ok] 所有 pass accession 都在 country.csv 中找到")

    # ---------- 8. 可选：输出去重 accession 表 ----------
    if WRITE_UNIQUE_ACC:
        pd.DataFrame({"assembly_accession": pass_accs_unique}).to_csv(
            UNIQUE_ACC_CSV, index=False, encoding="utf-8-sig"
        )
        print(f"[done] 唯一 accession 表 -> {UNIQUE_ACC_CSV}")

    # ---------- 9. 预览 ----------
    print("\n[preview] 前 5 行:")
    print(filtered.head(5).to_string(index=False))


if __name__ == "__main__":
    main()