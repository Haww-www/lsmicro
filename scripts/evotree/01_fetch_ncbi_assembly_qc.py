#!/usr/bin/env python3
"""
批量获取 NCBI 组装层面质控指标（不下载 FASTA）
  - assembly_summary.txt：基因组大小、GC、contig/scaffold 数、组装级别等
  - NCBI Datasets API v2：contig_n50 / contig_l50 / scaffold_n50 / scaffold_l50 等
"""

# ==================== 用户配置区 ====================
INPUT_CSV   = r"E:\data\mst\03_raw_data\assembly_accesssion.csv"
OUTPUT_CSV  = r"E:\data\mst\04_interim\genomeq_s01.csv"
CACHE_DIR   = r"E:\data\mst\04_interim\.ncbi_cache_s01"
SCOPE       = "all"
CHUNK_ROWS  = 500_000
USE_DATASETS_API = True   # 用 NCBI Datasets API 补 N50/L50
API_WORKERS = 4           # 并发数（无 API key 建议 ≤4）
API_TIMEOUT = 60
# ====================================================

import os
import sys
import time
import json
import urllib.parse
import concurrent.futures
import requests
import pandas as pd
from pathlib import Path

SUMMARY_URLS = {
    "bacteria": {
        "refseq":  "https://ftp.ncbi.nlm.nih.gov/genomes/refseq/bacteria/assembly_summary.txt",
        "genbank": "https://ftp.ncbi.nlm.nih.gov/genomes/genbank/bacteria/assembly_summary.txt",
    },
    "all": {
        "refseq":  "https://ftp.ncbi.nlm.nih.gov/genomes/ASSEMBLY_REPORTS/assembly_summary_refseq.txt",
        "genbank": "https://ftp.ncbi.nlm.nih.gov/genomes/ASSEMBLY_REPORTS/assembly_summary_genbank.txt",
    },
}

DATASETS_API = "https://api.ncbi.nlm.nih.gov/datasets/v2alpha/genome/accession/{acc}/dataset_report"

SUMMARY_FIELDS = [
    ("organism_name",             ["organism_name"]),
    ("infraspecific_name",        ["infraspecific_name"]),
    ("isolate",                   ["isolate"]),
    ("assembly_level",            ["assembly_level"]),
    ("genome_representation",     ["genome_representation"]),
    ("refseq_category",           ["refseq_category"]),
    ("assembly_type",             ["assembly_type"]),
    ("genome_size",               ["genome_size"]),
    ("genome_size_ungapped",      ["genome_size_ungapped"]),
    ("gc_percent",                ["gc_percent"]),
    ("replicon_count",            ["replicon_count"]),
    ("scaffold_count",            ["scaffold_count"]),
    ("contig_count",              ["contig_count"]),
    ("release_date",              ["seq_rel_date", "release_date"]),
    ("submitter",                 ["submitter", "center_name"]),
    ("ftp_path",                  ["ftp_path"]),
    ("excluded_from_refseq",      ["excluded_from_refseq"]),
    ("relation_to_type_material", ["relation_to_type_material"]),
    ("total_gene_count",          ["total_gene_count"]),
    ("protein_coding_gene_count", ["protein_coding_gene_count"]),
]

# API assembly_stats 字段 -> 输出列名
API_STATS_MAP = [
    ("contig_n50",              "contig_n50"),
    ("contig_l50",              "contig_l50"),
    ("scaffold_n50",            "scaffold_n50"),
    ("scaffold_l50",            "scaffold_l50"),
    ("total_sequence_length",   "total_sequence_length_api"),
    ("total_ungapped_length",   "total_ungapped_length_api"),
    ("number_of_contigs",       "number_of_contigs_api"),
    ("number_of_scaffolds",     "number_of_scaffolds_api"),
    ("number_of_gaps",          "number_of_gaps_api"),
    ("total_gap_length",        "total_gap_length_api"),
    ("gc_percent",              "gc_percent_api"),
]


# ==================== 通用 ====================
def get_remote_size(url):
    try:
        r = requests.head(url, timeout=30, allow_redirects=True)
        if r.status_code == 200 and r.headers.get("Content-Length"):
            return int(r.headers["Content-Length"])
    except Exception:
        pass
    try:
        r = requests.get(url, headers={"Range": "bytes=0-0"}, timeout=30, stream=True)
        if r.status_code == 206:
            cr = r.headers.get("Content-Range", "")
            if "/" in cr:
                r.close()
                return int(cr.split("/")[-1])
        r.close()
    except Exception:
        pass
    return 0


def print_progress(prefix, done, total, start_time, extra=""):
    if total and total > 0:
        pct = done / total * 100
        elapsed = time.time() - start_time
        speed = done / elapsed / 1024 / 1024 if elapsed > 0 else 0
        sys.stdout.write(
            f"\r{prefix}: {done/1024/1024:.1f}/{total/1024/1024:.1f} MB "
            f"({pct:.1f}%) {speed:.1f} MB/s {extra}"
        )
    else:
        sys.stdout.write(f"\r{prefix}: {done/1024/1024:.1f} MB {extra}")
    sys.stdout.flush()


def download_file(url, dest):
    dest_path = Path(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    local_size = dest_path.stat().st_size if dest_path.exists() else 0

    if local_size > 0:
        remote_size = get_remote_size(url)
        if remote_size > 0:
            if local_size == remote_size:
                print(f"[skip] {dest_path.name} 已完整 ({local_size/1024/1024:.1f} MB)，直接使用缓存")
                return
            elif local_size > remote_size:
                print(f"[warn] {dest_path.name} 本地 {local_size/1024/1024:.1f} MB > 远程 {remote_size/1024/1024:.1f} MB，重新下载")
                local_size = 0
            else:
                print(f"[resume] {dest_path.name} 已有 {local_size/1024/1024:.1f} MB / {remote_size/1024/1024:.1f} MB，尝试续传")
        else:
            print(f"[skip] {dest_path.name} 已存在 ({local_size/1024/1024:.1f} MB)，远程大小未知，直接使用缓存")
            return

    headers = {}
    if local_size > 0:
        headers["Range"] = f"bytes={local_size}-"

    try:
        resp = requests.get(url, stream=True, timeout=300, headers=headers)
        if local_size > 0 and resp.status_code != 206:
            print(f"[warn] 服务器不支持断点续传（HTTP {resp.status_code}），从头下载")
            local_size = 0
            mode = "wb"
        else:
            mode = "ab" if local_size > 0 else "wb"
        resp.raise_for_status()

        total = int(resp.headers.get("Content-Length", 0)) + local_size
        if total > 0:
            print(f"[download] {dest_path.name} 总大小约 {total/1024/1024:.1f} MB")

        done = local_size
        t0 = time.time()
        last_print = 0
        with open(dest_path, mode) as f:
            for chunk in resp.iter_content(chunk_size=8 << 20):
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                now = time.time()
                if now - last_print >= 1.0:
                    print_progress(f"[{dest_path.name}]", done, total if total > 0 else None, t0)
                    last_print = now
        print_progress(f"[{dest_path.name}]", done, total if total > 0 else None, t0)
        sys.stdout.write("\n")
        print(f"[done] {dest_path.name} 下载完成，大小 {dest_path.stat().st_size/1024/1024:.1f} MB")
    except Exception as e:
        sys.stdout.write("\n")
        print(f"[error] 下载 {url} 失败: {e}")
        raise


def detect_header(path, max_lines=50):
    with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
        for i, line in enumerate(f):
            if i >= max_lines:
                break
            stripped = line.lstrip("#").strip()
            if not stripped:
                continue
            cols = stripped.split("\t")
            if "assembly_accession" in cols:
                return i + 1, cols
    raise ValueError(f"无法在 {path} 的前 {max_lines} 行找到包含 assembly_accession 的表头")


def read_chunks_with_header(path, chunk_rows, wanted_set, wanted_bases, db_label=""):
    skiprows, columns = detect_header(path)
    print(f"[read] {Path(path).name} 表头在第 {skiprows} 行，共 {len(columns)} 列，前几列: {columns[:6]}")

    frames = []
    kept_rows = 0
    total_rows = 0
    t0 = time.time()

    for i, chunk in enumerate(pd.read_csv(
        path, sep="\t", skiprows=skiprows, names=columns, header=None,
        low_memory=False, dtype=str, chunksize=chunk_rows,
    )):
        total_rows += len(chunk)
        chunk["__db"] = db_label
        chunk["__base"] = chunk["assembly_accession"].str.replace(r"\.\d+$", "", regex=True)
        mask = chunk["assembly_accession"].isin(wanted_set) | chunk["__base"].isin(wanted_bases)
        sub = chunk[mask].copy()
        if len(sub) > 0:
            frames.append(sub)
            kept_rows += len(sub)
        print(f"  batch {i+1:>3}: 读 {len(chunk):>8} 行, 命中 {len(sub):>5} 行, "
              f"累计读 {total_rows:>10} 行, 累计命中 {kept_rows:>6} 行")

    print(f"[read] {db_label} 完成，共 {total_rows} 行，命中 {kept_rows} 行，耗时 {time.time()-t0:.1f}s")
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def load_summary_filtered(scope, cache_dir, wanted_accs, chunk_rows):
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    wanted_set = set(wanted_accs)
    wanted_bases = set(a.split(".")[0] for a in wanted_accs)
    frames = []
    for db, url in SUMMARY_URLS[scope].items():
        path = os.path.join(cache_dir, f"assembly_summary_{db}.txt")
        download_file(url, path)
        df = read_chunks_with_header(path, chunk_rows, wanted_set, wanted_bases, db_label=f"summary_{db}")
        if not df.empty:
            if "release_date" in df.columns and "seq_rel_date" not in df.columns:
                df = df.rename(columns={"release_date": "seq_rel_date"})
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    summary = pd.concat(frames, ignore_index=True)
    summary = summary.drop_duplicates(subset=["assembly_accession"], keep="first")
    print(f"[summary] 过滤后共 {len(summary)} 行（已去重）")
    return summary


def build_lookup(summary, accessions):
    lookup = {}
    acc_set = set(accessions)
    exact = summary[summary["assembly_accession"].isin(acc_set)]
    for _, r in exact.iterrows():
        lookup[r["assembly_accession"]] = r
    missing = [a for a in accessions if a not in lookup]
    if missing:
        summary_base = summary.copy()
        summary_base["__base"] = summary_base["assembly_accession"].str.replace(r"\.\d+$", "", regex=True)
        base_map = {}
        wanted_bases = set(a.split(".")[0] for a in missing)
        for _, r in summary_base[summary_base["__base"].isin(wanted_bases)].iterrows():
            b = r["__base"]
            if b not in base_map or r["assembly_accession"] > base_map[b]["assembly_accession"]:
                base_map[b] = r
        for a in missing:
            b = a.split(".")[0]
            if b in base_map:
                lookup[a] = base_map[b]
    return lookup


def extract_fields(row, fields):
    """总是返回所有字段（缺失置 None），避免 pandas 因首行缺 key 丢列"""
    out = {}
    for out_name, aliases in fields:
        out[out_name] = None
        for alias in aliases:
            if alias in row.index and pd.notna(row[alias]) and str(row[alias]).strip() != "":
                out[out_name] = row[alias]
                break
    return out


# ==================== NCBI Datasets API ====================
def fetch_assembly_stats_api(acc, retries=3, timeout=API_TIMEOUT):
    """调用 NCBI Datasets API v2 获取单个 accession 的 assembly_stats"""
    url = DATASETS_API.format(acc=urllib.parse.quote(acc))
    for attempt in range(retries):
        try:
            r = requests.get(url, timeout=timeout, headers={"Accept": "application/json"})
            if r.status_code == 200:
                data = r.json()
                reports = data.get("reports", [])
                if reports:
                    return reports[0].get("assembly_stats", {}) or {}
                return {}
            elif r.status_code == 404:
                return {}
            elif r.status_code == 429:
                time.sleep(2 ** attempt)
            else:
                time.sleep(1)
        except Exception:
            time.sleep(1)
    return {}


def enrich_with_api(unique_accs, max_workers=API_WORKERS):
    """并发获取 assembly_stats，返回 {acc: stats_dict}"""
    results = {}
    n = len(unique_accs)
    t0 = time.time()
    print(f"[api] 开始请求 {n} 个 accession，并发 {max_workers}，超时 {API_TIMEOUT}s")

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(fetch_assembly_stats_api, acc): acc for acc in unique_accs}
        done = 0
        for fut in concurrent.futures.as_completed(futures):
            acc = futures[fut]
            done += 1
            try:
                results[acc] = fut.result()
            except Exception as e:
                print(f"  [warn] {acc} 请求异常: {e}")
                results[acc] = {}
            if done % 20 == 0 or done == n:
                print(f"  API: {done}/{n}, 已用 {time.time()-t0:.1f}s")

    ok = sum(1 for v in results.values() if v)
    print(f"[api] 完成，{ok}/{n} 个 accession 返回有效 stats，耗时 {time.time()-t0:.1f}s")
    return results


# ==================== 主流程 ====================
def main():
    t_start = time.time()

    print("=" * 60)
    print("[step 1/6] 读取输入 CSV")
    print("=" * 60)
    print(f"[config] CACHE_DIR = {CACHE_DIR}")
    inp = pd.read_csv(INPUT_CSV, dtype=str)
    inp.columns = [c.strip() for c in inp.columns]
    if "id" not in inp.columns or "assembly_accession" not in inp.columns:
        sys.exit(f"输入 CSV 必须含 'id' 和 'assembly_accession' 两列，当前列: {list(inp.columns)}")
    inp["id"] = inp["id"].fillna("").astype(str)
    inp["assembly_accession"] = inp["assembly_accession"].fillna("").astype(str).str.strip()

    n_total = len(inp)
    unique_accs = sorted(set(a for a in inp["assembly_accession"] if a))
    print(f"[input] {n_total} 行, {len(unique_accs)} 个唯一 accession")
    print(f"[input] 示例: {unique_accs[:3]} ...")

    print("\n" + "=" * 60)
    print("[step 2/6] 准备 assembly_summary（完整则直接用缓存）")
    print("=" * 60)
    summary = load_summary_filtered(SCOPE, CACHE_DIR, unique_accs, CHUNK_ROWS)
    if summary.empty:
        sys.exit("[error] 没有从 summary 中读到任何目标 accession")

    print("\n" + "=" * 60)
    print("[step 3/6] 匹配 summary")
    print("=" * 60)
    lookup = build_lookup(summary, unique_accs)
    print(f"[match] summary: {len(lookup)}/{len(unique_accs)} 匹配成功")

    print("\n" + "=" * 60)
    print("[step 4/6] 通过 NCBI Datasets API 获取 N50/L50")
    print("=" * 60)
    api_stats = {}
    if USE_DATASETS_API:
        api_stats = enrich_with_api(unique_accs, API_WORKERS)
    else:
        print("[skip] USE_DATASETS_API=False，跳过 API")

    print("\n" + "=" * 60)
    print("[step 5/6] 构造输出（保留原始行序与重复 accession）")
    print("=" * 60)
    records = []
    not_found = set()
    for _, r in inp.iterrows():
        acc = r["assembly_accession"]
        rec = {"id": r["id"], "assembly_accession": acc}
        if acc in lookup:
            rec.update(extract_fields(lookup[acc], SUMMARY_FIELDS))
            rec["found_in_ncbi"] = True
        else:
            # 即使 summary 未命中，也补全所有 summary 字段为 None
            rec.update({f[0]: None for f in SUMMARY_FIELDS})
            rec["found_in_ncbi"] = False
            if acc:
                not_found.add(acc)

        stats = api_stats.get(acc, {}) if acc else {}
        for api_key, out_col in API_STATS_MAP:
            rec[out_col] = stats.get(api_key) if stats else None
        records.append(rec)

    out = pd.DataFrame(records)

    # 固定列顺序
    base_cols = ["id", "assembly_accession"]
    summary_cols = [f[0] for f in SUMMARY_FIELDS]
    api_cols = [f[1] for f in API_STATS_MAP]
    final_cols = base_cols + summary_cols + api_cols + ["found_in_ncbi"]
    out = out.reindex(columns=final_cols)

    print(f"[output] 共 {len(out)} 行, found_in_ncbi=True {out['found_in_ncbi'].sum()} 行")

    print("\n" + "=" * 60)
    print("[step 6/6] 保存结果")
    print("=" * 60)
    Path(OUTPUT_CSV).parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
    print(f"[done] 已保存 -> {OUTPUT_CSV}")
    print(f"[done] 文件大小 {Path(OUTPUT_CSV).stat().st_size/1024:.1f} KB")

    # ==================== 额外统计 ====================
    print("\n" + "-" * 60)
    print("[统计] found_in_ncbi 分布:")
    print(out["found_in_ncbi"].value_counts().to_string())

    if "assembly_level" in out.columns:
        print("\n[统计] assembly_level 分布（仅 found=True）:")
        print(out.loc[out["found_in_ncbi"], "assembly_level"].value_counts(dropna=False).to_string())

    for col in ["contig_n50", "contig_l50", "scaffold_n50", "scaffold_l50"]:
        n_nonnull = out[col].notna().sum()
        print(f"[stats] {col}: 非空 {n_nonnull}/{len(out)} 行")

    if not_found:
        print(f"\n[warn] {len(not_found)} 个唯一 accession 未在 summary 中找到:")
        for a in sorted(not_found):
            print("   ", a)
    else:
        print("\n[ok] 所有唯一 accession 均在 summary 中匹配成功")

    print("\n[preview] 前 3 行（仅展示关键列）:")
    show_cols = ["id", "assembly_accession", "assembly_level", "genome_size",
                 "gc_percent", "contig_n50", "contig_l50",
                 "scaffold_n50", "scaffold_l50", "found_in_ncbi"]
    show_cols = [c for c in show_cols if c in out.columns]
    print(out[show_cols].head(3).to_string())
    print(f"\n[total] 总耗时 {time.time()-t_start:.1f}s")


if __name__ == "__main__":
    main()