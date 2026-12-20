from Bio import Entrez
import xml.etree.ElementTree as ET
import pandas as pd
import time
import os
import json
import re
import threading

# ==================== 用户配置区域 ====================
NCBI_EMAIL = "1097205007@qq.com"
NCBI_API_KEY = ""

TARGET_SPECIES = [
    {'name': 'Staphylococcus aureus', 'taxid': 1280},
    {'name': 'Enterococcus faecium', 'taxid': 1352},
    {'name': 'Enterococcus faecalis', 'taxid': 1351},
    {'name': 'Escherichia coli', 'taxid': 562},
    {'name': 'Klebsiella pneumoniae', 'taxid': 573},
    {'name': 'Pseudomonas aeruginosa', 'taxid': 287},
]

HOSTS = [
    {'name': 'cattle', 'search_terms': ["Bos taurus", "Cow", "Cattle", "Cow Milk"]},
    {'name': 'pig',    'search_terms': ["Sus scrofa domesticus", "Pig", "Guinea Pig"]},
    {'name': 'sheep',  'search_terms': ["Ovis aries", "Sheep"]},
    {'name': 'chicken','search_terms': ["Gallus gallus", "Chicken", "Fowl"]},
    {'name': 'goat',   'search_terms': ["Capra hircus", "Goat"]}
]

HOST_TAXID_MAP = {
    'cattle':  9913,
    'pig':     9823,
    'sheep':   9940,
    'chicken': 9031,
    'goat':    9925
}

OUTPUT_DIR = "E:/data/ast"
RATE_LIMIT_PER_SECOND = 3
MAX_RETRIES = 3
RETRY_DELAY = 5
CHUNK_SIZE = 5000

# 最终输出列（与用户提供一致）
FINAL_COLUMNS = [
    'taxon_id', 'species', 'strain', 'host_taxon_id', 'host', 'biosample_id',
    'Antibiotic', 'Resistance phenotype', 'Measurement sign', 'Measurement', 'Measurement units',
    'Laboratory typing method', 'Laboratory typing platform', 'Vendor',
    'Laboratory typing method version or reagent', 'Testing standard',
    'Testing Standard Year', 'Computational Method', 'Computational Method Version',
    'Computational Method Performance', 'Evidence', 'Source', 'PubMed'
]
# ====================================================

Entrez.email = NCBI_EMAIL
if NCBI_API_KEY:
    Entrez.api_key = NCBI_API_KEY

# ---------- 速率限制器 ----------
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
            result = func(*args, **kwargs)
            return result
        except Exception as e:
            if attempt == MAX_RETRIES - 1:
                raise
            print(f"  请求失败 ({e})，{RETRY_DELAY} 秒后重试...")
            time.sleep(RETRY_DELAY)
    return None

def build_query(species_name, host_search_terms):
    host_clause = " OR ".join([f'"{term}"[host]' for term in host_search_terms])
    query = f'"{species_name}"[orgn] AND ({host_clause}) AND antibiogram[filter]'
    return query

def get_all_biosample_ids(query, batch_size=10000):
    all_ids = []
    retstart = 0
    while True:
        def _search():
            handle = Entrez.esearch(db="biosample", term=query, retstart=retstart,
                                    retmax=batch_size, retmode="json")
            data = json.load(handle)
            handle.close()
            return data
        try:
            data = request_with_retry(_search)
            if data is None: break
            id_list = data["esearchresult"]["idlist"]
            if not id_list: break
            all_ids.extend(id_list)
            total = int(data["esearchresult"]["count"])
            print(f"  已获取 {len(all_ids)} / {total} 个 ID")
            retstart += batch_size
            if retstart >= total: break
        except Exception as e:
            print(f"  分页搜索失败: {e}")
            break
    return all_ids

# ---------- 增强版提取：药敏表 + 属性元数据 + PubMed ----------
def fetch_enhanced_data(biosample_id):
    """
    返回 (ast_list, metadata_dict, strain)
    ast_list: 药敏表每一行组成的字典列表
    metadata_dict: 整个样本的扩展元数据（Testing standard, Computational Method等）
    strain: 株系字符串
    """
    def _efetch():
        handle = Entrez.efetch(db='biosample', id=biosample_id, retmode='xml')
        xml_content = handle.read()
        handle.close()
        return xml_content

    try:
        xml_content = request_with_retry(_efetch)
        if xml_content is None:
            return [], {}, ""
        root = ET.fromstring(xml_content)

        # 提取株系 (strain)
        strain = ""
        # 提取所有扩展属性
        metadata = {
            'Testing standard': None,
            'Testing Standard Year': None,
            'Computational Method': None,
            'Computational Method Version': None,
            'Computational Method Performance': None,
            'Evidence': None,
            'Source': None,
            'PubMed': None
        }

        # 1. 从 Attributes 中提取
        for attr in root.findall(".//{*}Attribute"):
            attr_name = attr.get("attribute_name", "").lower()
            attr_value = attr.text or ""
            if attr_name == "strain":
                strain = attr_value
            elif attr_name in ["testing standard", "testing standard year"]:
                if attr_name == "testing standard":
                    metadata['Testing standard'] = attr_value
                else:
                    metadata['Testing Standard Year'] = attr_value
            elif attr_name == "computational method":
                metadata['Computational Method'] = attr_value
            elif attr_name == "computational method version":
                metadata['Computational Method Version'] = attr_value
            elif attr_name == "computational method performance":
                metadata['Computational Method Performance'] = attr_value
            elif attr_name == "evidence":
                metadata['Evidence'] = attr_value
            elif attr_name == "source":
                metadata['Source'] = attr_value

        # 2. 从 Publications 中提取 PubMed ID
        pubmed_ids = []
        for pub in root.findall(".//{*}Publication"):
            pubmed = pub.get("pubmed_id") or pub.findtext(".//{*}PubMedId")
            if pubmed:
                pubmed_ids.append(pubmed)
        if pubmed_ids:
            metadata['PubMed'] = "; ".join(pubmed_ids)

        # 3. 尝试从药敏表头中提取 Testing Standard（如果属性没有，可能在表头）
        table = root.find(".//{*}Table[@class='Antibiogram.1.0']")
        if table is None:
            return [], metadata, strain

        header_row = table.find(".//{*}Header")
        if header_row is None:
            return [], metadata, strain
        headers = [cell.text for cell in header_row.findall("{*}Cell") if cell.text]
        if not headers:
            return [], metadata, strain

        # 如果表头中包含 "testing standard" 之类的列，可以将来从第一行读取？一般不常见，先不管。
        # 提取数据行
        results = []
        body = table.find(".//{*}Body")
        if body is not None:
            for row in body.findall("{*}Row"):
                values = [cell.text for cell in row.findall("{*}Cell")]
                if len(values) < len(headers):
                    values += [None] * (len(headers) - len(values))
                ast_dict = dict(zip(headers, values[:len(headers)]))
                results.append(ast_dict)
        return results, metadata, strain

    except Exception as e:
        print(f"  解析 {biosample_id} 失败: {e}")
        return [], {}, ""

# 处理一个样本，生成带完整元数据的药敏记录
def fetch_one_sample_with_all_metadata(biosample_id, species_name, species_taxid, host_name, host_taxid):
    ast_list, metadata, strain = fetch_enhanced_data(biosample_id)
    records = []
    for ast in ast_list:
        record = {
            'taxon_id': species_taxid,
            'species': species_name,
            'strain': strain,
            'host_taxon_id': host_taxid,
            'host': host_name,
            'biosample_id': biosample_id,
        }
        # 合并药敏表字段
        record.update(ast)
        # 合并扩展元数据（覆盖可能重复的键，但一般不会冲突）
        record.update(metadata)
        records.append(record)
    return records

# 安全文件名
def safe_filename(name):
    return re.sub(r'[^\w\-]', '_', name)

# 处理单个物种+宿主组合
def process_single_combination(species, host_dict):
    species_name = species['name']
    species_taxid = species['taxid']
    host_name = host_dict['name']
    host_search_terms = host_dict['search_terms']
    host_taxid = HOST_TAXID_MAP.get(host_name, None)

    print(f"\n处理: {species_name} + {host_name}")
    query = build_query(species_name, host_search_terms)
    print(f"  查询: {query}")

    id_list = get_all_biosample_ids(query)
    print(f"  找到 {len(id_list)} 个样本")
    if not id_list:
        return 0

    filename = f"ast_{safe_filename(species_name)}_{safe_filename(host_name)}.csv"
    output_path = os.path.join(OUTPUT_DIR, filename)
    if os.path.exists(output_path):
        os.remove(output_path)

    header_written = False
    total_records = 0
    buffer_records = []

    for idx, bid in enumerate(id_list, 1):
        try:
            records = fetch_one_sample_with_all_metadata(bid, species_name, species_taxid, host_name, host_taxid)
            if records:
                buffer_records.extend(records)
                total_records += len(records)
        except Exception as e:
            print(f"  处理样本 {bid} 出错: {e}")

        if len(buffer_records) >= CHUNK_SIZE:
            df_chunk = pd.DataFrame(buffer_records)
            # 补齐缺失的最终列
            for col in FINAL_COLUMNS:
                if col not in df_chunk.columns:
                    df_chunk[col] = None
            df_chunk = df_chunk[FINAL_COLUMNS]
            df_chunk.to_csv(output_path, mode='a', header=not header_written,
                            index=False, encoding='utf-8-sig')
            header_written = True
            print(f"  已写入 {len(buffer_records)} 条（累计 {total_records}）")
            buffer_records = []

        if idx % 100 == 0:
            print(f"  进度: {idx}/{len(id_list)} 样本")

    if buffer_records:
        df_chunk = pd.DataFrame(buffer_records)
        for col in FINAL_COLUMNS:
            if col not in df_chunk.columns:
                df_chunk[col] = None
        df_chunk = df_chunk[FINAL_COLUMNS]
        df_chunk.to_csv(output_path, mode='a', header=not header_written,
                        index=False, encoding='utf-8-sig')
        print(f"  最终写入 {len(buffer_records)} 条（累计 {total_records}）")

    print(f"  组合完成！保存到: {output_path} (总记录数: {total_records})")
    return total_records

def collect_all_data(species_list, hosts_list):
    summary = []
    for species in species_list:
        for host in hosts_list:
            record_count = process_single_combination(species, host)
            summary.append({
                'species': species['name'],
                'host': host['name'],
                'record_count': record_count
            })
    return summary

if __name__ == "__main__":
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    summary = collect_all_data(TARGET_SPECIES, HOSTS)
    print("\n" + "="*50)
    print("下载完成，各组合统计：")
    for item in summary:
        print(f"{item['species']} + {item['host']}: {item['record_count']} 条药敏记录")
    print(f"输出目录: {OUTPUT_DIR}")