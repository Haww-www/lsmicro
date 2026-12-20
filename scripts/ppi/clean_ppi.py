#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
根据 STRING 数据库的 protein.info 和 protein.links 文件处理 PPI 数据。
每个子文件夹名称为数字（如 0, 1, 2, ...），其中应包含两个文件：
    {数字}.protein.info.v12.0.txt
    {数字}.protein.links.v12.0.txt
输出：{数字}_ppi.csv 保存在对应子文件夹中。
"""

import os
import pandas as pd
import shutil

# ==================== 用户可设置参数 ====================
ROOT_DIR = "E:/ppi"                     # 根目录路径，脚本会遍历其下的数字命名的子文件夹
SCORE_THRESHOLD = 700              # combined_score 保留阈值（>=）
# =======================================================


def is_nonempty_file(filepath):
    """检查文件是否存在且不为空（大小 > 0）"""
    return os.path.isfile(filepath) and os.path.getsize(filepath) > 0


def process_folder(folder_path, file_num):
    """处理单个数字文件夹"""
    # 构建文件名
    info_file = f"{file_num}.protein.info.v12.0.txt"
    link_file = f"{file_num}.protein.links.v12.0.txt"
    info_path = os.path.join(folder_path, info_file)
    link_path = os.path.join(folder_path, link_file)

    # 检查文件是否存在且非空，否则跳过
    if not (is_nonempty_file(info_path) and is_nonempty_file(link_path)):
        print(f"跳过 {folder_path}：缺少 {info_file} 或 {link_file}，或文件为空")
        return

    # ========== 1. 读取 LINK_FILE ==========
    # STRING v12.0 的 .links 文件格式：protein1 protein2 combined_score ... (空格或制表符分隔，可能有注释行)
    # 使用 whitespace 分隔，跳过注释行，无表头，只取前三列并命名
    try:
        df_link = pd.read_csv(
            link_path,
            sep='\s+',               # 任意空白字符（空格/TAB）
            comment='#',             # 忽略以 # 开头的行
            header=0,             # 无表头
            usecols=[0, 1, 2],       # 只读取前三列
            names=["protein1", "protein2", "combined_score"]
        )
    except Exception as e:
        print(f"读取 {link_path} 失败：{e}")
        return

    # print(df_link.head()) # TODO

    # 保留 combined_score >= 阈值
    df_link = df_link[df_link["combined_score"] >= SCORE_THRESHOLD].copy()
    if df_link.empty:
        print(f"跳过 {folder_path}：筛选后无有效链接")
        return

    # ========== 2. 读取 INFO_FILE ==========
    # STRING v12.0 的 .info 文件格式：一般为制表符分隔，列： #string_protein_id  preferred_name  protein_size  annotation
    # 第一行可能以 # 开头，作为列名或注释
    try:
        # 尝试读取，使用制表符分隔，跳过可能的注释行（如果第一行是 #string_protein_id，则作为列名）
        df_info = pd.read_csv(
            info_path,
            sep='\t',
            # comment='#',
            header=0 if pd.read_csv(info_path, sep='\t', nrows=0).columns[0].startswith('#') else 0,
        )
        # print(df_info.head()) # TODO

        # 如果读取时没有表头，则手动指定列名
        if df_info.shape[1] >= 4:
            df_info.columns = ["#string_protein_id", "preferred_name", "protein_size", "annotation"] + list(df_info.columns[4:])
        else:
            print(f"警告：{info_path} 列数不足，跳过")
            return
    except Exception as e:
        print(f"读取 {info_path} 失败：{e}")
        return

    # 只保留需要的四列
    df_info = df_info[["#string_protein_id", "preferred_name", "protein_size", "annotation"]]

    # ========== 3. 创建新表 df_ppi ==========
    # 注意：原始注释中列名有重复（protein1_name 写了两次），pandas 不允许重复列名，故此处修正为合理列名
    df_ppi = pd.DataFrame(columns=[
        "protein1_id", "protein1_name", "protein1_size", "protein1_annotation",
        "protein2_id", "protein2_name", "protein2_size", "protein2_annotation",
        "combined_score"
    ])

    # ========== 4. 添加数据 ==========
    # 将 df_info 的 id 设置为索引以便快速查询
    info_index = df_info.set_index("#string_protein_id")

    for idx, row in df_link.iterrows():
        prot1_id = row["protein1"]
        prot2_id = row["protein2"]
        score = row["combined_score"]

        # 查询 protein1 的信息
        if prot1_id in info_index.index:
            prot1_name = info_index.loc[prot1_id, "preferred_name"]
            prot1_size = info_index.loc[prot1_id, "protein_size"]
            prot1_anno = info_index.loc[prot1_id, "annotation"]
        else:
            print(f"警告：蛋白ID {prot1_id} 在 info 文件中未找到，跳过该行")
            continue

        # 查询 protein2 的信息
        if prot2_id in info_index.index:
            prot2_name = info_index.loc[prot2_id, "preferred_name"]
            prot2_size = info_index.loc[prot2_id, "protein_size"]
            prot2_anno = info_index.loc[prot2_id, "annotation"]
        else:
            print(f"警告：蛋白ID {prot2_id} 在 info 文件中未找到，跳过该行")
            continue

        new_row = {
            "protein1_id": prot1_id,
            "protein1_name": prot1_name,
            "protein1_size": prot1_size,
            "protein1_annotation": prot1_anno,
            "protein2_id": prot2_id,
            "protein2_name": prot2_name,
            "protein2_size": prot2_size,
            "protein2_annotation": prot2_anno,
            "combined_score": score
        }
        df_ppi = pd.concat([df_ppi, pd.DataFrame([new_row])], ignore_index=True)

    # 保存结果
    if not df_ppi.empty:
        output_path = os.path.join(folder_path, f"{file_num}_ppi.csv")
        df_ppi.to_csv(output_path, index=False)
        print(f"已生成：{output_path} (共 {len(df_ppi)} 条记录)")
    else:
        print(f"跳过 {folder_path}：无任何有效匹配的记录")


def main():
    """主函数：遍历 ROOT_DIR 下的数字子文件夹"""
    if not os.path.isdir(ROOT_DIR):
        print(f"错误：根目录 '{ROOT_DIR}' 不存在")
        return

    for item in os.listdir(ROOT_DIR):
        subdir = os.path.join(ROOT_DIR, item)
        if not os.path.isdir(subdir):
            continue
        if item.isdigit():   # 只处理纯数字命名的文件夹
            process_folder(subdir, item)
        else:
            continue

def copy_ppi_csv_to_target(target_dir: str):
    """
    遍历 E:/data/ppi_string 下所有数字命名的文件夹，
    将每个文件夹内的 {taxid}_ppi.csv 复制到 target_dir 中（不删除原文件）。
    """
    source_root = "E:/data/ppi_string"
    os.makedirs(target_dir, exist_ok=True)

    for folder in os.listdir(source_root):
        folder_path = os.path.join(source_root, folder)
        # 只处理目录，且目录名由数字组成
        if os.path.isdir(folder_path) and folder.isdigit():
            csv_file = os.path.join(folder_path, f"{folder}_ppi.csv")
            if os.path.isfile(csv_file):
                dest_file = os.path.join(target_dir, f"{folder}_ppi.csv")
                shutil.copy2(csv_file, dest_file)  # copy2 保留元数据

def add_taxid_column_to_ppi_csv(root_dir: str):
    """
    遍历 root_dir 目录下所有形如 {taxid}_ppi.csv 的文件，
    为每个 CSV 添加一列 'Strain Taxin ID'，并用文件名中的 taxid 填充所有行。
    """
    for filename in os.listdir(root_dir):
        if not filename.endswith("_ppi.csv"):
            continue
        # 提取 taxid（即第一个下划线前的部分）
        taxid = filename.split("_")[0]
        file_path = os.path.join(root_dir, filename)
        try:
            df = pd.read_csv(file_path)
            df['Strain Taxon ID'] = taxid
            df.to_csv(file_path, index=False)
        except Exception as e:
            print(f"处理 {file_path} 时出错: {e}")

if __name__ == "__main__":
    add_taxid_column_to_ppi_csv(root_dir='./data/raw/ppi')