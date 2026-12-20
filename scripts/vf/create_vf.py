#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import shutil
import pandas as pd
from pathlib import Path

# ==================== 配置区域 ====================
INPUT_CSV = './data/raw/vf/pathogens_sepecies.csv'   # 输入 CSV 文件路径（注意拼写）
SOURCE_DIR = 'E:/data/vf/Comparative_tables_from_VFDB/Comparative_tables_from_VFDB/'  # 源目录
TARGET_DIR = 'E:/data/vf/fielter'                     # 目标目录（将自动创建）
SPECIES_COLUMN = 'Genus'                            # CSV 中物种名称所在的列名
CASE_SENSITIVE = False                                # 文件名匹配时是否区分大小写
COPY_MODE = True                                      # True=复制，False=移动（剪切）
# ====================================================

def main():
    # 1. 读取 CSV 并获取唯一物种列表
    if not os.path.exists(INPUT_CSV):
        print(f"错误：输入文件不存在 - {INPUT_CSV}")
        return

    df = pd.read_csv(INPUT_CSV)
    if SPECIES_COLUMN not in df.columns:
        print(f"错误：CSV 文件中未找到列 '{SPECIES_COLUMN}'，可用的列有：{list(df.columns)}")
        return

    # 去除空值并获取唯一物种名（字符串形式）
    species_list = df[SPECIES_COLUMN].dropna().astype(str).str.strip().unique()
    species_list = [s for s in species_list if s]  # 过滤空字符串
    print(f"从 CSV 中读取到 {len(species_list)} 个唯一物种:\n  {', '.join(species_list)}")

    # 2. 检查源目录是否存在
    if not os.path.exists(SOURCE_DIR):
        print(f"错误：源目录不存在 - {SOURCE_DIR}")
        return

    # 3. 创建目标目录
    Path(TARGET_DIR).mkdir(parents=True, exist_ok=True)

    # 4. 遍历源目录，匹配文件并复制/移动
    total_files_copied = 0
    matched_files_info = []  # 存储 (species, file_name) 用于统计

    # 获取源目录下所有文件（不包括子目录，若需递归可修改）
    all_files = [f for f in os.listdir(SOURCE_DIR) if os.path.isfile(os.path.join(SOURCE_DIR, f))]

    for species in species_list:
        # 构建匹配条件
        if CASE_SENSITIVE:
            matched = [f for f in all_files if species in f]
        else:
            species_lower = species.lower()
            matched = [f for f in all_files if species_lower in f.lower()]

        if not matched:
            print(f"警告：未找到包含 '{species}' 的文件")
            continue

        for file_name in matched:
            src_path = os.path.join(SOURCE_DIR, file_name)
            dst_path = os.path.join(TARGET_DIR, file_name)

            # 处理目标文件重名：如果已存在，添加后缀避免覆盖
            counter = 1
            name, ext = os.path.splitext(file_name)
            while os.path.exists(dst_path):
                new_name = f"{name}_{counter}{ext}"
                dst_path = os.path.join(TARGET_DIR, new_name)
                counter += 1

            try:
                if COPY_MODE:
                    shutil.copy2(src_path, dst_path)
                else:
                    shutil.move(src_path, dst_path)
                total_files_copied += 1
                matched_files_info.append((species, os.path.basename(dst_path)))
                print(f"  [OK] {species} -> {os.path.basename(dst_path)}")
            except Exception as e:
                print(f"  [错误] 处理文件 {file_name} 失败: {e}")

    # 5. 输出统计结果
    print("\n" + "="*60)
    print("统计信息：")
    print(f"  唯一物种数: {len(species_list)}")
    print(f"  匹配到的文件总数: {total_files_copied}")
    if matched_files_info:
        # 按物种分组显示
        from collections import defaultdict
        species_file_map = defaultdict(list)
        for sp, fn in matched_files_info:
            species_file_map[sp].append(fn)
        print("\n各物种匹配到的文件：")
        for sp, files in species_file_map.items():
            print(f"  {sp}: {len(files)} 个文件 -> {', '.join(files)}")
    else:
        print("  没有找到任何匹配的文件。")

    print(f"文件已{'复制' if COPY_MODE else '移动'}到: {TARGET_DIR}")
    print("="*60)

if __name__ == "__main__":
    main()