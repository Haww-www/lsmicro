#!/usr/bin/env python3
import csv
import json  # 不再需要，但可保留以备他用
import sys
import glob
import os
from collections import defaultdict

# 定义哪些值视为缺失（可根据需要调整）
MISSING_VALUES = {None, "", "missing", "NA", "N/A", "NaN", "null"}

def is_missing(value):
    """判断一个值是否应被视为缺失"""
    if value is None:
        return True
    if isinstance(value, str) and value.strip() in MISSING_VALUES:
        return True
    # 列表或字典通常不视为缺失（CSV中不会出现）
    return False

def main(input_pattern="*.csv", output_file="report.csv.txt"):
    # 获取匹配模式的所有 CSV 文件
    csv_files = glob.glob(input_pattern)
    if not csv_files:
        print(f"未找到匹配 '{input_pattern}' 的 CSV 文件")
        return

    print(f"发现 {len(csv_files)} 个 CSV 文件，开始汇总统计...")

    total_rows = 0
    all_keys = set()
    key_count = defaultdict(int)  # 记录每列非缺失的行数

    for filepath in csv_files:
        print(f"  正在处理: {filepath}")
        try:
            with open(filepath, 'r', encoding='utf-8-sig') as f:
                reader = csv.DictReader(f)
                if reader.fieldnames is None:
                    print(f"    警告：{filepath} 没有表头，跳过")
                    continue
                # 更新全局列名集合
                for key in reader.fieldnames:
                    all_keys.add(key)

                for row in reader:
                    # 跳过完全空行（所有字段均为空字符串）
                    if all(v == '' for v in row.values()):
                        continue
                    total_rows += 1
                    # 统计该行中各列的非缺失情况
                    for key in reader.fieldnames:
                        value = row.get(key)  # 若该行缺少此列则返回 None
                        if not is_missing(value):
                            key_count[key] += 1
        except Exception as e:
            print(f"  错误：读取 {filepath} 时出错: {e}")
            continue

    if total_rows == 0:
        print("所有文件中没有有效数据行，无法生成报告。")
        return

    # 计算缺失率并分类
    high_missing = []   # > 90%
    medium_missing = [] # > 50%
    low_missing = []    # < 20%

    for key in all_keys:
        present = key_count.get(key, 0)
        missing_rate = 1 - present / total_rows
        if missing_rate > 0.9:
            high_missing.append(key)
        elif missing_rate > 0.5:
            medium_missing.append(key)
        elif missing_rate < 0.2:
            low_missing.append(key)

    # 写入报告
    output_dir = os.path.dirname(output_file)
    if output_dir and not os.path.exists(output_dir):
        os.makedirs(output_dir)

    with open(output_file, 'w', encoding='utf-8') as out:
        out.write(f"【汇总统计】\n")
        out.write(f"处理文件数: {len(csv_files)}\n")
        out.write(f"总行数（有效数据）: {total_rows}\n")
        out.write(f"总列数: {len(all_keys)}\n\n")

        out.write(f"缺失率 > 90% 的列（共 {len(high_missing)} 个）:\n")
        for col in sorted(high_missing):
            out.write(f"  {col}\n")
        out.write("\n")

        out.write(f"缺失率 > 50% 的列（共 {len(medium_missing)} 个）:\n")
        for col in sorted(medium_missing):
            out.write(f"  {col}\n")
        out.write("\n")

        out.write(f"缺失率 < 20% 的列（共 {len(low_missing)} 个）:\n")
        for col in sorted(low_missing):
            out.write(f"  {col}\n")

    print(f"报告已写入: {output_file}")

if __name__ == "__main__":
    # 示例：处理当前目录下所有 .csv 文件，输出报告到 reports/report.csv.txt
    input_pattern = "E:/data/phi/phi-base/phi-base_current.csv"  # 可改为 "*.csv" 或具体路径
    output_file = "E:/data/phi/phi-base/data_report.txt"
    main(input_pattern, output_file)