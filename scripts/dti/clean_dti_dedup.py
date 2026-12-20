#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
大文件去重：循环读取目录下的 CSV，删除与参考表重复的行（基于 Drug/Target 匹配 molregno/tid）
采用分块处理，内存占用极小。
"""

import pandas as pd
from pathlib import Path

# ======================== 用户配置区域 ========================
REFERENCE_CSV = "E:/data/dti/ref/ref_small_2.csv"          # 参考表路径（可能也很大，但只提取两列）
INPUT_DIR = "E:/data/dti/nbi/nbi_result"                         # 待清洗 CSV 所在目录
OUTPUT_DIR = "E:/data/dti/nbi/nbi_cleaned"                     # 输出目录（留空则覆盖原文件，但覆盖大文件风险高，建议留空）
FILE_SUFFIX = ".csv"                       # 文件后缀
LEFT_COL_DRUG = "Drug"                     # 待清洗文件中的药物列
LEFT_COL_TARGET = "Target"                 # 待清洗文件中的靶点列
RIGHT_COL_MOLREGNO = "molregno"            # 参考表中的药物列
RIGHT_COL_TID = "tid"                      # 参考表中的靶点列
CHUNKSIZE = 10000                          # 分块大小（行数/块）
ENCODING = "utf-8"                         # 文件编码
STRIP_WHITESPACE = True                    # 是否去除字符串首尾空格
SKIP_ERRORS = True                         # 跳过出错文件
# ==============================================================

def load_reference_pairs(ref_path):
    """
    加载参考表，只提取需要的两列，并转换为集合 of tuples
    如果参考表也很大，可以采用分块读取，但通常参考表是去重参考，可能不会特别大。
    如果参考表也巨大，可同样分块构建集合。
    """
    if not Path(ref_path).is_file():
        raise FileNotFoundError(f"参考表不存在：{ref_path}")

    # 方式1：直接读取两列（如果参考表列数少且内存能装下，直接读两列）
    # 如果参考表也超大，可以用分块读取并逐步更新集合
    # 此处假设参考表稍小，直接读取两列
    df_ref = pd.read_csv(ref_path, encoding=ENCODING, usecols=[RIGHT_COL_MOLREGNO, RIGHT_COL_TID])
    if STRIP_WHITESPACE:
        for col in [RIGHT_COL_MOLREGNO, RIGHT_COL_TID]:
            if df_ref[col].dtype == 'object':
                df_ref[col] = df_ref[col].str.strip()
    # 转换为元组集合，用于 O(1) 查找
    pairs = set(zip(df_ref[RIGHT_COL_MOLREGNO], df_ref[RIGHT_COL_TID]))
    print(f"参考表加载完成，共 {len(pairs)} 个唯一 (molregno, tid) 对")
    return pairs

def clean_large_file(csv_path, ref_pairs, output_dir=None):
    """分块清洗大文件，删除包含重复对的行"""
    print(f"处理文件：{csv_path.name}")
    # 确定输出路径
    if output_dir:
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / csv_path.name
        # 若输出已存在，先删除（避免追加）
        if out_path.exists():
            out_path.unlink()
    else:
        out_path = csv_path  # 覆盖原文件（不推荐大文件直接覆盖，风险高）
        # 安全起见，先写到临时文件，最后替换
        temp_path = csv_path.with_suffix('.tmp.csv')
    writer_needs_header = True
    total_rows = 0
    removed_rows = 0

    # 使用分块读取
    # 注意：如果文件没有 header，需要指定 names，此处默认第一行为 header
    chunk_iter = pd.read_csv(csv_path, encoding=ENCODING, chunksize=CHUNKSIZE)

    for chunk in chunk_iter:
        if STRIP_WHITESPACE:
            for col in [LEFT_COL_DRUG, LEFT_COL_TARGET]:
                if col in chunk.columns and chunk[col].dtype == 'object':
                    chunk[col] = chunk[col].str.strip()
        # 检查必需列
        if LEFT_COL_DRUG not in chunk.columns or LEFT_COL_TARGET not in chunk.columns:
            print(f"  错误：文件中缺少列 '{LEFT_COL_DRUG}' 或 '{LEFT_COL_TARGET}'，跳过整个文件")
            return
        # 构建一个布尔 Series，标记哪些行需要保留（不重复）
        # 方法：将 chunk 的两列转换为元组列表，然后判断每个元组是否在 ref_pairs 中
        # 为提高性能，先提取两列为 numpy 数组，再批量生成元组
        drug_vals = chunk[LEFT_COL_DRUG].values
        target_vals = chunk[LEFT_COL_TARGET].values
        # 生成元组列表（可能慢，但块内可接受）
        keep_mask = [
            (d, t) not in ref_pairs for d, t in zip(drug_vals, target_vals)
        ]
        filtered_chunk = chunk[keep_mask]
        total_rows += len(chunk)
        removed_rows += len(chunk) - len(filtered_chunk)

        # 写入输出文件（追加模式）
        if output_dir:
            write_mode = 'a' if out_path.exists() else 'w'
            filtered_chunk.to_csv(out_path, mode=write_mode, header=not out_path.exists(),
                                  index=False, encoding=ENCODING)
        else:
            # 覆盖原文件模式：先写临时文件
            write_mode = 'a' if temp_path.exists() else 'w'
            filtered_chunk.to_csv(temp_path, mode=write_mode, header=not temp_path.exists(),
                                  index=False, encoding=ENCODING)

    if not output_dir:
        # 替换原文件
        temp_path.replace(csv_path)
        out_path = csv_path

    print(f"  原始行数: {total_rows}, 删除重复行数: {removed_rows}, 剩余: {total_rows - removed_rows}")
    print(f"  已保存：{out_path}")

def main():
    try:
        ref_pairs = load_reference_pairs(REFERENCE_CSV)
    except Exception as e:
        print(f"加载参考表失败：{e}")
        return

    input_dir = Path(INPUT_DIR)
    if not input_dir.is_dir():
        print(f"错误：输入目录不存在 - {INPUT_DIR}")
        return

    csv_files = list(input_dir.glob(f"*{FILE_SUFFIX}"))
    if not csv_files:
        print(f"警告：在 {INPUT_DIR} 中未找到任何 {FILE_SUFFIX} 文件")
        return

    output_dir = OUTPUT_DIR if OUTPUT_DIR.strip() else None
    for csv_file in csv_files:
        try:
            clean_large_file(csv_file, ref_pairs, output_dir)
        except Exception as e:
            if SKIP_ERRORS:
                print(f"处理 {csv_file.name} 时出错，已跳过：{e}")
            else:
                raise

    print("所有文件处理完毕！")

if __name__ == "__main__":
    main()