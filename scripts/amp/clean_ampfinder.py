import pandas as pd
from sqlalchemy import create_engine
import glob
import os

engine = create_engine(
    'mysql+mysqlconnector://root:wjt020713@localhost/apdb',
    pool_size=10,
    max_overflow=20,
    pool_recycle=3600,
    pool_pre_ping=True
)
TABLE = 'genome_bacteria'


def clean(file, batch):
    print(f'开始处理: {file}')
    df = pd.read_table(f'./data/raw/vf/{batch}/{file}.tsv')

    if not df.shape[0]:
        return

    query = f"""
        SELECT `GenBank Accessions`, `Assembly Accession` 
        FROM {TABLE} 
        WHERE `GenBank Accessions` like '%{file.split('.')[0]}%'
        OR `Assembly Accession` like '%{file.split('.')[0]}%'
    """
    mapping = pd.read_sql(query, engine)

    # 指定左右连接键
    if len(mapping['GenBank Accessions']) > 0:
        df['GenBank Accessions'] = mapping['GenBank Accessions'].iloc[0]
    else:
        df['GenBank Accessions'] = None  # 或 '' 或默认值

    if len(mapping['Assembly Accession']) > 0:
        df['Assembly Accession'] = mapping['Assembly Accession'].iloc[0]
    else:
        df['Assembly Accession'] = None

    # 删除指定的列
    columns_to_drop = [
        'Protein id', 'Scope', 'Subtype', 'Class', 'Subclass', 'Method',
        'Reference sequence length', 'Alignment length'
    ]
    columns_to_drop = [col for col in columns_to_drop if col in df.columns]
    df = df.drop(columns=columns_to_drop)

    # 只保留毒力因子
    df = df[df['Type'] == 'VIRULENCE']

    # 保存
    df.to_csv(f'./data/clean/vf/{file.split('.')[0]}.csv', index=False)

    

batch_dirs = glob.glob("./data/raw/vf/batch_*/")

for batch_path in batch_dirs:
    # 提取 file_name（目录名）
    file_name = os.path.basename(os.path.normpath(batch_path))
    
    # 执行您的命令
    files = glob.glob(f"./data/raw/vf/{file_name}/*.tsv")
    files = [os.path.basename(file) for file in files]
    files = [os.path.splitext(file)[0] for file in files]
    
    for file in files:
        clean(file, file_name)