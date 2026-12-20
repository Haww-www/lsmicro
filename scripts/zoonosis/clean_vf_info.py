#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 VFDB FASTA 的 header 解析注释表
同时兼容蛋白库和核酸库的两种 header 格式：
  蛋白库: >VFG037176(gb|WP_001081735) (plc1) phospholipase C [VF... (VF0470) - ... (VFC0235)] [Organism]
  核酸库: >VFG037573 (csuA) Csu pilus subunit CsuA [VF... (VF0461) - ... (VFC0271)] [Organism]
"""

import re
import pandas as pd

FASTA = r"E:\data\vf\raw\VFDB_setA_nt.fas"   # 改成你的实际路径
OUT   = r"E:\data\vf\raw\metadata\vfg_nt_annotation.csv"

LINE_PAT = re.compile(
    r"^>"
    r"(?P<vfg_id>VFG\d+)"
    r"\s*"
    # accession: 括号里含 | 的，如 (gb|WP_001081735)
    r"(?:\((?P<acc>[^)]*\|[^)]*)\)\s*)?"
    # gene: 括号里不含 | 的，如 (plc1)、(csuA)
    r"(?:\((?P<gene>[^)|]+)\)\s*)?"
    r"(?P<vf_desc>.+?)\s+"
    r"\[(?P<vf_block>[^\]]+)\]\s+"
    r"\[(?P<organism>[^\]]+)\]\s*$"
)

BLOCK_PAT = re.compile(
    r"^(?P<vf_name>.+?)\s*\((?P<vf_id>VF\d+)\)"
    r"\s*-\s*"
    r"(?P<vfc_name>.+?)\s*\((?P<vfc_id>VFC\d+)\)\s*$"
)


def main():
    rows, total, unmatched = [], 0, 0

    with open(FASTA, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if not line.startswith(">"):
                continue
            total += 1
            line = line.strip()

            m = LINE_PAT.match(line)
            if not m:
                unmatched += 1
                if unmatched <= 10:
                    print(f"[未匹配] {line[:160]}")
                continue

            d = m.groupdict()
            # 保证 acc 列存在（有些 header 没有）
            d.setdefault("acc", "")

            block = d.pop("vf_block", "") or ""
            mb = BLOCK_PAT.match(block)
            if mb:
                d.update(mb.groupdict())
            else:
                d["vf_name"] = d["vf_id"] = d["vfc_name"] = d["vfc_id"] = ""

            rows.append(d)

    df = pd.DataFrame(rows)

    cols = ["vfg_id", "acc", "gene", "vf_name", "vf_id",
            "vfc_name", "vfc_id", "organism", "vf_desc"]
    for c in cols:
        if c not in df.columns:
            df[c] = ""
    df = df[cols]

    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"\n[完成] 解析 {len(df)}/{total} 条（未匹配 {unmatched} 条）-> {OUT}")
    print(df.head(10).to_string())


if __name__ == "__main__":
    main()