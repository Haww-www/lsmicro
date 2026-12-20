from Bio import Entrez
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import create_engine, text
import json
import time

# ============ 配置区 ============
DB_URL = 'mysql+pymysql://root:wjt020713@localhost/lsmicro'
SOURCE_TABLE = 'genome_temp'
GB_COL       = 'genbank_accession'
AA_COL       = 'assembly_accession'
EMIAL        = "Taq7348@163.com"
# ===============================

engine = create_engine(
    DB_URL,
    pool_size=10,
    max_overflow=20,
    pool_recycle=3600,
    pool_pre_ping=True
)

Entrez.email = EMIAL


def batch(data: list, batch_size=50):
    return [data[i:i + batch_size] for i in range(0, len(data), batch_size)]


def accession_clean(data: list):
    """genbank_accession 只保留逗号前的第一个"""
    for elem in data:
        gb = elem.get(GB_COL)
        if gb:
            elem[GB_COL] = gb.split(',')[0].strip()
    return data


def search_ncbi(data):
    """
    输入: [{'genbank_accession': ...}, ...]
    输出: [{'gbid': ..., 'aa': ...}, ...]
    """
    accessions = [elem[GB_COL] for elem in data if elem.get(GB_COL)]
    if not accessions:
        return None

    term = " or ".join(accessions)

    with Entrez.esearch(db="assembly", term=term) as handle:
        search_data = Entrez.read(handle)

    id_list = search_data['IdList']
    if not id_list:
        return None

    TranslationStack = [aa for aa in search_data['TranslationStack'] if aa != 'OR']

    records = []
    for gbid, ts in zip(id_list, TranslationStack):
        if isinstance(ts, str):
            continue
        records.append({
            'uid':  gbid,
            'gbid': ts['Term'].split('[')[0],
        })

    with Entrez.efetch(db="assembly", id=id_list, rettype="docsum", retmode="json") as handle:
        fetch_data = json.load(handle)['result']

    for uid in fetch_data.get('uids', []):
        assemblyaccession = fetch_data.get(uid, {})['assemblyaccession']
        for elem in records:
            if elem['uid'] == uid:
                elem['aa'] = assemblyaccession

    print(f'搜索结果（前5条）：{records[:5]}')
    return records


def save(data: list):
    """直接原地更新 genome_temp.assembly_accession"""
    if not data:
        return

    # 用 LIKE 'gbid%' 兼容表里可能存的“逗号分隔多个号”的情况
    sql = text(
        f'UPDATE {SOURCE_TABLE} SET `{AA_COL}` = :aa '
        f'WHERE `{GB_COL}` LIKE :gbid'
    )
    params = [
        {'aa': elem['aa'], 'gbid': elem['gbid'] + '%'}
        for elem in data
        if elem.get('aa') and elem.get('gbid')
    ]
    if not params:
        return

    with engine.begin() as conn:
        conn.execute(sql, params)


def task(data: list):
    data_clean = accession_clean(data)
    records = search_ncbi(data_clean)
    time.sleep(0.4)
    save(records)
    print('批次处理完成')


def load_pending_data():
    """取出待补全的记录（assembly_accession 为空）"""
    sql = text(
        f"SELECT `{GB_COL}` AS genbank_accession "
        f"FROM {SOURCE_TABLE} "
        f"WHERE `{GB_COL}` IS NOT NULL AND `{GB_COL}` != '' "
        f"AND (`{AA_COL}` IS NULL OR `{AA_COL}` = '')"
    )
    with engine.connect() as conn:
        return [dict(row._mapping) for row in conn.execute(sql)]


if __name__ == '__main__':
    data_list = load_pending_data()
    print(f'待补全记录数：{len(data_list)}')

    data_batches = batch(data=data_list, batch_size=50)
    print(f'分批完成，共 {len(data_batches)} 批')

    with ThreadPoolExecutor(max_workers=10) as executor:
        executor.map(task, data_batches)