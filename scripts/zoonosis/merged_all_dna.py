#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
给已拼接好的 BLAST 结果添加上 VF 注释

只做一件事：从 sseqid 提取 vfg_id，横向 merge VF 注释表
"""

import os
import re
import pandas as pd

# ============ 配置 ============
BLAST_FILE = r"E:\data\zoonosis\result\filtered/blastp_filtered.csv"     # 改：你拼好的文件
VF_FILE    = r"E:/data/vf/raw/metadata/vfg_pro_annotation.csv"    # 改：你的 VF 注释表
OUT_FILE   = r"E:\data\zoonosis\final_table\pro_main.csv"

VFG_RE = re.compile(r"(VFG\d+)")

# VF 注释表要保留的列（按实际列名核对）
VF_KEEP_COLS = ["vfg_id", "gene", "vf_desc",
                "vf_name", "vf_id", "vfc_name", "vfc_id", "organism"]
# ==============================


def main():
    # ---------- 1. 读 VF 注释 ----------
    print(f"[信息] 读取 VF: {VF_FILE}")
    vf = pd.read_csv(VF_FILE, dtype=str, keep_default_na=False)
    print(f"       {len(vf)} 条原始记录, 列: {list(vf.columns)}")

    keep = [c for c in VF_KEEP_COLS if c in vf.columns]
    missing = [c for c in VF_KEEP_COLS if c not in vf.columns]
    if missing:
        print(f"[警告] VF 注释表缺少列: {missing}")

    # 一个 vfg_id 可能对应多条菌株记录，只保留第一条
    vf = vf[keep].drop_duplicates("vfg_id", keep="first")
    print(f"       去重后 {len(vf)} 条唯一 vfg_id")

    # ---------- 2. 读 BLAST ----------
    print(f"\n[信息] 读取 BLAST: {BLAST_FILE}")
    blast = pd.read_csv(BLAST_FILE, dtype=str, keep_default_na=False)
    print(f"       {len(blast)} 行, 列: {list(blast.columns)}")

    if "sseqid" not in blast.columns:
        print("[错误] BLAST 结果里没有 sseqid 列，无法提取 VFG ID")
        return

    # ---------- 3. 提取 vfg_id ----------
    blast["vfg_id"] = blast["sseqid"].str.extract(VFG_RE, expand=False)
    miss = blast["vfg_id"].isna().sum()
    if miss:
        print(f"[警告] {miss} 行无法从 sseqid 提取 VFG ID")

    # ---------- 4. 横向 merge ----------
    merged = blast.merge(vf, on="vfg_id", how="left")
    print(f"[合并] {len(merged)} 行")

    n_annotated = (merged["vf_name"].fillna("") != "").sum() if "vf_name" in merged.columns else 0
    if n_annotated < len(merged):
        print(f"[警告] {len(merged) - n_annotated} 行未匹配到 VF 注释")

    # ---------- 5. 输出 ----------
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    merged.to_csv(OUT_FILE, index=False, encoding="utf-8-sig")
    print(f"\n[完成] 输出: {OUT_FILE}")
    print(f"[统计] 总行数:    {len(merged)}")
    print(f"[统计] 注释到 VF: {n_annotated}")


if __name__ == "__main__":
    main()