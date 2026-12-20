import requests
import zipfile
import io
import os
import time
import random
import threading
import concurrent.futures
from sqlalchemy import create_engine, text
import shutil

# 六大耐药菌的物种名称匹配模式（支持 SQL LIKE 通配符 %）
TARGET_SPECIES = [
    '%Staphylococcus aureus%',          # 耐甲氧西林金黄色葡萄球菌 (MRSA)
    '%Enterococcus faecium%',           # 耐万古霉素肠球菌 (VRE)
    '%Enterococcus faecalis%',
    '%Escherichia coli%',               # 产 ESBL / 耐碳青霉烯类肠杆菌 (ESBL/CRE)
    '%Klebsiella pneumoniae%',
    '%Enterobacter%',
    '%Acinetobacter baumannii%',        # 耐碳青霉烯类鲍曼不动杆菌 (CRAB)
    '%Pseudomonas aeruginosa%',         # 耐碳青霉烯类铜绿假单胞菌 (CRPA)
]

# ================== 配置区域 ==================
DB_URL = 'mysql+pymysql://root:wjt020713@localhost/lsmicro'

SOURCE_TABLE   = 'pathogen'            # 目标表：lsmicro.pathogen
SPECIES_COL    = 'genome_name'         # 物种名称列
AA_COL         = 'assembly_accession'  # 组装号列

SAVE_DIR = "E:/data/fasta"

BATCH_SIZE = 100
MAX_WORKERS = 8
GLOBAL_RATE_LIMIT = 2.0
MAX_RETRIES = 3
RETRY_BASE_WAIT = 5
# =============================================

engine = create_engine(
    DB_URL,
    pool_size=10,
    max_overflow=20,
    pool_recycle=3600,
    pool_pre_ping=True
)

print_lock = threading.Lock()


# ---------- 限流器 ----------
class RateLimiter:
    def __init__(self, rate=1.0):
        self.rate = rate
        self.interval = 1.0 / rate
        self.lock = threading.Lock()
        self.last_time = time.time()

    def acquire(self):
        with self.lock:
            now = time.time()
            wait = self.last_time + self.interval - now
            if wait > 0:
                time.sleep(wait)
            self.last_time = time.time()


limiter = RateLimiter(rate=GLOBAL_RATE_LIMIT)

session = requests.Session()
session.headers.update({"Accept": "application/zip"})


def safe_print(*args, **kwargs):
    with print_lock:
        print(*args, **kwargs)


def get_accessions():
    """
    从 lsmicro.pathogen 中取出：
      - genome_name 匹配 TARGET_SPECIES 中任一条 LIKE 模式
      - assembly_accession 非空
      - assembly_accession 去重
    """
    if not TARGET_SPECIES:
        safe_print("[警告] TARGET_SPECIES 为空，将不会筛选任何组装号")
        return []

    # 拼装 WHERE genome_name LIKE :sp0 OR genome_name LIKE :sp1 ...
    like_clause = " OR ".join(
        [f"`{SPECIES_COL}` LIKE :sp{i}" for i in range(len(TARGET_SPECIES))]
    )

    sql = text(
        f"SELECT DISTINCT `{AA_COL}` "
        f"FROM {SOURCE_TABLE} "
        f"WHERE `{AA_COL}` IS NOT NULL "
        f"  AND `{AA_COL}` != '' "
        f"  AND ({like_clause})"
    )

    params = {f"sp{i}": sp for i, sp in enumerate(TARGET_SPECIES)}

    with engine.connect() as conn:
        result = conn.execute(sql, params)
        accessions = [row[0] for row in result if row[0]]

    # DISTINCT 已在 SQL 完成，这里再做一次 Python 端兜底去重
    accessions = list(dict.fromkeys(accessions))

    safe_print(
        f"{SOURCE_TABLE} 表中匹配 {len(TARGET_SPECIES)} 条物种模式后，"
        f"拿到 {len(accessions)} 个唯一 assembly_accession"
    )
    return accessions


# ---------- ZIP 成员定位 ----------
def _find_genome_fna(namelist):
    """找基因组核酸文件，排除 cds_from_genomic.fna"""
    for name in namelist:
        if name.endswith('/'):
            continue
        if name.endswith('_genomic.fna') and 'cds_from_genomic' not in name:
            return name
    # 兜底
    for name in namelist:
        if name.endswith('/'):
            continue
        if name.endswith('.fna') and 'cds_from_genomic' not in name:
            return name
    return None


def _find_protein_faa(namelist):
    """找蛋白组文件"""
    for name in namelist:
        if name.endswith('/'):
            continue
        low = name.lower()
        if name.endswith('.faa') and ('protein' in low or 'prot' in low):
            return name
    for name in namelist:
        if name.endswith('/'):
            continue
        if name.endswith('.faa'):
            return name
    return None


def _find_gff(namelist):
    """找 GFF 注释文件"""
    for name in namelist:
        if name.endswith('/'):
            continue
        if name.endswith('.gff') or name.endswith('.gff3'):
            return name
    return None


def _write_member(zf, member, out_path):
    with zf.open(member) as src, open(out_path, 'wb') as out:
        shutil.copyfileobj(src, out)


def download_one(accession, save_dir):
    """下载单个基因组的 fna / faa / gff 三件套"""
    url = (
        f"https://api.ncbi.nlm.nih.gov/datasets/v2/genome/accession/"
        f"{accession}/download"
        f"?include_annotation_type=GENOME_FASTA"
        f"&include_annotation_type=PROT_FASTA"
        f"&include_annotation_type=GENOME_GFF"
    )

    fna_path = os.path.join(save_dir, f"{accession}.fna")
    faa_path = os.path.join(save_dir, f"{accession}.faa")
    gff_path = os.path.join(save_dir, f"{accession}.gff")

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            limiter.acquire()
            response = session.get(url, timeout=120)

            if response.status_code == 200:
                with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
                    names = zf.namelist()

                    fna_member = _find_genome_fna(names)
                    faa_member = _find_protein_faa(names)
                    gff_member = _find_gff(names)

                    if fna_member is None:
                        safe_print(f"  ⚠️ {accession}: 压缩包中未找到基因组 .fna")
                        return False

                    _write_member(zf, fna_member, fna_path)

                    if faa_member:
                        _write_member(zf, faa_member, faa_path)
                    else:
                        safe_print(f"  ⚠️ {accession}: 无 .faa（该组装可能无蛋白注释）")

                    if gff_member:
                        _write_member(zf, gff_member, gff_path)
                    else:
                        safe_print(f"  ⚠️ {accession}: 无 .gff（该组装可能无注释）")

                return True

            elif response.status_code == 429:
                retry_after = response.headers.get('Retry-After')
                if retry_after and retry_after.isdigit():
                    wait = int(retry_after)
                else:
                    wait = RETRY_BASE_WAIT * (2 ** (attempt - 1)) + random.uniform(0, 2)
                safe_print(f"  ⏳ {accession}: 收到 429，等待 {wait:.1f} 秒后重试 (尝试 {attempt}/{MAX_RETRIES})")
                time.sleep(wait)

            elif response.status_code >= 500:
                wait = RETRY_BASE_WAIT * (2 ** (attempt - 1)) + random.uniform(0, 1)
                safe_print(f"  ⚠️ {accession}: HTTP {response.status_code}，等待 {wait:.1f} 秒后重试")
                time.sleep(wait)

            else:
                safe_print(f"  ❌ {accession}: 不可恢复的错误 (HTTP {response.status_code})")
                return False

        except Exception as e:
            safe_print(f"  ❌ {accession}: 请求异常 - {e}")
            if attempt == MAX_RETRIES:
                return False
            wait = RETRY_BASE_WAIT * (2 ** (attempt - 1)) + random.uniform(0, 1)
            time.sleep(wait)

    return False


def main():
    os.makedirs(SAVE_DIR, exist_ok=True)

    accessions = get_accessions()
    if not accessions:
        print("没有需要下载的组装号，程序退出。")
        return

    total = len(accessions)
    success_count = 0
    total_batches = (total + BATCH_SIZE - 1) // BATCH_SIZE

    for batch_idx, start in enumerate(range(0, total, BATCH_SIZE), 1):
        batch = accessions[start:start + BATCH_SIZE]
        batch_dir = os.path.join(SAVE_DIR, f"batch_{batch_idx}")
        os.makedirs(batch_dir, exist_ok=True)

        safe_print(f"\n===== 批次 {batch_idx}/{total_batches} (共 {len(batch)} 个组装号) =====")

        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {}
            for idx_in_batch, acc in enumerate(batch, 1):
                global_idx = start + idx_in_batch
                fna_path = os.path.join(batch_dir, f"{acc}.fna")

                if os.path.exists(fna_path):
                    safe_print(f"  ℹ️ [{global_idx}/{total}] {acc}.fna 已存在，跳过下载")
                    success_count += 1
                    continue

                future = executor.submit(download_one, acc, batch_dir)
                futures[future] = (acc, global_idx)

            for future in concurrent.futures.as_completed(futures):
                acc, global_idx = futures[future]
                try:
                    ok = future.result()
                except Exception as e:
                    ok = False
                    safe_print(f"  ❌ [{global_idx}/{total}] {acc}: 未知异常 - {e}")

                if ok:
                    safe_print(f"  ✅ [{global_idx}/{total}] 成功: {acc}")
                    success_count += 1
                else:
                    safe_print(f"  ❌ [{global_idx}/{total}] 失败: {acc}")

    safe_print(f"\n🎉 下载完成！成功 {success_count}/{total}，失败 {total - success_count}。")


if __name__ == "__main__":
    main()