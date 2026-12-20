#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
批量处理 TSV 文件：
1. 筛选 evalue <= 阈值的行
2. 按 qseqid 分组，每组保留 evalue 最小的前 5 行（不足则全留）
3. 输出为同名 CSV 文件
"""

import pandas as pd
from pathlib import Path

# ======================== 用户配置区域 ========================
# 输入目录（存放 TSV 文件的文件夹路径）
INPUT_DIR = "E:/data/dti/nbi/nbi_result"

# 输出目录（筛选后 CSV 文件的保存路径）
OUTPUT_DIR = "E:/data/dti/nbi/nbi_clean"

# evalue 阈值（筛选 evalue <= 此值的行）
EVALUE_THRESHOLD = 20

# 分组列名（通常是 qseqid）
GROUP_COLUMN = "Drug"

# 排序/取值依据的列名（通常是 evalue）
VALUE_COLUMN = "Rank"

# 每组保留的最大行数
TOP_N = 20

# TSV 文件的后缀（支持 '.tsv', '.txt' 等）
FILE_SUFFIX = ".csv"

# CSV 输出编码
OUTPUT_ENCODING = "utf-8"

# 读取 TSV 时的编码
INPUT_ENCODING = "utf-8"

# 是否跳过出错文件
SKIP_ERRORS = True
# ==============================================================

def process_tsv_files():
    input_path = Path(INPUT_DIR)
    output_path = Path(OUTPUT_DIR)

    if not input_path.is_dir():
        print(f"错误：输入目录不存在 - {INPUT_DIR}")
        return

    output_path.mkdir(parents=True, exist_ok=True)

    tsv_files = list(input_path.glob(f"*{FILE_SUFFIX}"))
    if not tsv_files:
        print(f"警告：在 {INPUT_DIR} 中未找到任何 {FILE_SUFFIX} 文件")
        return

    print(f"找到 {len(tsv_files)} 个 TSV 文件，开始处理...")

    for tsv_file in tsv_files:
        try:
            df = pd.read_csv(tsv_file, sep=',', encoding=INPUT_ENCODING)

            # 检查必要列是否存在
            if GROUP_COLUMN not in df.columns:
                print(f"跳过 {tsv_file.name}：缺少分组列 '{GROUP_COLUMN}'")
                continue
            if VALUE_COLUMN not in df.columns:
                print(f"跳过 {tsv_file.name}：缺少值列 '{VALUE_COLUMN}'")
                continue

            # 转换 evalue 为数值
            df[VALUE_COLUMN] = pd.to_numeric(df[VALUE_COLUMN], errors='coerce')

            # 第一步：筛选 evalue <= 阈值的行
            filtered_df = df[df[VALUE_COLUMN] <= EVALUE_THRESHOLD].copy()

            # 第二步：按 qseqid 分组，每组内按 evalue 排序，取前 TOP_N 行
            # 方法：groupby 后应用 nsmallest（效率高，直接返回每组最小的 n 个）
            final_df = (
                filtered_df
                .groupby(GROUP_COLUMN, group_keys=False)
                .apply(lambda g: g.nsmallest(TOP_N, VALUE_COLUMN))
                .reset_index(drop=True)
            )

            # 保存结果
            output_file = output_path / f"{tsv_file.stem}.csv"
            final_df.to_csv(output_file, index=False, encoding=OUTPUT_ENCODING)

            print(f"已处理：{tsv_file.name} -> {output_file.name} "
                  f"(原始行数: {len(df)}, 筛选后: {len(filtered_df)}, 分组去重后: {len(final_df)})")

        except Exception as e:
            if SKIP_ERRORS:
                print(f"处理 {tsv_file.name} 时出错，已跳过：{e}")
            else:
                raise

    print("所有文件处理完毕！")

if __name__ == "__main__":
    process_tsv_files()