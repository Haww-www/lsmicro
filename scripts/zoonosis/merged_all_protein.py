#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
按 sample_manifest 逐样本拼接 blast + GFF + VF 注释

blast 文件: 合并后的 filtered（含 source_file 列）
GFF 文件:   按 manifest 里 gff_path 逐样本读取
VF 注释:    合并后的 vf_parsed
"""

import os
import re
import pandas as pd

# ============ 配置 ============
MANIFEST_FILE = r"E:/data/zoonosis/metadata/sample_manifest.tsv"
BLAST_FILE    = r"E:/data/zoonosis/result/filtered/blastp_filtered.csv"
VF_FILE       = r"E:/data/zoonosis_test/vf_info/vf_blastdb_prot_parsed.csv"
OUT_FILE      = r"E:/data/zoonosis/result/main_info/blastp_main.csv"

# 从 blast sseqid 提取 VFG ID
VFG_RE = re.compile(r"(VFG\d+)")

# GFF 属性里可能对应 qseqid 的 key（按优先级尝试）
GFF_ID_KEYS = ["protein_id", "ID", "Name", "locus_tag", "gene_id", "gene"]

# GFF 中要保留的 feature 类型
GFF_KEEP_TYPES = {"CDS", "gene"}


# ============ 工具函数 ============
def parse_gff_attrs(attr_str):
    d = {}
    for kv in attr_str.strip().split(";"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def parse_gff(path):
    """
    解析 GFF，返回 {id_candidate: {chrom,start,end,strand,gene_name}}
    对每条记录把 GFF_ID_KEYS 中的 key 都注册为候选 ID
    """
    id_map = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 9:
                continue
            seqid, _src, ftype, start, end, _s, strand, _p, attrs = parts
            if ftype not in GFF_KEEP_TYPES:
                continue
            a = parse_gff_attrs(attrs)
            rec = {
                "chrom":     seqid,
                "start":     int(start),
                "end":       int(end),
                "strand":    strand,
                "gene_name": a.get("Name", a.get("gene", "")),
            }
            for k in GFF_ID_KEYS:
                if k in a:
                    id_map[a[k]] = rec
    return id_map


def sample_name_from_source(source_file):
    """从 source_file 列（例如 'GCA_000007505.1.tsv'）提取样本名"""
    return os.path.splitext(os.path.basename(source_file))[0]


# ============ 主流程 ============
def main():
    # ---------- 1. 读 manifest ----------
    print(f"[信息] 读取 manifest: {MANIFEST_FILE}")
    mf = pd.read_csv(MANIFEST_FILE, sep="\t", dtype=str, keep_default_na=False)
    mf = mf[mf["has_gff"].str.lower() == "yes"].copy()
    sample_to_gff = dict(zip(mf["sample"], mf["gff_path"]))
    print(f"[信息] manifest 中 {len(sample_to_gff)} 个样本有 GFF")

    # ---------- 2. 读 VF 注释 ----------
    print(f"[信息] 读取 VF: {VF_FILE}")
    vf = pd.read_csv(VF_FILE, dtype=str, keep_default_na=False)
    keep = ["vfg_id", "gene", "vf_name", "vf_id", "vfc_name", "vfc_id", "organism"]
    vf = vf[[c for c in keep if c in vf.columns]].drop_duplicates("vfg_id", keep="first")

    # ---------- 3. 读 blast ----------
    print(f"[信息] 读取 blast: {BLAST_FILE}")
    blast = pd.read_csv(BLAST_FILE, dtype=str, keep_default_na=False)
    if "source_file" not in blast.columns:
        raise ValueError("blast 文件里没有 source_file 列，无法按样本拆分")
    blast["vfg_id"] = blast["sseqid"].str.extract(VFG_RE, expand=False)
    blast["sample"] = blast["source_file"].map(sample_name_from_source)

    # ---------- 4. 按样本分组处理 ----------
    print(f"[信息] 共 {blast['sample'].nunique()} 个样本需要处理")
    chunks = []
    for i, (sample, sub) in enumerate(blast.groupby("sample", sort=False), 1):
        sub = sub.copy()

        # --- 情况 A: 该样本有 GFF ---
        if sample in sample_to_gff and os.path.exists(sample_to_gff[sample]):
            gff_path = sample_to_gff[sample]
            id_map = parse_gff(gff_path)
            # 一次性给整列 map，效率高于 iterrows
            mapped = sub["qseqid"].map(lambda x: id_map.get(x, {}))
            sub["chrom"]     = mapped.map(lambda d: d.get("chrom", ""))
            sub["start"]     = mapped.map(lambda d: d.get("start", ""))
            sub["end"]       = mapped.map(lambda d: d.get("end", ""))
            sub["strand"]    = mapped.map(lambda d: d.get("strand", ""))
            sub["gene_name"] = mapped.map(lambda d: d.get("gene_name", ""))
            n_hit = (sub["chrom"] != "").sum()
            print(f"  [{i}] {sample}: {len(sub)} 行, GFF 匹配 {n_hit} 行")
        # --- 情况 B: 该样本无 GFF (blastx) ---
        else:
            for col in ("chrom", "start", "end", "strand", "gene_name"):
                sub[col] = ""
            print(f"  [{i}] {sample}: {len(sub)} 行, 无 GFF")

        # --- 与 VF 合并 ---
        sub = sub.merge(vf, on="vfg_id", how="left")
        chunks.append(sub)

    # ---------- 5. 输出 ----------
    result = pd.concat(chunks, ignore_index=True)
    os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)
    result.to_csv(OUT_FILE, index=False, encoding="utf-8-sig")
    print(f"\n[完成] 输出: {OUT_FILE}")
    print(f"[统计] 总行数: {len(result)}")
    print(f"[统计] 注释到 VF: {(result['vf_name'] != '').sum()}")
    print(f"[统计] 匹配到坐标: {(result['chrom'] != '').sum()}")


if __name__ == "__main__":
    main()