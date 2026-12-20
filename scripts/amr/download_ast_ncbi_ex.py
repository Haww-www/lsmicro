import mysql.connector
from Bio import Entrez
import xml.etree.ElementTree as ET
import pandas as pd
import time
import os
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from sqlalchemy import create_engine, text
import urllib.parse

# ==================== 用户配置区域 ====================
NCBI_EMAIL = "1097205007@qq.com"
NCBI_API_KEY = ""

# 宿主映射：key = host_taxid (整数), value = {'name': 显示名称, 'search_terms': 用于[host]查询的词列表}
HOST_MAP = {
    9913: {'name': 'cattle', 'search_terms': ["Bos taurus", "Cow", "Cattle", "Cow Milk"]},
    9825: {'name': 'pig',    'search_terms': ["Sus scrofa domesticus", "Pig", "Guinea Pig"]},
    9940: {'name': 'sheep',  'search_terms': ["Ovis aries", "Sheep"]},
    9031: {'name': 'chicken','search_terms': ["Gallus gallus", "Chicken", "Fowl"]},
    9925: {'name': 'goat',   'search_terms': ["Capra hircus", "Goat"]},
}

# 数据库配置
DB_TYPE = "mysql"          # mysql / postgresql / sqlite
DB_HOST = "localhost"
DB_PORT = 3306
DB_USER = "root"
DB_PASSWORD = "wjt020713"
DB_DATABASE = "apdb"
DB_TABLE = "genome_bacteria"

# 表字段映射
COL_MICROBE_TAXID = "NCBI Taxon ID"
COL_MICROBE_NAME = "Species"
COL_STRAIN = "Strain"
COL_HOST_TAXID = "Host Taxon ID"

# 输出设置
OUTPUT_DIR = "E:/data/ast"
CHUNK_SIZE = 5000          # 每收集多少条药敏记录写入一次CSV
RATE_LIMIT_PER_SECOND = 3  # 每秒最多请求次数
MAX_RETRIES = 3
RETRY_DELAY = 5
MAX_WORKERS = 5            # 线程池大小，建议不超过 RATE_LIMIT_PER_SECOND（或配合API Key适当增加）
# ====================================================

Entrez.email = NCBI_EMAIL
if NCBI_API_KEY:
    Entrez.api_key = NCBI_API_KEY

# ---------- 数据库连接 ----------
def get_db_engine():
    if DB_TYPE == "mysql":
        password_encoded = urllib.parse.quote_plus(DB_PASSWORD)
        url = f"mysql+mysqlconnector://{DB_USER}:{password_encoded}@{DB_HOST}:{DB_PORT}/{DB_DATABASE}"
    elif DB_TYPE == "postgresql":
        password_encoded = urllib.parse.quote_plus(DB_PASSWORD)
        url = f"postgresql+psycopg2://{DB_USER}:{password_encoded}@{DB_HOST}:{DB_PORT}/{DB_DATABASE}"
    elif DB_TYPE == "sqlite":
        url = f"sqlite:///{DB_DATABASE}"
    else:
        raise ValueError("不支持的数据库类型")
    return create_engine(url)

# ---------- 速率限制器（线程安全）----------
class RateLimiter:
    def __init__(self, rate_per_sec):
        self.rate = rate_per_sec
        self.capacity = rate_per_sec
        self.lock = threading.Lock()
        self.tokens = self.capacity
        self.last_refill = time.time()
    def acquire(self):
        with self.lock:
            now = time.time()
            elapsed = now - self.last_refill
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            self.last_refill = now
            if self.tokens < 1.0:
                sleep_time = (1.0 - self.tokens) / self.rate
                time.sleep(sleep_time)
                self.tokens = 0.0
            else:
                self.tokens -= 1.0

rate_limiter = RateLimiter(RATE_LIMIT_PER_SECOND)

def request_with_retry(func, *args, **kwargs):
    for attempt in range(MAX_RETRIES):
        try:
            rate_limiter.acquire()
            return func(*args, **kwargs)
        except Exception as e:
            if attempt == MAX_RETRIES - 1:
                raise
            print(f"  请求失败 ({e})，{RETRY_DELAY} 秒后重试...")
            time.sleep(RETRY_DELAY)
    return None

# ---------- 查询构建 ----------
def build_query(microbe_taxid, host_search_terms, strain=None):
    microbe_part = f"{microbe_taxid}[taxid]"
    host_clause = " OR ".join([f'"{term}"[host]' for term in host_search_terms])
    query_parts = [microbe_part, f"({host_clause})", "antibiogram[filter]"]
    if strain and strain.strip():
        query_parts.append(f'"{strain}"[strain]')
    return " AND ".join(query_parts)

# ---------- 搜索 BioSample ID ----------
def get_all_biosample_ids(query, batch_size=10000):
    all_ids = []
    retstart = 0
    while True:
        def _search():
            handle = Entrez.esearch(db="biosample", term=query, retstart=retstart, retmax=batch_size, retmode="json")
            data = json.load(handle)
            handle.close()
            return data
        try:
            data = request_with_retry(_search)
            if data is None:
                break
            id_list = data["esearchresult"]["idlist"]
            if not id_list:
                break
            all_ids.extend(id_list)
            total = int(data["esearchresult"]["count"])
            print(f"  已获取 {len(all_ids)} / {total} 个 ID")
            retstart += batch_size
            if retstart >= total:
                break
        except Exception as e:
            print(f"  分页搜索失败: {e}")
            break
    return all_ids

# ---------- 药敏数据及株系提取 ----------
def fetch_ast_from_biosample(biosample_id):
    """返回 (ast_list, strain_in_record)"""
    def _efetch():
        handle = Entrez.efetch(db='biosample', id=biosample_id, retmode='xml')
        content = handle.read()
        handle.close()
        return content
    try:
        xml_content = request_with_retry(_efetch)
        if xml_content is None:
            return [], ""
        root = ET.fromstring(xml_content)
        strain_in_record = ""
        for attr in root.findall(".//{*}Attribute"):
            attr_name = attr.get("attribute_name", "")
            if attr_name.lower() == "strain":
                strain_in_record = attr.text or ""
                break
        table = root.find(".//{*}Table[@class='Antibiogram.1.0']")
        if table is None:
            return [], strain_in_record
        header_row = table.find(".//{*}Header")
        if header_row is None:
            return [], strain_in_record
        headers = [cell.text for cell in header_row.findall("{*}Cell") if cell.text]
        if not headers:
            return [], strain_in_record
        results = []
        body = table.find(".//{*}Body")
        if body is not None:
            for row in body.findall("{*}Row"):
                values = [cell.text for cell in row.findall("{*}Cell")]
                if len(values) < len(headers):
                    values += [None] * (len(headers) - len(values))
                ast_dict = dict(zip(headers, values[:len(headers)]))
                results.append(ast_dict)
        return results, strain_in_record
    except Exception as e:
        print(f"  解析 {biosample_id} 失败: {e}")
        return [], ""

# ---------- 从数据库读取组合 ----------
def read_combinations_from_db(engine, table_name):
    sql = text(f"""
        SELECT 
            `{COL_MICROBE_TAXID}` AS microbe_taxid,
            `{COL_MICROBE_NAME}` AS microbe_name,
            `{COL_STRAIN}` AS strain,
            `{COL_HOST_TAXID}` AS host_taxid
        FROM `{table_name}`
        WHERE `{COL_MICROBE_TAXID}` IS NOT NULL
          AND `{COL_HOST_TAXID}` IS NOT NULL
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql).fetchall()
    combos = []
    for row in rows:
        host_taxid = row.host_taxid
        if host_taxid not in HOST_MAP:
            print(f"警告: 宿主 taxid {host_taxid} 未在 HOST_MAP 中配置，跳过该组合")
            continue
        combos.append({
            'microbe_taxid': row.microbe_taxid,
            'microbe_name': row.microbe_name if row.microbe_name else str(row.microbe_taxid),
            'strain': row.strain if row.strain else None,
            'host_taxid': host_taxid,
            'host_name': HOST_MAP[host_taxid]['name'],
            'host_search_terms': HOST_MAP[host_taxid]['search_terms']
        })
    return combos

# ---------- 处理单个组合 (多线程版) ----------
def process_combination(comb, output_dir, max_workers=MAX_WORKERS):
    microbe_taxid = comb['microbe_taxid']
    microbe_name = comb['microbe_name']
    strain = comb['strain']
    host_name = comb['host_name']
    host_search_terms = comb['host_search_terms']

    strain_display = strain if strain else "no_strain"
    print(f"\n处理: {microbe_name} (taxid:{microbe_taxid}) | 宿主: {host_name} (taxid:{comb['host_taxid']}) | 株系: {strain_display}")
    query = build_query(microbe_taxid, host_search_terms, strain)
    print(f"  查询: {query}")

    id_list = get_all_biosample_ids(query)
    print(f"  找到 {len(id_list)} 个样本")
    if not id_list:
        return 0

    safe_microbe = re.sub(r'[^\w\-]', '_', microbe_name)
    safe_host = re.sub(r'[^\w\-]', '_', host_name)
    safe_strain = re.sub(r'[^\w\-]', '_', strain_display)
    filename = f"ast_{safe_microbe}_{safe_host}_{safe_strain}.csv"
    output_path = os.path.join(output_dir, filename)
    if os.path.exists(output_path):
        os.remove(output_path)

    header_written = False
    total_records = 0
    # 将 id_list 分成若干块，每块并发处理，块内顺序写入
    chunk_size_id = 100  # 每个块处理的样本数（可根据需要调整，太小则线程池开销大，太大则内存占用增加）
    for chunk_start in range(0, len(id_list), chunk_size_id):
        chunk_ids = id_list[chunk_start:chunk_start+chunk_size_id]
        # 并发处理当前块
        chunk_records = []
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_id = {
                executor.submit(fetch_ast_from_biosample, bid): bid for bid in chunk_ids
            }
            for future in as_completed(future_to_id):
                bid = future_to_id[future]
                try:
                    ast_list, _ = future.result()
                    for ast in ast_list:
                        record = {
                            'microbe_taxid': microbe_taxid,
                            'microbe_name': microbe_name,
                            'strain': strain if strain else "",
                            'host_taxid': comb['host_taxid'],
                            'host_name': host_name,
                            'biosample_id': bid,
                        }
                        record.update(ast)
                        chunk_records.append(record)
                except Exception as e:
                    print(f"  处理样本 {bid} 出错: {e}")
        # 将块内收集到的记录添加到总 buffer
        if chunk_records:
            total_records += len(chunk_records)
            # 按 CHUNK_SIZE 决定是否立即写入（也可以直接写入，因为块内记录可能较多）
            # 为了减少写入次数，可以累积到一个大 buffer，但为简单，直接写入（每次块处理完写入一次）
            # 但要注意如果每个块很小，会导致大量小文件写操作，所以可以累积 buffer 到一定大小再写入
            # 简单策略：直接写入，因为写入开销相比网络IO较小
            df = pd.DataFrame(chunk_records)
            priority = ['microbe_taxid', 'microbe_name', 'host_taxid', 'host_name', 'strain', 'biosample_id']
            other = [c for c in df.columns if c not in priority]
            df = df[priority + other]
            df.to_csv(output_path, mode='a', header=not header_written, index=False, encoding='utf-8-sig')
            header_written = True
            print(f"  已写入 {len(chunk_records)} 条记录（累计 {total_records}）")
        # 进度显示
        processed = min(chunk_start + chunk_size_id, len(id_list))
        if processed % 500 == 0 or processed == len(id_list):
            print(f"  总进度: {processed}/{len(id_list)} 样本")

    print(f"  组合完成！保存到: {output_path} (总记录数: {total_records})")
    return total_records

def main():
    print("=" * 60)
    print("进阶脚本：使用宿主名称搜索 + 多线程下载")
    print("=" * 60)
    engine = get_db_engine()
    combos = read_combinations_from_db(engine, DB_TABLE)
    if not combos:
        print("没有有效的组合，请检查数据库和 HOST_MAP 配置。")
        return
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    summary = []
    for comb in combos:
        try:
            cnt = process_combination(comb, OUTPUT_DIR)
            summary.append({**comb, 'record_count': cnt})
        except Exception as e:
            print(f"处理组合失败: {e}")
            summary.append({**comb, 'record_count': 0, 'error': str(e)})
    print("\n" + "=" * 50)
    print("下载完成，各组合统计：")
    for s in summary:
        print(f"{s['microbe_name']} (taxid:{s['microbe_taxid']}) + {s['host_name']} (taxid:{s['host_taxid']}) + 株系:{s['strain'] or ''} : {s['record_count']} 条")
    print(f"输出目录: {OUTPUT_DIR}")

if __name__ == "__main__":
    main()