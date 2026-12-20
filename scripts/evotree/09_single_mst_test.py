#!/usr/bin/env python3
"""
按 accession 从本地 fasta 目录查找 fna 文件并复制到指定目录
测试单个微生物的系统发生放置，到fasta中取特定微生物fasta文件

流程：
  1. 读取配置区 ACCESSIONS
  2. 并行扫描 LOCAL_FASTA_DIRS，各建一个 {accession: path} 索引
  3. 合并去重（按 LOCAL_FASTA_DIRS 顺序优先）
  4. 逐个查索引 -> 找到就复制到 OUTPUT_DIR（.gz 自动解压）
  5. 找不到 -> 打印候选文件名，便于排查命名差异
  6. 输出处理报告

所有变量都在顶部配置区修改，不接收命令行参数。
"""

# ==================== 用户配置区 ====================
# 要查找的 accession（含版本号），直接写在这里
ACCESSIONS = [
    "GCA_024220395.1"
    # 继续添加...
]

# 本地 fasta 搜索根目录（会递归搜索所有 batch_i 子目录）
LOCAL_FASTA_DIRS = [
    r"E:\data\fasta",
    r"E:\data\zoonosis\fasta",
]

# 复制目标目录
OUTPUT_DIR = r"E:\data\mst\06_single_mst\example\01_raw_data"

# 报告输出路径；设为 None 则不写 CSV
REPORT_CSV = r"E:\data\mst\06_single_mst\example\01_raw_data\fna_fetch_report.csv"

# 已存在时是否覆盖
OVERWRITE = False

# 找不到时打印候选文件名的数量上限
MAX_CANDIDATES = 10

# ====================================================

import os
import re
import sys
import gzip
import time
import shutil
import pandas as pd
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

# 从文件名中提取 accession（GCF_xxx.x 或 GCA_xxx.x）
ACCESSION_REGEX = re.compile(r"(GC[AF]_\d+\.\d+)")

# 认为是 fasta 的扩展名
FASTA_EXTS = (".fna", ".fasta", ".fa", ".fna.gz", ".fasta.gz", ".fa.gz")


# ==================== 本地扫描 ====================
def scan_dir(root):
    """扫描一个目录，返回 {accession: path}"""
    index = {}
    root = Path(root)
    if not root.exists():
        print(f"  [scan] {root} 不存在，跳过")
        return index

    n_files = 0
    n_hit = 0
    for dirpath, _, files in os.walk(root):
        for fn in files:
            n_files += 1
            if not fn.endswith(FASTA_EXTS):
                continue
            m = ACCESSION_REGEX.search(fn)
            if not m:
                continue
            acc = m.group(1)
            n_hit += 1
            full = os.path.join(dirpath, fn)
            if acc not in index:
                index[acc] = full
            else:
                # 同 accession 多个文件：优先非 gz，其次优先 .fna
                existing = index[acc]
                if existing.endswith(".gz") and not fn.endswith(".gz"):
                    index[acc] = full
                elif not fn.endswith(".gz") and fn.endswith(".fna") and not existing.endswith(".fna"):
                    index[acc] = full

    print(f"  [scan] {root}: 遍历 {n_files} 个文件，命中 {n_hit} 个，唯一 accession {len(index)}")
    return index


def build_local_index():
    """并行扫描所有 LOCAL_FASTA_DIRS，合并索引"""
    print(f"[scan] 并行扫描 {len(LOCAL_FASTA_DIRS)} 个目录")
    with ThreadPoolExecutor(max_workers=max(1, len(LOCAL_FASTA_DIRS))) as ex:
        futures = {ex.submit(scan_dir, d): d for d in LOCAL_FASTA_DIRS}
        results = {}
        for fut in as_completed(futures):
            d = futures[fut]
            try:
                results[d] = fut.result()
            except Exception as e:
                print(f"  [scan] {d} 失败: {e}")
                results[d] = {}

    # 按 LOCAL_FASTA_DIRS 顺序合并，前面的优先
    merged = {}
    for d in LOCAL_FASTA_DIRS:
        idx = results.get(d, {})
        for acc, path in idx.items():
            if acc not in merged:
                merged[acc] = path
    print(f"[scan] 合并后唯一 accession {len(merged)} 个")
    return merged


def find_local_fna(acc, index):
    """精确匹配 + 前缀兜底"""
    if acc in index:
        return index[acc]
    # 输入不带版本号时，按前缀匹配
    for k, v in index.items():
        if k == acc or k.startswith(acc + "."):
            return v
    return None


# ==================== 复制本地文件 ====================
def copy_local(src, acc):
    dst_dir = Path(OUTPUT_DIR)
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / f"{acc}.fna"

    if dst.exists() and not OVERWRITE:
        return dst, "exists"

    if str(src).endswith(".gz"):
        with gzip.open(src, "rb") as fin, open(dst, "wb") as fout:
            shutil.copyfileobj(fin, fout)
        return dst, "copied_from_gz"

    shutil.copy2(src, dst)
    return dst, "copied"


# ==================== 主流程 ====================
def main():
    print("=" * 60)
    print(f"[config] OUTPUT_DIR       = {OUTPUT_DIR}")
    print(f"[config] LOCAL_FASTA_DIRS = {LOCAL_FASTA_DIRS}")
    print(f"[config] OVERWRITE        = {OVERWRITE}")
    print(f"[config] ACCESSIONS       = {ACCESSIONS}")
    print("=" * 60)

    # 去重保序
    seen = set()
    unique_accs = []
    for a in ACCESSIONS:
        a = str(a).strip()
        if a and a not in seen:
            seen.add(a)
            unique_accs.append(a)

    if not unique_accs:
        sys.exit("[error] ACCESSIONS 为空，请在配置区填写")

    print(f"[input] 待查找 accession {len(unique_accs)} 个")

    Path(OUTPUT_DIR).mkdir(parents=True, exist_ok=True)

    # 1. 并行扫描，建索引
    print("\n[step 1] 并行扫描本地目录")
    t0 = time.time()
    local_index = build_local_index()
    print(f"[step 1] 扫描耗时 {time.time()-t0:.1f}s")

    # 2. 查索引 + 复制
    print("\n[step 2] 查索引并复制")
    report = {}
    missing = []
    for i, acc in enumerate(unique_accs, 1):
        src = find_local_fna(acc, local_index)
        if src:
            dst, status = copy_local(src, acc)
            report[acc] = {
                "accession": acc,
                "local_path": str(src),
                "output_path": str(dst),
                "status": status,
            }
            print(f"  [{i}/{len(unique_accs)}] {acc} <- {src} ({status})")
        else:
            missing.append(acc)
            report[acc] = {
                "accession": acc,
                "local_path": "",
                "output_path": "",
                "status": "not_found",
            }
            print(f"  [{i}/{len(unique_accs)}] {acc} 本地未找到")

    # 3. 未找到的给出候选
    if missing:
        print(f"\n[step 3] {len(missing)} 个未找到，尝试列出候选：")
        for acc in missing:
            needle = acc.lower()
            cands = [k for k in local_index if needle in k.lower()]
            print(f"  {acc}")
            if cands:
                for c in cands[:MAX_CANDIDATES]:
                    print(f"    候选: {c}  ->  {local_index[c]}")
            else:
                print("    索引中无任何 accession 包含该字符串")
                # 顺带提示索引里都有啥格式
                sample = list(local_index.keys())[:5]
                if sample:
                    print(f"    索引样例（前 5 个）: {sample}")

    # 4. 报告
    print("\n[step 4] 保存报告")
    report_df = pd.DataFrame(list(report.values()))
    order_map = {a: i for i, a in enumerate(unique_accs)}
    report_df["__order"] = report_df["accession"].map(order_map)
    report_df = report_df.sort_values("__order").drop(columns="__order").reset_index(drop=True)

    if REPORT_CSV:
        Path(REPORT_CSV).parent.mkdir(parents=True, exist_ok=True)
        report_df.to_csv(REPORT_CSV, index=False, encoding="utf-8-sig")
        print(f"[done] 报告 -> {REPORT_CSV}")

    print("\n[summary] 状态分布:")
    print(report_df["status"].value_counts().to_string())
    print(f"[done] fna 目录 -> {OUTPUT_DIR}")

    ok_status = ["copied", "copied_from_gz", "exists"]
    bad = report_df[~report_df["status"].isin(ok_status)]
    if len(bad) > 0:
        print(f"\n[warn] {len(bad)} 个 accession 未成功获取:")
        for _, r in bad.iterrows():
            print(f"  {r['accession']}: {r['status']}")
        sys.exit(1)


if __name__ == "__main__":
    main()