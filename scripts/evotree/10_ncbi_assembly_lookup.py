#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
查找数据库中的所有参考基因组

根据 species.csv 里的物种名，去 NCBI 查询参考基因组的 assembly_accession，
并输出「没有 / 有一个 / 有多个」的分类报告与汇总表格。

加速点：
  - 线程本地 requests.Session + 连接池（复用 TCP/TLS）
  - 全局令牌桶限速（匿名 3 req/s；有 API key 自动 10 req/s）
  - Entrez 兜底默认只在 Datasets 请求失败时才触发（省约一半请求）
  - 批量写缓存（每 N 个物种 flush 一次）
  - 多线程并发（16 线程）

输出策略：
  - 每个物种只保留最多 3 个 accession 作为示例，同时记录 assembly 总数
  - 报告中 >3 个会注明「共 N 个」

依赖：
    pip install requests biopython
"""

import csv
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter

try:
    from Bio import Entrez
    HAS_BIOPYTHON = True
except ImportError:
    HAS_BIOPYTHON = False


# ============================================================================
# 配置区
# ============================================================================
INPUT_CSV  = r"E:\data\mst\03_raw_data\zoonosis.csv"
OUTPUT_DIR = r"E:\data\mst\04_interim\ref_zoo"

USE_REFSEQ_FILTER = True

# Entrez 兜底模式：
#   "off"          - 完全不用
#   "on_error_only" - 只有 Datasets 请求失败（网络/5xx）才用 Entrez（默认，快）
#   "always"       - Datasets 空结果时也试 Entrez（准确，但慢约一倍）
ENTREZ_MODE = "on_error_only"

MAX_SAMPLES          = 3      # 每个物种最多保留多少个 accession 示例
MAX_WORKERS          = 16     # 有 API key 时 8~16 合适；没有 key 时其实 4 就够
NCBI_API_KEY         = ""     # 强烈建议填：https://www.ncbi.nlm.nih.gov/account/settings/
ENTREZ_EMAIL         = "1097205007@qq.com"
CACHE_FILE           = "cache.json"
CACHE_FLUSH_BATCH    = 1     # 每完成 N 个物种 flush 一次缓存
REQUEST_TIMEOUT      = (5, 30)  # (连接, 读) 秒
PAGE_SIZE            = 200
# ============================================================================

NCBI_API = "https://api.ncbi.nlm.nih.gov/datasets/v2alpha/genome/taxon/{taxon}/dataset_report"
REFERENCE_CATEGORIES = {"reference genome", "representative genome"}
CATEGORY_ORDER = {"reference genome": 0, "representative genome": 1, "na": 2}
LEVEL_ORDER    = {"Complete Genome": 0, "Chromosome": 1, "Scaffold": 2, "Contig": 3}

RATE = 10 if NCBI_API_KEY else 3
if HAS_BIOPYTHON:
    Entrez.email = ENTREZ_EMAIL
    if NCBI_API_KEY:
        Entrez.api_key = NCBI_API_KEY


# --------------------------------------------------------------------------- #
# 全局限速器
# --------------------------------------------------------------------------- #
class RateLimiter:
    def __init__(self, rate_per_sec: float):
        self.min_interval = 1.0 / rate_per_sec
        self.lock = threading.Lock()
        self.next_time = time.monotonic()

    def acquire(self):
        with self.lock:
            now = time.monotonic()
            wait = self.next_time - now
            self.next_time = max(now, self.next_time) + self.min_interval
        if wait > 0:
            time.sleep(wait)


RATE_LIMITER = RateLimiter(RATE)


# --------------------------------------------------------------------------- #
# 线程本地 Session（连接池复用）
# --------------------------------------------------------------------------- #
_tls = threading.local()


def get_session() -> requests.Session:
    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        adapter = HTTPAdapter(
            pool_connections=MAX_WORKERS,
            pool_maxsize=MAX_WORKERS * 2,
        )
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        s.headers.update({
            "Accept": "application/json",
            "User-Agent": "ncbi-assembly-lookup/1.1 (mailto:%s)" % ENTREZ_EMAIL,
        })
        _tls.session = s
    return s


# --------------------------------------------------------------------------- #
# 缓存
# --------------------------------------------------------------------------- #
def load_cache(path: Path) -> dict:
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[WARN] 读取缓存失败，将从头查询: {e}")
    return {}


def save_cache(path: Path, cache: dict):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    tmp.replace(path)


def compress(assemblies):
    if assemblies is None:
        return None
    cands = pick_candidates(assemblies, USE_REFSEQ_FILTER)
    return {"total": len(cands), "samples": cands[:MAX_SAMPLES]}


def normalize_cache_entry(entry):
    if entry is None:
        return None
    if isinstance(entry, list):
        return compress(entry)
    return entry


# --------------------------------------------------------------------------- #
# 读输入
# --------------------------------------------------------------------------- #
def read_species(path: Path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.reader(f) if r and any(str(c).strip() for c in r)]
    if not rows:
        return []

    header = [str(h).strip().lower() for h in rows[0]]
    candidates = ["species", "species_name", "scientific_name", "name", "taxon", "organism"]

    if any(h in candidates for h in header):
        idx = next(i for i, h in enumerate(header) if h in candidates)
        data = rows[1:]
    else:
        idx = 0
        data = rows

    species, seen = [], set()
    for r in data:
        if idx < len(r):
            name = str(r[idx]).strip()
            if name and name not in seen:
                seen.add(name)
                species.append(name)
    return species


# --------------------------------------------------------------------------- #
# NCBI Datasets 查询
# --------------------------------------------------------------------------- #
def query_ncbi(species: str, retries: int = 3):
    url = NCBI_API.format(taxon=quote(species, safe=""))
    all_reports, page_token, last_err = [], None, ""
    session = get_session()

    while True:
        params = {"page_size": PAGE_SIZE}
        if NCBI_API_KEY:
            params["api_key"] = NCBI_API_KEY
        if page_token:
            params["page_token"] = page_token

        data = None
        for attempt in range(retries):
            RATE_LIMITER.acquire()
            try:
                resp = session.get(url, params=params, timeout=REQUEST_TIMEOUT)
                if resp.status_code == 200:
                    data = resp.json()
                    break
                if resp.status_code in (400, 404):
                    return {"reports": []}
                last_err = f"HTTP {resp.status_code}: {resp.text[:200]}"
            except requests.RequestException as e:
                last_err = str(e)
            time.sleep(1.0 * (attempt + 1))

        if data is None:
            return None

        all_reports.extend(data.get("reports") or [])
        page_token = data.get("next_page_token")
        if not page_token:
            break

    return {"reports": all_reports}


def extract(rep: dict) -> dict:
    info = rep.get("assembly_info") or {}
    org  = rep.get("organism") or {}
    return {
        "accession":       rep.get("accession", ""),
        "refseq_category": info.get("refseq_category") or rep.get("refseq_category") or "na",
        "assembly_level":  info.get("assembly_level", ""),
        "assembly_name":   info.get("assembly_name", ""),
        "organism_name":   org.get("organism_name", ""),
        "tax_id":          str(org.get("tax_id", "")),
        "submitter":       info.get("submitter", ""),
    }


# --------------------------------------------------------------------------- #
# Biopython Entrez 兜底
# --------------------------------------------------------------------------- #
def query_entrez(species: str):
    if not HAS_BIOPYTHON or ENTREZ_MODE == "off":
        return None
    try:
        RATE_LIMITER.acquire()
        handle = Entrez.esearch(db="assembly", term=f'"{species}"[Organism]', retmax=50)
        rec = Entrez.read(handle)
        handle.close()
        ids = rec.get("IdList") or []
        if not ids:
            return []

        RATE_LIMITER.acquire()
        handle = Entrez.esummary(db="assembly", id=",".join(ids))
        summ = Entrez.read(handle)
        handle.close()
        docs = summ.get("DocumentSummarySet", {}).get("DocumentSummary", [])

        def g(d, k, default=""):
            v = d.get(k, default) if hasattr(d, "get") else default
            return str(v) if v is not None else default

        out = []
        for d in docs:
            accession = g(d, "AssemblyAccession")
            if not accession:
                continue
            out.append({
                "accession":       accession,
                "refseq_category": (g(d, "RefSeq_category") or "na").lower(),
                "assembly_level":  g(d, "AssemblyStatus"),
                "assembly_name":   g(d, "AssemblyName"),
                "organism_name":   g(d, "SpeciesName"),
                "tax_id":          g(d, "Taxid"),
                "submitter":       g(d, "SubmitterOrganization"),
            })
        return out
    except Exception as e:
        print(f"[Entrez warn] {species}: {e}")
        return None


# --------------------------------------------------------------------------- #
# 单物种完整查询
# --------------------------------------------------------------------------- #
def fetch_species(species: str):
    """返回完整 list[dict]（可能为空），彻底失败返回 None。"""
    data = query_ncbi(species)
    if data is not None:
        reports = data.get("reports") or []
        if reports:
            return [extract(r) for r in reports]
        # Datasets 返回 200，但 0 结果
        if ENTREZ_MODE == "always":
            entrez = query_entrez(species)
            if entrez is not None:
                return entrez
        return []
    # Datasets 请求失败
    if ENTREZ_MODE in ("always", "on_error_only"):
        entrez = query_entrez(species)
        if entrez is not None:
            return entrez
    return None


def pick_candidates(assemblies, use_refseq_filter: bool):
    if not use_refseq_filter:
        pool = list(assemblies)
    else:
        pool = [a for a in assemblies if a["refseq_category"] in REFERENCE_CATEGORIES]
        if not pool:
            pool = list(assemblies)
    pool.sort(key=lambda a: (
        CATEGORY_ORDER.get(a["refseq_category"], 9),
        LEVEL_ORDER.get(a["assembly_level"], 9),
        a["accession"],
    ))
    return pool


# --------------------------------------------------------------------------- #
# 输出报告
# --------------------------------------------------------------------------- #
def write_reports(records, all_matches, outdir: Path):
    none_ = [r for r in records if r["status"] == "没有"]
    one_  = [r for r in records if r["status"] == "有一个"]
    many_ = [r for r in records if r["status"] == "有多个"]
    fail_ = [r for r in records if r["status"] == "查询失败"]

    L = [
        "NCBI 参考基因组查询报告",
        "=" * 70,
        f"物种总数          : {len(records)}",
        f"  没有找到        : {len(none_)}",
        f"  有一个          : {len(one_)}",
        f"  有多个          : {len(many_)}",
    ]
    if fail_:
        L.append(f"  查询失败        : {len(fail_)}")
    L.append("")

    def dump(title, items):
        L.append("-" * 70)
        L.append(f"{title} （{len(items)}）")
        L.append("-" * 70)
        if not items:
            L.append("  (无)")
        for r in items:
            n = r["n"]
            if n > MAX_SAMPLES:
                L.append(f"  {r['species']}  ->  {r['chosen']}  [共 {n} 个，仅展示前 {MAX_SAMPLES}]")
            elif n > 1:
                L.append(f"  {r['species']}  ->  {r['chosen']}  [共 {n} 个]")
            else:
                L.append(f"  {r['species']}  ->  {r['chosen']}")
            if n > 1:
                for c in r["all"]:
                    L.append(f"        - {c['accession']}  [{c['refseq_category']}, "
                             f"{c['assembly_level']}, {c['organism_name']}]")
        L.append("")

    dump("没有找到", none_)
    dump("只有一个", one_)
    dump("有多个", many_)
    if fail_:
        dump("查询失败", fail_)

    (outdir / "report.txt").write_text("\n".join(L), encoding="utf-8")

    with open(outdir / "species_summary.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["species", "status", "n_assemblies",
                    "assembly_accession", "refseq_category", "assembly_level"])
        for r in records:
            if r["all"]:
                c = r["all"][0]
                w.writerow([r["species"], r["status"], r["n"],
                            c["accession"], c["refseq_category"], c["assembly_level"]])
            else:
                w.writerow([r["species"], r["status"], 0, "", "", ""])

    with open(outdir / "assembly_matches.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["species", "n_total", "assembly_accession", "refseq_category",
                    "assembly_level", "assembly_name", "organism_name",
                    "tax_id", "submitter"])
        for m in all_matches:
            w.writerow([m["species"], m["n_total"], m["accession"], m["refseq_category"],
                        m["assembly_level"], m["assembly_name"],
                        m["organism_name"], m["tax_id"], m["submitter"]])

    with open(outdir / "raw_records.json", "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main():
    input_path = Path(INPUT_CSV)
    outdir = Path(OUTPUT_DIR)
    outdir.mkdir(parents=True, exist_ok=True)

    if not input_path.exists():
        sys.exit(f"输入文件不存在: {input_path}")

    species_list = read_species(input_path)
    if not species_list:
        sys.exit("未从输入文件中读到任何物种名称")

    cache_path = outdir / CACHE_FILE
    cache = load_cache(cache_path)
    for sp in list(cache.keys()):
        cache[sp] = normalize_cache_entry(cache[sp])

    to_query = [sp for sp in species_list if cache.get(sp) is None]
    cached_ok = len(species_list) - len(to_query)

    if not NCBI_API_KEY:
        print("[!] 未配置 NCBI_API_KEY，会被限制在 3 req/s —— 这是当前最大瓶颈。")
        print("    免费申请: https://www.ncbi.nlm.nih.gov/account/settings/")
        print("    填入后 3 → 10 req/s，可再快 3 倍以上。\n")

    print(f"物种总数 {len(species_list)}，已缓存 {cached_ok}，待查询 {len(to_query)}")
    print(f"并发 {MAX_WORKERS}  限速 {RATE} req/s  "
          f"API key: {'有' if NCBI_API_KEY else '无'}  "
          f"Entrez 模式: {ENTREZ_MODE}  "
          f"每物种保留 ≤{MAX_SAMPLES} 个示例")
    print(f"输出目录: {outdir}\n")

    if to_query:
        total = len(to_query)
        done = 0
        last_flush_done = 0
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
            future_map = {ex.submit(fetch_species, sp): sp for sp in to_query}
            for fut in as_completed(future_map):
                sp = future_map[fut]
                try:
                    res = fut.result()
                except Exception as e:
                    print(f"[EXC] {sp}: {e}")
                    res = None
                cache[sp] = compress(res)
                done += 1
                n = cache[sp]["total"] if cache[sp] else 0
                tag = "OK  " if cache[sp] is not None else "FAIL"
                elapsed = time.time() - t0
                eta = elapsed / done * (total - done) if done else 0
                print(f"[{done}/{total}] {tag} ({n:>3}) {sp}   ETA {eta:5.0f}s")

                # 批量写盘：每 CACHE_FLUSH_BATCH 个或最后一个
                if done - last_flush_done >= CACHE_FLUSH_BATCH or done == total:
                    save_cache(cache_path, cache)
                    last_flush_done = done

    # 组装记录
    records, all_matches = [], []
    for sp in species_list:
        entry = cache.get(sp)
        if entry is None:
            records.append({"species": sp, "status": "查询失败",
                            "n": 0, "chosen": "", "all": []})
            continue
        total = entry["total"]
        samples = entry["samples"]
        if total == 0:
            status, chosen = "没有", ""
        elif total == 1:
            status, chosen = "有一个", samples[0]["accession"]
        else:
            status, chosen = "有多个", samples[0]["accession"]
        records.append({"species": sp, "status": status, "n": total,
                        "chosen": chosen, "all": samples})
        for c in samples:
            all_matches.append({"species": sp, "n_total": total, **c})

    write_reports(records, all_matches, outdir)

    n_none = sum(r["status"] == "没有" for r in records)
    n_one  = sum(r["status"] == "有一个" for r in records)
    n_many = sum(r["status"] == "有多个" for r in records)
    n_fail = sum(r["status"] == "查询失败" for r in records)

    print("\n" + "=" * 60)
    print(f"完成。共 {len(records)} 个物种：没有 {n_none}，有一个 {n_one}，有多个 {n_many}"
          + (f"，失败 {n_fail}" if n_fail else ""))
    if n_fail:
        print("提示：查询失败的物种下次再运行会重新查询（其他结果直接读缓存）。")
    print(f"报告目录: {outdir}")


if __name__ == "__main__":
    main()