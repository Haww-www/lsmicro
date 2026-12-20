#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
分批将 CSV 中的序列导出为 FASTA 文件。
CSV 需包含 'AMR ID' 和 'Predicted_Protein' 列。
每个 FASTA 文件包含的序列数可配置。
"""

import csv
import os
import sys

# ==================== 用户配置（请在此修改） ====================
INPUT_CSV = "E:/data/dti/blast/amr_fin_2_0525_001.csv"          # 输入的 CSV 文件路径
BATCH_SIZE = 5000                 # 每个 FASTA 文件包含的序列数
OUTPUT_DIR = "E:/data/dti/blast/fasta_batch_2"     # 输出目录（自动创建）
# ==============================================================

def main():
    # 检查输入文件是否存在
    if not os.path.isfile(INPUT_CSV):
        print(f"错误：找不到输入文件 '{INPUT_CSV}'", file=sys.stderr)
        sys.exit(1)

    # 创建输出目录
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # 读取 CSV 文件
    try:
        with open(INPUT_CSV, 'r', encoding='utf-8') as f:
            # 使用 csv.DictReader 自动处理首行列名
            reader = csv.DictReader(f)
            # 检查必需的列是否存在
            required_cols = ['AMR ID', 'Predicted_Protein']
            for col in required_cols:
                if col not in reader.fieldnames:
                    print(f"错误：CSV 文件中缺少列 '{col}'", file=sys.stderr)
                    print(f"现有列：{', '.join(reader.fieldnames)}", file=sys.stderr)
                    sys.exit(1)

            batch_num = 1
            seq_count_in_batch = 0
            out_fh = None

            for row in reader:
                amr_id = row['AMR ID'].strip()
                protein_seq = row['Predicted_Protein'].strip()

                # 跳过空序列（可根据需要调整）
                if not protein_seq:
                    print(f"警告：跳过序列 '{amr_id}'，因为 Predicted_Protein 为空")
                    continue

                # 如果是批次的第一条序列，打开新文件
                if seq_count_in_batch == 0:
                    if out_fh:
                        out_fh.close()
                    out_filename = os.path.join(OUTPUT_DIR, f"batch_{batch_num}.fasta")
                    out_fh = open(out_filename, 'w', encoding='utf-8')
                    batch_num += 1

                # 写入 FASTA 格式
                out_fh.write(f">{amr_id}\n")
                out_fh.write(f"{protein_seq}\n")

                seq_count_in_batch += 1

                # 达到批次上限，复位计数器
                if seq_count_in_batch >= BATCH_SIZE:
                    seq_count_in_batch = 0

            # 关闭最后一个文件
            if out_fh:
                out_fh.close()

            # 如果没有写入任何序列，给出提示
            if batch_num == 1 and seq_count_in_batch == 0:
                print("警告：未从 CSV 中读取到任何有效序列（可能所有 Predicted_Protein 都为空）")

            print(f"完成！共生成 {batch_num - 1} 个 FASTA 文件，保存在目录 '{OUTPUT_DIR}' 中")

    except Exception as e:
        print(f"发生错误：{e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()