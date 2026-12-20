#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
找出未完成预测的药物，生成新的输入文件（分块处理，内存友好）
"""

import os
import sys
import glob
import csv
import argparse
from collections.abc import Iterator

def parse_args():
    parser = argparse.ArgumentParser(description="Extract undone drugs from large DTI files")
    parser.add_argument("--output_dir", required=True, help="Directory containing predictions_*.csv files")
    parser.add_argument("--input", required=True, help="Original DTI input file (molregno,tid)")
    parser.add_argument("--undone_output", default="undone_dti.csv", help="Output CSV for undone drugs")
    parser.add_argument("--chunksize", type=int, default=100000, help="Rows per chunk when reading input")
    return parser.parse_args()

def collect_done_drugs(output_dir: str) -> set:
    """扫描所有预测分片文件，逐行读取Drug列，返回已完成药物的ID集合"""
    pattern = os.path.join(output_dir, "predictions_*.csv")
    files = glob.glob(pattern)
    if not files:
        print(f"Warning: No prediction files found in {output_dir}", file=sys.stderr)
        return set()

    done = set()
    total_lines = 0
    for fpath in files:
        print(f"Reading {fpath} ...")
        with open(fpath, 'r', encoding='utf-8') as f:
            reader = csv.reader(f)
            try:
                header = next(reader)
            except StopIteration:
                continue
            # 找到 Drug 列的索引
            try:
                drug_col_idx = header.index('Drug')
            except ValueError:
                print(f"Warning: {fpath} missing 'Drug' column, skip", file=sys.stderr)
                continue
            # 逐行读取
            for row in reader:
                if len(row) > drug_col_idx:
                    drug_id = row[drug_col_idx]
                    # 假设 drug_id 是整数或字符串，直接存原样
                    done.add(drug_id)
                    total_lines += 1
                    if total_lines % 1000000 == 0:
                        print(f"  ... collected {len(done)} unique drugs from {total_lines} rows")
        print(f"  Finished {fpath}, unique drugs so far: {len(done)}")
    print(f"Total unique drugs collected: {len(done)}")
    return done

def filter_undone(input_path: str, undone_output: str, done_set: set, chunksize: int):
    """分块读取原始输入，只保留药物不在 done_set 中的行"""
    # 先读取表头
    with open(input_path, 'r', encoding='utf-8') as f:
        header = next(csv.reader([f.readline()]))
    # 确定 molregno 列索引
    try:
        drug_col_idx = header.index('molregno')
    except ValueError:
        print("Error: Input file must contain 'molregno' column", file=sys.stderr)
        sys.exit(1)

    # 准备写入新文件
    out_fh = open(undone_output, 'w', encoding='utf-8', newline='')
    writer = csv.writer(out_fh)
    writer.writerow(header)

    total_rows = 0
    kept_rows = 0
    # 使用迭代器逐行读取（不分块也行，但为了可控性仍然分块统计）
    with open(input_path, 'r', encoding='utf-8') as f:
        reader = csv.reader(f)
        next(reader)  # 跳过表头
        batch = []
        for row in reader:
            total_rows += 1
            if len(row) > drug_col_idx:
                drug_id = row[drug_col_idx]
                if drug_id not in done_set:
                    batch.append(row)
                    kept_rows += 1
            # 每 chunksize 行写一次磁盘
            if len(batch) >= chunksize:
                writer.writerows(batch)
                batch.clear()
                print(f"Processed {total_rows} input rows, kept {kept_rows} rows so far")
        # 剩余部分
        if batch:
            writer.writerows(batch)
            print(f"Processed {total_rows} input rows, kept {kept_rows} rows total")

    out_fh.close()
    print(f"Done. Wrote {kept_rows} rows to {undone_output}")

def main():
    args = parse_args()
    print("Step 1: Collecting already predicted drug IDs from prediction files...")
    done_drugs = collect_done_drugs(args.output_dir)
    if not done_drugs:
        print("No completed drugs found, will process all drugs.")
    print("\nStep 2: Filtering original input file...")
    filter_undone(args.input, args.undone_output, done_drugs, args.chunksize)

if __name__ == "__main__":
    main()