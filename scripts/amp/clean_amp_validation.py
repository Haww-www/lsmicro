# output_file = "D:/APDB/data/clean/amp_1.csv"
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import pandas as pd
import re

# ==================== 配置区域 ====================
INPUT_CSV = "D:/APDB/data/clean/amp_3.csv"   # 输入文件，包含 amp_id, organism, assay
OUTPUT_CSV = "D:/APDB/data/clean/amp_4.csv"        # 输出文件
ENCODINGS = ['utf-8', 'gbk', 'gb2312', 'gb18030', 'latin1']
# ================================================

def read_csv_with_encoding(file_path):
    for enc in ENCODINGS:
        try:
            df = pd.read_csv(file_path, encoding=enc)
            return df, enc
        except (UnicodeDecodeError, pd.errors.ParserError):
            continue
    raise ValueError("无法读取文件")

def split_organism_assay(text):
    """
    从单个文本片段中分离微生物名和测试指标。
    返回 (organism, assay)
    """
    if pd.isna(text) or not isinstance(text, str):
        return "", ""
    text = text.strip()
    if text == "":
        return "", ""

    # 先查找指标括号（优先方括号，然后圆括号）
    # 匹配末尾的方括号内容
    match = re.search(r'\[([^\[\]]+)\]$', text)
    if match:
        inside = match.group(1)
        if re.search(r'(MIC|MBC|IC50|LC50|EC50|ED50|MFC|IC|LC|MEC|MIC50|MBC50|IC50\s*[=<>]|MIC\s*[=<>]|MBC\s*[=<>]|microg/ml|microM|mM|µg|µM|ug/ml|uM)', inside, re.IGNORECASE):
            organism = text[:match.start()].strip()
            assay = match.group(0)
            return organism, assay

    match = re.search(r'\(([^()]+)\)$', text)
    if match:
        inside = match.group(1)
        if re.search(r'(MIC|MBC|IC50|LC50|EC50|ED50|MFC|IC|LC|MEC|MIC50|MBC50|IC50\s*[=<>]|MIC\s*[=<>]|MBC\s*[=<>]|microg/ml|microM|mM|µg|µM|ug/ml|uM)', inside, re.IGNORECASE):
            organism = text[:match.start()].strip()
            assay = match.group(0)
            return organism, assay

    # 如果没有指标括号，整体作为微生物名，assay为空
    return text, ""

def split_complex_organism(organism_text):
    """
    将包含多个微生物/指标的复杂 organism 文本拆分成片段列表。
    支持分割符: ' and ', ';', '，', ',', 以及基于多个 ') ' 后跟大写字母的模式。
    """
    if not isinstance(organism_text, str):
        return [organism_text]
    text = organism_text.strip()
    if not text:
        return []

    # 1. 按 " and " 分割（不区分大小写）
    parts = re.split(r'\s+and\s+', text, flags=re.IGNORECASE)
    if len(parts) > 1:
        final = []
        for p in parts:
            # 再按分号/逗号分割
            sub = re.split(r'[;；，,]', p)
            final.extend([s.strip() for s in sub if s.strip()])
        return final

    # 2. 按分号/逗号分割
    parts = re.split(r'[;；，,]', text)
    if len(parts) > 1:
        return [p.strip() for p in parts if p.strip()]

    # 3. 启发式：文本中包含多个括号对，且括号外有分隔（如 ") " 后跟大写字母或数字）
    if text.count('(') > 1 and text.count(')') > 1:
        # 匹配 ") " 后跟大写字母或数字的位置
        split_positions = [m.end() for m in re.finditer(r'\)\s+(?=[A-Z0-9])', text)]
        if split_positions:
            fragments = []
            last = 0
            for pos in split_positions:
                fragments.append(text[last:pos].strip())
                last = pos
            fragments.append(text[last:].strip())
            return fragments

    # 无法分割，返回原文本
    return [text]

def main():
    # 读取数据
    df, enc = read_csv_with_encoding(INPUT_CSV)
    print(f"读取成功，编码: {enc}, 形状: {df.shape}")
    print(f"列名: {df.columns.tolist()}")

    # 确保列名一致（不区分大小写，但这里假设已经是 amp_id, organism, assay）
    required_cols = ['amp_id', 'organism', 'assay']
    for col in required_cols:
        if col not in df.columns:
            # 尝试大小写不敏感匹配
            matching = [c for c in df.columns if c.lower() == col.lower()]
            if matching:
                df.rename(columns={matching[0]: col}, inplace=True)
            else:
                raise ValueError(f"未找到列 '{col}'，实际列名: {df.columns.tolist()}")

    new_rows = []
    for idx, row in df.iterrows():
        amp_id = row['amp_id']
        org = row['organism']
        assay_original = row['assay']  # 可能已有部分指标，需谨慎处理

        # 跳过空值
        if pd.isna(org) or str(org).strip() == "":
            # 保留原行（无 organism）
            new_rows.append(row)
            continue

        # 判断当前 organism 是否是复杂文本（包含多个指标括号或分隔词）
        org_str = str(org)
        # 简单启发：如果含有多个指标关键词或包含 " and "，认为是复杂
        is_complex = False
        if re.search(r'\band\b', org_str, re.IGNORECASE):
            is_complex = True
        elif org_str.count('MIC') > 1 or org_str.count('IC50') > 1 or org_str.count('MBC') > 1:
            is_complex = True
        elif org_str.count('(') + org_str.count('[') > 2:  # 多个括号
            is_complex = True
        elif ' and ' in org_str.lower():
            is_complex = True

        if not is_complex:
            # 简单条目，但可能 organism 列包含指标（例如 "[E. coli DH5alpha" 开头有方括号）
            # 清洗 organism 和 assay：如果 assay 为空，尝试从 organism 中分离
            if pd.isna(assay_original) or str(assay_original).strip() == "":
                # 尝试从 organism 中提取指标
                new_org, new_assay = split_organism_assay(org_str)
                if new_assay:
                    row['organism'] = new_org
                    row['assay'] = new_assay
                else:
                    # 仍需要清理多余的未闭合括号
                    row['organism'] = re.sub(r'^[\[\(]', '', org_str).strip()
            else:
                # 已有 assay，只清洗 organism 开头多余的括号
                row['organism'] = re.sub(r'^[\[\(]', '', org_str).strip()
            new_rows.append(row)
        else:
            # 复杂文本：拆分成多个片段
            fragments = split_complex_organism(org_str)
            for frag in fragments:
                if not frag:
                    continue
                # 每个片段独立拆分微生物和指标
                new_org, new_assay = split_organism_assay(frag)
                # 如果拆分后 assay 仍为空，保留整个片段作为 organism
                if not new_assay:
                    new_org = frag
                    new_assay = ""
                # 如果原始 assay 列有值且当前拆分得到空，可以考虑合并？保守处理：以拆分为准
                new_row = row.copy()
                new_row['organism'] = new_org
                new_row['assay'] = new_assay
                new_rows.append(new_row)

    result_df = pd.DataFrame(new_rows)
    print(f"处理后总行数: {len(result_df)}")

    # 可选：删除 organism 或 assay 均为空的行
    before = len(result_df)
    result_df = result_df[~((result_df['organism'].isna() | (result_df['organism'].astype(str).str.strip() == '')) &
                            (result_df['assay'].isna() | (result_df['assay'].astype(str).str.strip() == '')))]
    print(f"删除全空行: {before} -> {len(result_df)}")

    # 保存结果
    result_df.to_csv(OUTPUT_CSV, index=False, encoding='utf-8-sig')
    print(f"清洗完成，保存至 {OUTPUT_CSV}")

    # 显示一些修复示例
    print("\n修复示例（前15行）:")
    print(result_df[['amp_id', 'organism', 'assay']].head(15))

if __name__ == "__main__":
    main()