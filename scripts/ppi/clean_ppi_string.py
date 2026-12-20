#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import pandas as pd
import re
from pathlib import Path

# ==================== 配置区域 ====================

INPUT_DIR = "./data/raw/ppi"                 # 原始 CSV 文件所在目录
OUTPUT_DIR = "./data/clean/ppi"          # 处理后 CSV 文件保存目录
FILE_PATTERN = r"^ppi_\d_batch_\d+\.csv$"             # 匹配原始文件名，如 ppi_1.csv, ppi_12.csv
OUTPUT_NAME_TEMPLATE = "{index}.csv"         # 输出文件名模板，{index} 从 1 开始
CSV_ENCODING = 'utf-8'                       # CSV 文件编码
CSV_READ_KWARGS = {}                         # 读取 CSV 时的额外参数（如低内存、类型等）

# ==================== 获取匹配的文件（按数字排序） ====================

def get_matching_files(input_dir: Path, pattern: str):
    """返回按文件名中数字排序的 CSV 文件列表"""
    files = []
    for file_path in input_dir.glob("*.csv"):
        if re.match(pattern, file_path.name):
            num_match = re.search(r"\d+", file_path.stem)
            if num_match:
                num = int(num_match.group())
                files.append((num, file_path))
    files.sort(key=lambda x: x[0])
    return [file_path for _, file_path in files]

# ==================== 主函数 ====================

def main():
    # 创建输出目录
    input_dir = Path(INPUT_DIR)
    output_dir = Path(OUTPUT_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)

    if not input_dir.exists():
        print(f"错误：输入目录不存在 - {input_dir}")
        return

    # 获取需要处理的 CSV 文件（按原数字升序）
    csv_files = get_matching_files(input_dir, FILE_PATTERN)
    print(f"找到 {len(csv_files)} 个匹配的文件: {[f.name for f in csv_files]}")

    if not csv_files:
        print("没有匹配的文件，请检查 FILE_PATTERN 和目录路径。")
        return

    next_id = 1        # 全局 id 起始值
    out_index = 1      # 输出文件编号（从 1 开始）

    for csv_path in csv_files:
        print(f"\n处理文件: {csv_path.name}")
        # 读取 CSV
        df = pd.read_csv(csv_path, encoding=CSV_ENCODING, **CSV_READ_KWARGS)
        row_count = len(df)
        print(f"  行数: {row_count}")

        # 分配全局 ID（覆盖原有 id 列，若存在）
        df['id'] = range(next_id, next_id + row_count)
        next_id += row_count

        # 将 id 列移到第一列
        cols = ['id'] + [c for c in df.columns if c != 'id']
        df = df[cols]

        # 生成新文件名（去掉原 ppi_数字，改为连续编号）
        out_filename = OUTPUT_NAME_TEMPLATE.format(index=out_index)
        out_path = output_dir / out_filename
        df.to_csv(out_path, index=False, encoding=CSV_ENCODING)
        print(f"  已保存: {out_path}")

        out_index += 1

    print(f"\n全部完成！ID 使用范围: 1 到 {next_id-1}")
    print(f"处理后的 CSV 文件保存在: {output_dir}")
    print(f"输出文件名规则: {OUTPUT_NAME_TEMPLATE} (index=1,2,3...)")

if __name__ == "__main__":
    main()