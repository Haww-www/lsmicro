#!/usr/bin/env python3
"""
根据 CSV 中的 accession 查找或下载 fna 文件

流程：
  1. 读 CSV，获取唯一的 accession 列表
  2. 两个本地目录并行扫描，各建一个 {accession: path} 索引
  3. 合并去重（按 LOCAL_FASTA_DIRS 顺序优先）
  4. 查索引 -> 找到就复制到 OUTPUT_DIR
  5. 找不到 -> 从 NCBI Datasets API 下载
  6. 输出处理报告

所有变量都在顶部配置区修改。
"""

# ==================== 用户配置区 ====================
INPUT_CSV = r"E:\data\mst\06_single_mst\trace_candidates_pass_s05.csv"

# 本地 fasta 搜索根目录（会递归搜索所有 batch_i 子目录）
LOCAL_FASTA_DIRS = [
    r"E:\data\fasta",
    r"E:\data\zoonosis\fasta",
]

# 复制/下载的目标目录
OUTPUT_DIR = r"E:\data\mst\03_raw_data\single_mst_fasta_s06"

# 报告输出路径
REPORT_CSV = r"E:\data\mst\03_raw_data\single_mst_fasta_s06\fna_fetch_report.csv"

# CSV 中的 accession 列名
ACCESSION_COL = "assembly_accession"

# 下载
DOWNLOAD_ENABLE    = True
DOWNLOAD_WORKERS   = 4
DOWNLOAD_RETRIES   = 3
DOWNLOAD_TIMEOUT   = 600

# 已存在时是否覆盖
OVERWRITE = False

# ====================================================

import os
import re
import sys
import time
import gzip
import shutil
import zipfile
import requests
import pandas as pd
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

DATASETS_API = "https://api.ncbi.nlm.nih.gov/datasets/v2alpha/genome/accession/{acc}/download"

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
    """从索引查找，精确匹配 + 前缀兜底"""
    if acc in index:
        return index[acc]
    # 兜底：输入不带版本号时，按前缀匹配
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


# ==================== 下载 ====================
def download_fna(acc, retries=DOWNLOAD_RETRIES):
    dst_dir = Path(OUTPUT_DIR)
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / f"{acc}.fna"

    if dst.exists() and not OVERWRITE:
        return dst, "exists"

    url = DATASETS_API.format(acc=acc)
    params = {"include_annotation_type": "GENOME_FASTA"}
    zip_path = dst_dir / f"{acc}.zip"
    extract_dir = dst_dir / f".{acc}_extract"

    for attempt in range(1, retries + 1):
        try:
            with requests.get(url, params=params, stream=True, timeout=DOWNLOAD_TIMEOUT) as r:
                if r.status_code == 404:
                    return None, "not_found"
                if r.status_code != 200:
                    time.sleep(2 ** attempt)
                    continue
                with open(zip_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1 << 20):
                        if chunk:
                            f.write(chunk)

            if extract_dir.exists():
                shutil.rmtree(extract_dir, ignore_errors=True)
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(extract_dir)

            fna_files = []
            for root, _, files in os.walk(extract_dir):
                for fn in files:
                    if fn.endswith(".fna"):
                        fna_files.append(os.path.join(root, fn))

            if fna_files:
                shutil.move(fna_files[0], dst)
                return dst, "downloaded"

        except Exception as e:
            print(f"  [{acc}] 下载失败 attempt {attempt}/{retries}: {e}")
            time.sleep(2 ** attempt)
        finally:
            if zip_path.exists():
                zip_path.unlink()
            if extract_dir.exists():
                shutil.rmtree(extract_dir, ignore_errors=True)

    return None, "failed"


# ==================== 主流程 ====================
def main():
    print("=" * 60)
    print(f"[config] INPUT_CSV       = {INPUT_CSV}")
    print(f"[config] OUTPUT_DIR      = {OUTPUT_DIR}")
    print(f"[config] LOCAL_FASTA_DIRS = {LOCAL_FASTA_DIRS}")
    print(f"[config] DOWNLOAD_ENABLE  = {DOWNLOAD_ENABLE}")
    print(f"[config] DOWNLOAD_WORKERS = {DOWNLOAD_WORKERS}")
    print("=" * 60)

    df = pd.read_csv(INPUT_CSV, dtype=str, keep_default_na=False)
    if ACCESSION_COL not in df.columns:
        sys.exit(f"[error] CSV 缺少列: {ACCESSION_COL}")

    accessions = [str(a).strip() for a in df[ACCESSION_COL].tolist() if str(a).strip()]
    seen = set()
    unique_accs = []
    for a in accessions:
        if a not in seen:
            seen.add(a)
            unique_accs.append(a)

    print(f"[input] CSV 行数 {len(df)}, 唯一 accession {len(unique_accs)}")

    Path(OUTPUT_DIR).mkdir(parents=True, exist_ok=True)

    # 1. 并行扫描两个目录，建索引
    print("\n[step 1] 并行扫描本地目录")
    t0 = time.time()
    local_index = build_local_index()
    print(f"[step 1] 扫描耗时 {time.time()-t0:.1f}s")

    # 2. 查索引 + 复制
    print("\n[step 2] 查索引并复制")
    report = {}
    to_download = []
    for i, acc in enumerate(unique_accs, 1):
        src = find_local_fna(acc, local_index)
        if src:
            dst, status = copy_local(src, acc)
            report[acc] = {
                "accession": acc,
                "source": "local",
                "local_path": str(src),
                "output_path": str(dst),
                "status": status,
            }
            print(f"  [{i}/{len(unique_accs)}] {acc} <- {src} ({status})")
        else:
            to_download.append(acc)
            print(f"  [{i}/{len(unique_accs)}] {acc} 本地未找到")

    print(f"\n[step 2] 本地命中 {len(unique_accs)-len(to_download)}/{len(unique_accs)}，需下载 {len(to_download)}")

    # 3. 下载
    print(f"\n[step 3] 下载 {len(to_download)} 个 accession")
    if to_download and DOWNLOAD_ENABLE:
        with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as ex:
            futures = {ex.submit(download_fna, acc): acc for acc in to_download}
            done = 0
            for fut in as_completed(futures):
                acc = futures[fut]
                done += 1
                try:
                    dst, status = fut.result()
                except Exception as e:
                    print(f"  [{done}/{len(to_download)}] {acc} 异常: {e}")
                    report[acc] = {
                        "accession": acc, "source": "ncbi",
                        "local_path": "", "output_path": "",
                        "status": "exception",
                    }
                    continue
                report[acc] = {
                    "accession": acc, "source": "ncbi",
                    "local_path": "",
                    "output_path": str(dst) if dst else "",
                    "status": status,
                }
                print(f"  [{done}/{len(to_download)}] {acc} {status}")
    elif not DOWNLOAD_ENABLE:
        for acc in to_download:
            report[acc] = {
                "accession": acc, "source": "",
                "local_path": "", "output_path": "",
                "status": "download_disabled",
            }

    # 4. 报告
    print("\n[step 4] 保存报告")
    report_df = pd.DataFrame(list(report.values()))
    order_map = {a: i for i, a in enumerate(unique_accs)}
    report_df["__order"] = report_df["accession"].map(order_map)
    report_df = report_df.sort_values("__order").drop(columns="__order").reset_index(drop=True)

    Path(REPORT_CSV).parent.mkdir(parents=True, exist_ok=True)
    report_df.to_csv(REPORT_CSV, index=False, encoding="utf-8-sig")

    print("\n[summary] 状态分布:")
    print(report_df["status"].value_counts().to_string())
    print(f"\n[done] 报告 -> {REPORT_CSV}")
    print(f"[done] fna 目录 -> {OUTPUT_DIR}")

    missing = report_df[~report_df["status"].isin(
        ["copied", "copied_from_gz", "downloaded", "exists"]
    )]
    if len(missing) > 0:
        print(f"\n[warn] {len(missing)} 个 accession 未成功获取:")
        for _, r in missing.iterrows():
            print(f"  {r['accession']}: {r['status']}")


if __name__ == "__main__":
    main()