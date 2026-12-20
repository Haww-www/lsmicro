#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
清理 final_table 下所有 CSV 的 source_file 列：去掉文件扩展名
并新增 source 列：文件名含 blastp -> blastp；含 blastn -> blastn
输入目录: E:\data\zoonosis\final_table
输出目录: E:\data\zoonosis\final_table_clean
"""

import os
import glob
import pandas as pd

# ============ 配置 ============
INPUT_DIR  = r"E:\data\zoonosis\final_table"
OUTPUT_DIR = r"E:\data\zoonosis\final_table"

COL = "source_file"
SRC_COL = "source"


def detect_source(filename: str):
    """根据文件名判断来源：blastp / blastn / None"""
    lower = filename.lower()
    if "prot" in lower:
        return "blastp"
    if "nt" in lower:
        return "blastn"
    return None


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    files = sorted(glob.glob(os.path.join(INPUT_DIR, "*.csv")))
    if not files:
        print(f"[警告] 未找到 CSV 文件: {INPUT_DIR}")
        return

    print(f"[信息] 找到 {len(files)} 个 CSV 文件")

    for i, f in enumerate(files, 1):
        name = os.path.basename(f)
        try:
            df = pd.read_csv(f, dtype=str, keep_default_na=False)
        except Exception as e:
            print(f"  [{i}/{len(files)}] [错误] 读取失败 {name}: {e}")
            continue

        if COL not in df.columns:
            print(f"  [{i}/{len(files)}] [跳过] {name}: 没有 '{COL}' 列")
            continue

        # 去掉扩展名：GCA_003427255.1.tsv -> GCA_003427255.1
        # 只对最后一层后缀处理（避免 .fna.gz 被误删成 .fna）
        df[COL] = (
            df[COL]
            .astype(str)
            .str.replace(r"\.[^.]+$", "", regex=True)
        )

        # 新增 source 列
        src = detect_source(name)
        if src is None:
            print(f"  [{i}/{len(files)}] [警告] {name}: 文件名中未包含 blastp/blastn，source 留空")
            df[SRC_COL] = ""
        else:
            df[SRC_COL] = src

        out_path = os.path.join(OUTPUT_DIR, name)
        df.to_csv(out_path, index=False, encoding="utf-8-sig")
        print(f"  [{i}/{len(files)}] 已处理: {name}  ({len(df)} 行, source={src or '空'})")

    print(f"\n[完成] 输出目录: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()