import mysql.connector
import pandas as pd
from Bio import Entrez
import json
import time
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

# 连接到MySQL数据库
MYSQL_CONFIG = {
    'host': 'localhost',
    'port': 3306,
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb',
    'charset': 'utf8mb4'
}

engine = create_engine(
    'mysql+mysqlconnector://root:wjt020713@localhost/apdb',
    pool_size=10,           # 连接池大小（常驻连接）
    max_overflow=20,        # 最大溢出连接（临时连接）
    pool_recycle=3600,      # 连接回收时间（秒）
    pool_pre_ping=True      # 自动检测连接是否有效（推荐）
)

Entrez.email = "1097205007@qq.com"

# 文件名
FILEPATH = './data/genome_virus_new_202604131114.csv'
OUTPUT_FILE = './data/genome_bacteria_new_202604130924.csv'

# 清理Genome ID并模仿它创建新ID作为主键
def create_new_id(df: pd.DataFrame) -> pd.DataFrame:
    df_sorted = df.sort_values(by='NCBI Taxon ID', ascending=True).copy()
    
    # 使用 groupby + cumcount 生成分组序号
    df_sorted['id'] = df_sorted.groupby('NCBI Taxon ID').cumcount() + 1
    df_sorted['id'] = df_sorted['NCBI Taxon ID'].astype(str) + '.' + df_sorted['id'].astype(str)
    
    return df_sorted

def search_ncbi(id):
    time.sleep(0.4)
    
    try:
        # 搜索
        with Entrez.esearch(db="assembly", term=id) as handle:
            record = Entrez.read(handle)
        
        if not record['Count']:
            return None
        
        # 获取第一个ID
        gb_id = record['IdList'][0]
        
        # 获取uid
        with Entrez.efetch(db="assembly", id=gb_id, rettype="docsum", retmode="json") as handle:
            data = json.load(handle)['result']
        
        uid = data['uids'][0]
        return data[uid]['assemblyaccession']
        
    except Exception as e:
        print(f"Error processing accession {id}: {e}")
        return None

def Assembly_Accession(df: pd.DataFrame):
    for index, row in df.iterrows():
        if pd.isna(row['Assembly Accession']):
            accession = str(row['GenBank Accessions'])
            if ',' in accession:
                accession = [acc.strip() for acc in accession.split(',')][0]
            
            row['Assembly Accession'] = search_ncbi(accession)
            print(f'{row['GenBank Accessions']}处理完毕')

    return df


            
if __name__ == "__main__":
    df = pd.read_csv(FILEPATH)
    df = create_new_id(df)

    batch_size = 1000  # 每批插入的行数
    total_rows = len(df)
    success_batches = 0

    with engine.begin() as conn:        
        # 创建新表（使用第一行数据推断结构）
        # 方法1：先创建空表结构
        df.iloc[:0].to_sql(
            name='genome_virus_new',
            con=conn,
            if_exists='replace',
            index=False
        )
        
        # 分批插入数据
        for start in range(0, total_rows, batch_size):
            end = min(start + batch_size, total_rows)
            batch_df = df.iloc[start:end]
            
            # 插入当前批次
            batch_df.to_sql(
                name='genome_virus_new',
                con=conn,
                if_exists='append',  # 注意使用 append
                index=False
            )
            
            success_batches += 1
            print(f"已插入批次 {success_batches}: 行 {start} 到 {end-1}")

    print(f"完成！共插入 {total_rows} 行，分 {success_batches} 批")