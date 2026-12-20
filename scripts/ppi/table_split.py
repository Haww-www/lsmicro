#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
从 CSV 文件中提取指定的列（字段），并对提取后的数据去除完全重复的行（基于所有保留列）。
结果保存为新文件。
"""

import pandas as pd
from pathlib import Path

# ======================== 用户配置区域（请按需修改） ========================
# 需要提取的列名（只保留这些字段）
TARGET_COLUMNS = [
    "Protein Name",'Epitope ID','Taxon ID'
]

# 输入 CSV 文件路径（支持相对路径或绝对路径）
INPUT_CSV_PATH = "E:/数据备份/0526/new/epitope_0526.csv"

# 输出提取结果的 CSV 文件路径（留空则自动生成：输入文件名_extracted_dedup.csv）
OUTPUT_CSV_PATH = "E:/数据备份/0526/new/split/epitope_protein.csv"

# CSV 文件编码（如 utf-8, gbk 等）
ENCODING = "utf-8"

# 读取 CSV 时是否自动去除字符串字段首尾空格
STRIP_WHITESPACE = True

# 去重时保留哪一行：'first'（保留第一次出现），'last'（保留最后一次出现）
KEEP_DUPLICATE = "first"
# ===========================================================================

def generate_output_path(input_path):
    """自动生成输出文件名：原文件名_extracted_dedup.csv"""
    p = Path(input_path)
    return p.parent / f"{p.stem}_extracted_dedup{p.suffix}"

def main():
    input_path = Path(INPUT_CSV_PATH)
    if not input_path.is_file():
        print(f"错误：找不到输入文件 - {input_path}")
        return

    # 确定输出路径
    output_path = Path(OUTPUT_CSV_PATH) if OUTPUT_CSV_PATH.strip() else generate_output_path(input_path)

    try:
        # 读取 CSV 文件
        df = pd.read_csv(input_path, encoding=ENCODING)

        # 可选的：去除字符串列的前后空格
        if STRIP_WHITESPACE:
            string_cols = df.select_dtypes(include=['object']).columns
            df[string_cols] = df[string_cols].apply(lambda x: x.str.strip() if x.dtype == 'object' else x)

        # 检查需要提取的列是否都存在
        existing_cols = set(df.columns)
        valid_cols = [col for col in TARGET_COLUMNS if col in existing_cols]
        invalid_cols = [col for col in TARGET_COLUMNS if col not in existing_cols]

        if invalid_cols:
            print(f"警告：以下列在 CSV 中不存在，将被忽略：{invalid_cols}")
        if not valid_cols:
            print("错误：没有有效的列可提取，程序退出。")
            return

        # 提取子表（只保留需要的列）
        extracted_df = df[valid_cols].copy()

        original_rows = len(extracted_df)
        print(f"提取后数据行数：{original_rows}，列数：{len(valid_cols)}")

        # 去除完全重复的行（基于所有保留列）
        deduped_df = extracted_df.drop_duplicates(keep=KEEP_DUPLICATE)
        deduped_rows = len(deduped_df)
        removed_duplicates = original_rows - deduped_rows

        if removed_duplicates > 0:
            print(f"发现并移除了 {removed_duplicates} 行完全重复的数据（保留 {KEEP_DUPLICATE} 出现）。")
            print(f"去重后数据行数：{deduped_rows}")
        else:
            print("未发现完全重复的行。")

        # 保存结果到 CSV
        deduped_df.to_csv(output_path, index=False, encoding=ENCODING)
        print(f"结果已保存至：{output_path}")

    except Exception as e:
        print(f"处理失败：{e}")

if __name__ == "__main__":
    main()