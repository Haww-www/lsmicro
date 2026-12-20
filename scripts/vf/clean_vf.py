#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import pandas as pd

# ==================== 核心处理函数（与之前相同，但稍有调整确保兼容性）====================

def extract_blocks(df):
    """
    将 DataFrame 按“仅第一列有值”的行为分块，生成字典。
    """
    start_indices = []
    for idx in df.index:
        row = df.loc[idx]
        first_val = row.iloc[0]
        other_vals = row.iloc[1:]
        if pd.notna(first_val) and other_vals.isna().all():
            start_indices.append(idx)

    if not start_indices:
        return {}

    result = {}
    for i, start_idx in enumerate(start_indices):
        key = str(df.loc[start_idx, df.columns[0]])
        if i + 1 < len(start_indices):
            end_idx = start_indices[i + 1]
        else:
            end_idx = df.index[-1] + 1
        values = []
        for row_idx in range(start_idx + 1, end_idx):
            if row_idx in df.index:
                val = df.loc[row_idx, df.columns[0]]
                if pd.notna(val):
                    values.append(val)
        result[key] = values
    return result


def drop_special_rows(df):
    """
    删除 DataFrame 中的特定行：
    - 位置索引为 1 的行（第二行）
    - 最后一行
    - 只有第一列有值的行
    """
    df = df.copy()
    if len(df) > 1:
        row_label_1 = df.index[1]
        mask_pos_1 = df.index == row_label_1
    else:
        mask_pos_1 = pd.Series([False] * len(df), index=df.index)

    if len(df) > 0:
        row_label_last = df.index[-1]
        mask_pos_last = df.index == row_label_last
    else:
        mask_pos_last = pd.Series([False] * len(df), index=df.index)

    if df.shape[1] > 1:
        first_col = df.iloc[:, 0]
        other_cols = df.iloc[:, 1:]
        mask_value = first_col.notna() & other_cols.isna().all(axis=1)
    else:
        mask_value = pd.Series([False] * len(df), index=df.index)

    return df[~(mask_pos_1 | mask_pos_last | mask_value)]


def transform_vf_table(df):
    """
    将毒力因子宽表转换为长表格式。
    参数:
        df: 清理后的 DataFrame（列名已正确，且不含无效菌株列）
    返回:
        长表 DataFrame
    """
    df = df.copy()
    # 如果列仍是整数索引，提升首行
    if df.columns.equals(pd.RangeIndex(len(df.columns))):
        new_columns = df.iloc[0].values
        df.columns = new_columns
        df = df.iloc[1:].reset_index(drop=True)

    df.columns = [c.strip() if isinstance(c, str) else c for c in df.columns]

    vf_col = None
    rg_col = None
    for col in df.columns:
        if 'Virulence' in str(col):
            vf_col = col
        elif 'Related' in str(col):
            rg_col = col

    if vf_col is None or rg_col is None:
        raise ValueError("未找到 'Virulence factors' 或 'Related genes' 列")

    strain_cols = [c for c in df.columns if c not in [vf_col, rg_col]]

    df_long = pd.melt(
        df,
        id_vars=[vf_col, rg_col],
        value_vars=strain_cols,
        var_name='strain',
        value_name='locus'
    )
    df_long = df_long.dropna(subset=['locus'])
    df_long = df_long.rename(columns={vf_col: 'Virulence factors', rg_col: 'Related genes'})
    final_cols = ['strain', 'locus', 'Virulence factors', 'Related genes']
    df_long = df_long[final_cols]
    df_long = df_long.sort_values(['strain', 'locus']).reset_index(drop=True)
    return df_long


# ==================== 单文件处理流程（修正版）====================

def process_one_file(input_file, output_dir, sheet_name='VFs_comparison'):
    print(f"\n处理文件: {os.path.basename(input_file)}")
    df = pd.read_excel(input_file, sheet_name=sheet_name, engine='xlrd')
    print(f"  原始形状: {df.shape}")

    # 1. 提取属名
    genus = os.path.basename(input_file).split('_')[0]

    # 2. 提取原始菌株名（第0行，从第3列开始，即索引2之后）
    raw_strains = df.iloc[0, 2:].to_list()
    # 同时记录这些菌株名对应的列索引（用于后续过滤无效列）
    # 注意：raw_strains 中可能包括 NaN，需要过滤掉

    # 构建有效菌株的映射：原列名 -> 新菌株名
    # 首先获取原始列名（df 的列名，目前是整数索引）
    original_col_names = df.columns.tolist()  # 例如 [0,1,2,3,...]
    # 有效菌株信息：有效菌株的原列名、原始名称、新名称
    valid_strains = []
    for i, strain_name in enumerate(raw_strains):
        if pd.notna(strain_name):
            col_index = i + 2  # 因为 df.iloc[0,2:] 的偏移为2
            col_name = original_col_names[col_index]  # 原始整数列名
            new_strain = genus + ' ' + ' '.join(str(strain_name).split(' ')[1:])
            valid_strains.append({
                'original_col_name': col_name,
                'original_name': str(strain_name),
                'new_name': new_strain
            })
    print(f"  有效菌株数: {len(valid_strains)}")
    if not valid_strains:
        print("  警告：未找到任何有效菌株，跳过此文件")
        return 0

    # 3. 提取毒力因子类型分组
    vf_type = extract_blocks(df)
    print(f"  类型分组: {list(vf_type.keys())}")

    # 4. 清理行
    df_clean = drop_special_rows(df)

    # 5. 填充第一列空值，并将第一行提升为列名
    #    注意：此时 df_clean 的列仍是整数索引，第一行是原来的索引0（但 drop_special_rows 后可能已不是）
    #    为了安全，直接对 df_clean 进行操作：
    if df_clean.empty:
        print("  警告：清理后 DataFrame 为空，跳过")
        return 0

    # 向前填充第一列
    df_clean.iloc[:, 0] = df_clean.iloc[:, 0].ffill()
    # 用当前的第一行作为列名
    new_columns = df_clean.iloc[0].values
    df_clean = df_clean.iloc[1:].copy()
    df_clean.columns = new_columns
    # 去除列名字符串空格
    df_clean.columns = [c.strip() if isinstance(c, str) else c for c in df_clean.columns]

    # 6. 删除无效菌株列（即那些没有对应原始菌株名的列）
    #    获取有效菌株的原始列名（注意这些列名在提升后已经是字符串，如 'A. centrale str. Israel'）
    #    但我们现在 df_clean 的列名是原始菌株名，可能和 valid_strains 中的 original_name 一致。
    #    所以我们可以通过 original_name 找到对应的列名。
    cols_to_keep = ['Virulence factors', 'Related genes']  # 先保留这两列
    for v in valid_strains:
        original_name = v['original_name']
        # 查找 df_clean 中哪个列名等于 original_name
        for col in df_clean.columns:
            if col == original_name:
                cols_to_keep.append(col)
                break
    # 删除不在 cols_to_keep 中的列
    cols_to_drop = [c for c in df_clean.columns if c not in cols_to_keep]
    if cols_to_drop:
        df_clean = df_clean.drop(columns=cols_to_drop)
    print(f"  保留的菌株列数: {len(cols_to_keep)-2}")

    # 7. 转换为长表
    df_long = transform_vf_table(df_clean)
    if df_long.empty:
        print("  警告：长表为空，跳过")
        return 0

    # 8. 添加 type 列并替换菌株名称
    # 构建毒力因子 -> 类型映射
    vf_to_type = {}
    for typ, vf_list in vf_type.items():
        for vf in vf_list:
            vf_to_type[vf] = typ
    df_long['type'] = df_long['Virulence factors'].map(vf_to_type).fillna('Unknown')

    # 替换菌株名称：使用 valid_strains 构建映射
    strain_mapping = {v['original_name']: v['new_name'] for v in valid_strains}
    df_long['strain'] = df_long['strain'].map(strain_mapping)

    # 9. 保存
    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, f"{genus}.csv")
    df_long.to_csv(out_path, index=False, encoding='utf-8-sig')
    print(f"  已保存: {out_path} (记录数: {len(df_long)})")
    return len(df_long)


# ==================== 批量处理 ====================

def main():
    input_dir = "E:/data/vf/fielter/"      # 原始 .xls 文件目录
    output_dir = "E:/data/vf/clean/"       # 输出 CSV 目录
    if not os.path.isdir(input_dir):
        print(f"错误：输入目录不存在 - {input_dir}")
        return

    exts = ('.xls', '.xlsx')
    xls_files = [f for f in os.listdir(input_dir) if f.lower().endswith(exts)]
    if not xls_files:
        print(f"在 {input_dir} 未找到 Excel 文件")
        return

    total_records = 0
    for fname in xls_files:
        file_path = os.path.join(input_dir, fname)
        try:
            rec_count = process_one_file(file_path, output_dir)
            total_records += rec_count
        except Exception as e:
            print(f"  处理 {fname} 时出错: {e}")

    print(f"\n批量处理完成，共处理 {len(xls_files)} 个文件，总记录数 {total_records}")


if __name__ == "__main__":
    main()