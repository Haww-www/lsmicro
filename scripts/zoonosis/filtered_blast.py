#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
筛选并拼接 blastp / blastn 结果

输入目录结构:
    E:/data/vf/result/blastp/batch_001/GCA_xxx.tsv
    E:/data/vf/result/blastp/batch_002/GCA_yyy.tsv
    ...
    E:/data/vf/result/blastn/batch_001/GCA_xxx.tsv
    ...

输出:
    E:/data/vf/interim/filter/blastp_filtered.csv
    E:/data/vf/interim/filter/blastn_filtered.csv

新增列:
    source_file  从文件名去掉扩展名，如 GCA_000014845.1
    source       计算方法: blastp 或 blastn

blastp 筛选条件:
    pident  >= 50
    qcovhsp >= 90
    length  >= 150
    evalue  <= 1e-20

blastn 筛选条件:
    pident  >= 50
    qcovhsp >= 90
    evalue  <= 1e-20
"""

import os
import glob
import pandas as pd

# ============ 配置 ============
INPUT_BASE = r"E:\data\vf\result"
OUTPUT_DIR = r"E:\data\vf\interim\filter"

TASKS = [
    {
        "name":     "blastp",
        "in_dir":   os.path.join(INPUT_BASE, "blastp"),
        "out_file": os.path.join(OUTPUT_DIR, "blastp_filtered.csv"),
        "rules": [
            ("pident",  ">=", 50),
            ("qcovhsp", ">=", 90),
            ("length",  ">=", 150),
            ("evalue",  "<=", 1e-20),
        ],
    },
    {
        "name":     "blastn",
        "in_dir":   os.path.join(INPUT_BASE, "blastn"),
        "out_file": os.path.join(OUTPUT_DIR, "blastn_filtered.csv"),
        "rules": [
            ("pident",  ">=", 50),
            ("qcovhsp", ">=", 90),
            ("evalue",  "<=", 1e-20),
        ],
    },
]

IN_SEP  = "\t"              # 输入是 tsv
OUT_SEP = ","               # 输出是 csv
OUT_ENC = "utf-8-sig"       # Excel 友好
# ==============================


# ---------- 工具函数 ----------
def _apply_rule(series, op, thr):
    if   op == ">=": return series >= thr
    elif op == "<=": return series <= thr
    elif op == ">":  return series >  thr
    elif op == "<":  return series <  thr
    elif op == "==": return series == thr
    elif op == "!=": return series != thr
    else:
        raise ValueError(f"不支持的比较符: {op}")


def iter_tsv_files(in_dir: str):
    """
    遍历 in_dir 下所有 batch_*/ 里的 .tsv 文件。
    也兼容 in_dir 直接放 .tsv 的情况。
    """
    files = []

    # 1. 优先：in_dir/batch_*/xxx.tsv
    batch_dirs = sorted(glob.glob(os.path.join(in_dir, "batch_*")))
    for bdir in batch_dirs:
        if os.path.isdir(bdir):
            files.extend(sorted(glob.glob(os.path.join(bdir, "*.tsv"))))

    # 2. 兜底：in_dir/xxx.tsv（老结构）
    if not files:
        files = sorted(glob.glob(os.path.join(in_dir, "*.tsv")))

    return files


def load_and_concat(in_dir: str, source_tag: str):
    """
    遍历 in_dir 下所有 tsv，逐个读取并加上 source_file / source 两列后拼接。
    """
    files = iter_tsv_files(in_dir)
    if not files:
        return None, []

    dfs = []
    for f in files:
        # source_file = 文件名去掉扩展名
        source_file = os.path.splitext(os.path.basename(f))[0]

        try:
            df = pd.read_csv(f, sep=IN_SEP, dtype=str, keep_default_na=False)
        except Exception as e:
            print(f"  [警告] 读取失败 {f}: {e}")
            continue

        if df.empty:
            # 空结果也读，但跳过（无行可加列）
            print(f"  - {source_file:<25} {0:>8} 行  (空)")
            continue

        df["source_file"] = source_file
        df["source"]      = source_tag

        dfs.append(df)
        print(f"  - {source_file:<25} {len(df):>8} 行")

    if not dfs:
        return None, files

    merged = pd.concat(dfs, ignore_index=True)
    return merged, files


def filter_one(task: dict) -> None:
    name     = task["name"]
    in_dir   = task["in_dir"]
    out_file = task["out_file"]
    rules    = task["rules"]

    print(f"\n===== [{name}] =====")
    print(f"[信息] 输入目录: {in_dir}")

    if not os.path.isdir(in_dir):
        print(f"[警告] 输入目录不存在，跳过: {in_dir}")
        return

    # --- 1. 逐个读取 + 加列 + 拼接 ---
    merged, files = load_and_concat(in_dir, source_tag=name)
    if merged is None or merged.empty:
        print(f"[警告] [{name}] 没有可用的输入文件或全部为空")
        return
    print(f"[信息] 拼接 {len(files)} 个文件，合并后 {len(merged)} 行")

    # --- 2. 列校验 ---
    cols = [c for c, _, _ in rules]
    missing = [c for c in cols if c not in merged.columns]
    if missing:
        print(f"[错误] [{name}] 缺少筛选所需列: {missing}")
        print(f"        实际列: {list(merged.columns)}")
        print(f"        提示: 请确认 BLAST/DIAMOND 的 -outfmt 里包含这些字段")
        return

    # --- 3. 数值化 ---
    numeric = {c: pd.to_numeric(merged[c], errors="coerce") for c in cols}
    bad = pd.Series(False, index=merged.index)
    for s in numeric.values():
        bad |= s.isna()
    if bad.any():
        print(f"[警告] {bad.sum()} 行存在无法解析为数值的字段，已剔除")

    # --- 4. 筛选 ---
    mask = ~bad
    for col, op, thr in rules:
        mask &= _apply_rule(numeric[col], op, thr)

    filtered = merged[mask].copy()

    rule_desc = ", ".join(
        f"{c}{op}{thr:g}" if isinstance(thr, float) else f"{c}{op}{thr}"
        for c, op, thr in rules
    )
    print(f"[信息] 筛选条件: {rule_desc}")
    print(f"[信息] 筛选后: {len(filtered)} 行  (剔除 {len(merged) - len(filtered)} 行)")

    # --- 5. 列顺序调整：source_file / source 放到最前面 ---
    front_cols = ["source_file", "source"]
    other_cols = [c for c in filtered.columns if c not in front_cols]
    filtered = filtered[front_cols + other_cols]

    # --- 6. 输出 ---
    os.makedirs(os.path.dirname(out_file), exist_ok=True)
    filtered.to_csv(out_file, index=False, sep=OUT_SEP, encoding=OUT_ENC)
    print(f"[完成] 输出: {out_file}")


def main():
    for task in TASKS:
        filter_one(task)


if __name__ == "__main__":
    main()