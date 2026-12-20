import mysql.connector
from Bio import Entrez, SeqIO
import pandas as pd
import time
from concurrent.futures import ThreadPoolExecutor
import os

# 数据库配置
MYSQL_CONFIG = {
    'host': 'localhost',
    'port': 3306,
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb',
    'charset': 'utf8mb4'
}

DB_TABLE_NAME = 'genome_feature_bacteria_2'
DB_ID_COLUMN = 'Accession'
SAVE_BATCH = 100
SAVE_TABLE_NAME = 'genome_feature_virus_2' 

# 搜索配置
Entrez.email = "1097205007@qq.com"

# 连接数据库
def connect_db():
    try:
        conn = mysql.connector.connect(**MYSQL_CONFIG)
        print("数据库连接成功")
        return conn
    except mysql.connector.Error as err:
        print(f"数据库连接失败: {err}")
        return None
    
# 分批获取Accession
def get_accessions(limit=None, offset=0):
    conn = connect_db()
    cursor = conn.cursor()
    
    if limit is None:
        query = f"SELECT `{DB_ID_COLUMN}` FROM {DB_TABLE_NAME} WHERE `Feature Type` = 'CDS'"
    else:
        query = f"SELECT `{DB_ID_COLUMN}` FROM {DB_TABLE_NAME} WHERE `Feature Type` = 'CDS' LIMIT {limit} OFFSET {offset}"
    cursor.execute(query)
    accessions = [row[0] for row in cursor.fetchall()]
    
    cursor.close()
    conn.close()
    
    return accessions

def download_genbank_features(accessions=[]):
    """下载GenBank特征，返回 {基因组ID: [protein_id列表]} 的字典"""
    features = {}
    for i, accession in enumerate(accessions):
        # 重试机制
        max_retries = 3
        for attempt in range(max_retries):
            try:
                # 每10个请求短暂暂停
                if i % 10 == 0 and i > 0:
                    time.sleep(0.5)
                
                handle = Entrez.efetch(db="nucleotide", id=accession, rettype="gb", retmode="text")
                record = SeqIO.read(handle, "genbank")
                handle.close()
                features[accession] = []  # 使用accession作为键，而不是record.id
                for feature in record.features:
                    if feature.type == "CDS":
                        protein_id = feature.qualifiers.get('protein_id', [''])[0]
                        if protein_id:  # 只添加有效的protein_id
                            features[accession].append(protein_id)
                
                print(f"进度: {i+1}/{len(accessions)} - 已下载 {accession}, 发现 {len(features[accession])} 个蛋白质")
                break  # 成功则跳出重试循环
                
            except Exception as e:
                print(f"下载 {accession} 失败 (尝试 {attempt+1}/{max_retries}): {e}")
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)  # 指数退避
                else:
                    print(f"跳过 {accession}")
        
        # 控制请求速率
        time.sleep(0.2)
    
    return features

# 批量下载蛋白质信息并边下载边保存
def download_protein_batch_with_save(protein_mapping, batch_size=50, save_size=100):
    """
    批量下载蛋白质信息，边下载边保存
    protein_mapping: {基因组Accession: [protein_id列表]} 的字典
    batch_size: 每批下载数量（NCBI限制最多50-100）
    save_size: 每保存一个文件的记录数
    """
    # 创建保存目录
    os.makedirs("./data/raw/protein", exist_ok=True)
    
    # 构建 (genome_accession, protein_id) 对列表
    protein_pairs = []
    for genome_accession, protein_ids in protein_mapping.items():
        for protein_id in protein_ids:
            if protein_id and protein_id.strip():
                protein_pairs.append((genome_accession, protein_id))
    
    if not protein_pairs:
        print("没有有效的protein_id")
        return 0
    
    print(f"开始批量下载 {len(protein_pairs)} 个蛋白质...")
    
    base_timestamp = int(time.time())
    file_index = 0
    current_batch = []  # 当前待保存的批次
    total_downloaded = 0
    
    # 分批处理protein_pairs
    for batch_start in range(0, len(protein_pairs), batch_size):
        batch_pairs = protein_pairs[batch_start:batch_start + batch_size]
        batch_ids = [pair[1] for pair in batch_pairs]  # 提取protein_id列表
        
        # 重试机制
        max_retries = 3
        for attempt in range(max_retries):
            try:
                # 使用逗号连接多个ID
                ids_string = ",".join(batch_ids)
                handle = Entrez.efetch(db="protein", id=ids_string, rettype="gb", retmode="text")
                
                # 批量读取所有记录
                records = list(SeqIO.parse(handle, "genbank"))
                handle.close()
                
                # 创建protein_id到记录的映射
                record_map = {record.id: record for record in records}
                
                # 处理每条记录，保留基因组关联信息
                for genome_accession, protein_id in batch_pairs:
                    record = record_map.get(protein_id)
                    if record:
                        info = {
                            'genome_accession': genome_accession,  # 添加基因组ID
                            'protein_id': protein_id,
                            'description': record.description if record.description else '',
                            'organism': record.annotations.get('organism', ''),
                            'sequence': str(record.seq) if record.seq else '',
                            'length': len(record.seq) if record.seq else 0
                        }
                    else:
                        # 如果记录不存在，记录基本信息
                        info = {
                            'genome_accession': genome_accession,
                            'protein_id': protein_id,
                            'description': '',
                            'organism': '',
                            'sequence': '',
                            'length': 0
                        }
                        print(f"警告: 未找到蛋白质 {protein_id} (来自基因组 {genome_accession})")
                    
                    current_batch.append(info)
                    total_downloaded += 1
                    
                    # 达到保存阈值，立即保存
                    if len(current_batch) >= save_size:
                        df = pd.DataFrame(current_batch)
                        filename = f"./data/raw/protein/proteins_{base_timestamp}_{file_index+1:04d}.csv"
                        df.to_csv(filename, index=False, encoding='utf-8')
                        print(f"已保存: {filename} ({len(current_batch)} 条记录, 总进度: {total_downloaded}/{len(protein_pairs)})")
                        
                        # 重置当前批次
                        current_batch = []
                        file_index += 1
                
                print(f"批量下载完成: {len(batch_ids)} 个蛋白质 ({batch_start+1}-{batch_start+len(batch_ids)})")
                break  # 成功则跳出重试循环
                
            except Exception as e:
                print(f"批量下载失败 (尝试 {attempt+1}/{max_retries}): {e}")
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)
                else:
                    # 如果批量失败，降级为单个下载
                    print(f"降级为单个下载: {len(batch_ids)} 个蛋白质")
                    for genome_accession, protein_id in batch_pairs:
                        single_info = download_protein_single_fallback(genome_accession, protein_id)
                        if single_info:
                            current_batch.append(single_info)
                            total_downloaded += 1
                            
                            # 达到保存阈值，立即保存
                            if len(current_batch) >= save_size:
                                df = pd.DataFrame(current_batch)
                                filename = f"./data/raw/protein/proteins_{base_timestamp}_{file_index+1:04d}.csv"
                                df.to_csv(filename, index=False, encoding='utf-8')
                                print(f"已保存: {filename} ({len(current_batch)} 条记录, 总进度: {total_downloaded}/{len(protein_pairs)})")
                                
                                current_batch = []
                                file_index += 1
        
        # 批量下载后短暂休息
        time.sleep(0.3)
    
    # 保存最后剩余的数据
    if current_batch:
        df = pd.DataFrame(current_batch)
        filename = f"./data/raw/protein/proteins_{base_timestamp}_{file_index+1:04d}.csv"
        df.to_csv(filename, index=False, encoding='utf-8')
        print(f"已保存最后批次: {filename} ({len(current_batch)} 条记录, 总进度: {total_downloaded}/{len(protein_pairs)})")
    
    print(f"批量下载完成！共下载 {total_downloaded} 个蛋白质信息，保存为 {file_index + (1 if current_batch else 0)} 个文件")
    return total_downloaded

# 单个下载的降级方案
def download_protein_single_fallback(genome_accession, protein_id):
    """单个蛋白质下载（作为降级方案），保留基因组关联信息"""
    max_retries = 2
    for attempt in range(max_retries):
        try:
            handle = Entrez.efetch(db="protein", id=protein_id, rettype="gb", retmode="text")
            record = SeqIO.read(handle, "genbank")
            handle.close()
            
            info = {
                'genome_accession': genome_accession,  # 添加基因组ID
                'protein_id': protein_id,
                'description': record.description if record.description else '',
                'organism': record.annotations.get('organism', ''),
                'sequence': str(record.seq) if record.seq else '',
                'length': len(record.seq) if record.seq else 0
            }
            return info
            
        except Exception as e:
            print(f"下载 {protein_id} (来自 {genome_accession}) 失败 (尝试 {attempt+1}/{max_retries}): {e}")
            if attempt < max_retries - 1:
                time.sleep(1)
    
    # 返回基本信息，至少保留基因组关联
    return {
        'genome_accession': genome_accession,
        'protein_id': protein_id,
        'description': '',
        'organism': '',
        'sequence': '',
        'length': 0
    }

def download_protein_single(protein_id):
    """保持原函数名，但调用批量下载的兼容接口（实际不使用）"""
    return download_protein_single_fallback("", protein_id)

def download_protein_multithread(protein_ids={}, workers=4):
    """
    使用批量下载替代多线程，边下载边保存
    protein_ids: {基因组ID: [protein_id列表]} 的字典
    workers参数保留但不再使用（批量下载更高效）
    """
    if not protein_ids:
        print("没有有效的protein_id")
        return
    
    # 使用批量下载并边下载边保存（每批50个，每100条保存一次）
    batch_size = 50
    save_size = SAVE_BATCH  # 每100条保存一次
    
    total_downloaded = download_protein_batch_with_save(protein_ids, batch_size, save_size)
    print(f"所有蛋白质信息下载完成，共 {total_downloaded} 条")

def main():
    limit = input("请输入每次获取的Accession数量（默认全部）: ")
    limit = int(limit) if limit else None
    
    offset = input("请输入获取的起始位置（默认0）: ")
    offset = int(offset) if offset else 0

    workers = input("请输入线程数（默认4）: ")
    workers = int(workers) if workers else 4

    accessions = get_accessions(limit=limit, offset=offset)
    print(f"共获取到 {len(accessions)} 个条目")
    
    # 提取蛋白id，返回 {accession: [protein_ids]} 的字典
    records = download_genbank_features(accessions=accessions)
    print(f"成功下载 {len(records)} 个GenBank记录")
    
    # 统计蛋白质总数
    total_proteins = sum(len(pids) for pids in records.values())
    print(f"共发现 {total_proteins} 个蛋白质")

    # 下载蛋白信息（边下载边保存，包含基因组关联）
    download_protein_multithread(protein_ids=records, workers=workers)

if __name__ == "__main__":
    main()