#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
按 sample_manifest.tsv 的 use 列抽取文件：
  use=blastp → 复制 .faa 到 E:/data/vf/interim/blastp
  use=blastx → 复制 .fna 到 E:/data/vf/interim/blastn
"""

import os
import csv
import shutil

# ============ 配置 ============
MANIFEST   = "E:/data/vf/statistic/sample_manifest.tsv"
OUT_BLASTP = "E:/data/vf/interim/blastp"   # use=blastp 的目标目录
OUT_BLASTN = "E:/data/vf/interim/blastn"   # use=blastx 的目标目录
# ==============================

os.makedirs(OUT_BLASTP, exist_ok=True)
os.makedirs(OUT_BLASTN, exist_ok=True)

stats = {"blastp": 0, "blastx": 0, "skipped": 0, "missing": 0}

# utf-8-sig 兼容 build_menifest 里可能写入的 BOM
with open(MANIFEST, "r", encoding="utf-8-sig", newline="") as fh:
    reader = csv.DictReader(fh, delimiter="\t")
    for row in reader:
        sample = row["sample"].strip()
        use    = row["use"].strip()
        fna    = row["fna_path"].strip()
        faa    = row["faa_path"].strip()

        # 根据 use 决定：源文件 & 目标目录
        if use == "blastp":
            src = faa
            dst_dir = OUT_BLASTP
            tag = "blastp"
        elif use == "blastx":
            src = fna           # blastx 的 query 是核酸序列
            dst_dir = OUT_BLASTN
            tag = "blastx"
        else:
            print(f"[跳过] {sample}: use={use!r} 无法识别")
            stats["skipped"] += 1
            continue

        if not src or not os.path.exists(src):
            print(f"[缺失] {sample}: {tag} 需要的文件不存在 -> {src!r}")
            stats["missing"] += 1
            continue

        dst = os.path.join(dst_dir, os.path.basename(src))

        # 已存在就跳过，避免重复拷贝
        if os.path.exists(dst):
            print(f"[已存在] {sample}: {dst}")
            stats[tag] += 1
            continue

        shutil.copy2(src, dst)
        stats[tag] += 1
        print(f"[{tag}] {sample} -> {dst}")

print("\n===== 汇总 =====")
print(f"blastp 复制: {stats['blastp']}")
print(f"blastx 复制: {stats['blastx']}")
print(f"跳过(use 无法识别): {stats['skipped']}")
print(f"缺失(源文件不存在): {stats['missing']}")