#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
合并 blastn 结果文件
输入目录: E:\data\zoonosis\result\blastn
输出文件: E:\data\zoonosis\result\merged\blastn_merged.csv
"""

import os
import glob
import pandas as pd

# ============ 配置 ============
INPUT_DIR = r"E:\data\zoonosis\result\blastp"
OUTPUT_FILE = r"E:\data\zoonosis\result\merged\blastp_merged.csv"

COLUMNS = [
    "qseqid", "sseqid", "pident", "length", "mismatch", "gapopen",
    "qstart", "qend", "sstart", "send", "evalue", "bitscore", "qcovhsp"
]

# ============ 主流程 ============
def main():
    # 1. 查找所有 .tsv 文件
    pattern = os.path.join(INPUT_DIR, "*.tsv")
    files = sorted(glob.glob(pattern))

    if not files:
        print(f"[警告] 在目录中未找到 .tsv 文件: {INPUT_DIR}")
        return

    print(f"[信息] 找到 {len(files)} 个 .tsv 文件，开始合并...")

    dfs = []
    for i, f in enumerate(files, 1):
        try:
            df = pd.read_csv(
                f,
                sep="\t",
                header=None,
                names=COLUMNS,
                dtype=str,          # 全部按字符串读取，避免个别字段格式问题
                keep_default_na=False,
            )
            # 添加来源文件列（可选，方便溯源）
            df.insert(0, "source_file", os.path.basename(f))
            dfs.append(df)
            print(f"  [{i}/{len(files)}] 已读取: {os.path.basename(f)} ({len(df)} 行)")
        except Exception as e:
            print(f"  [错误] 读取失败: {f} -> {e}")

    if not dfs:
        print("[错误] 没有成功读取任何文件，退出。")
        return

    # 2. 合并
    merged = pd.concat(dfs, ignore_index=True)
    print(f"[信息] 合并完成，共 {len(merged)} 行")

    # 3. 输出为 CSV
    os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)
    merged.to_csv(OUTPUT_FILE, index=False, encoding="utf-8")
    print(f"[完成] 已输出: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()