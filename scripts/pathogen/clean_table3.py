import pymysql
import pandas as pd
import numpy as np

# ========== 配置区域（请修改为实际值）==========
DB_CONFIG = {
    'host': 'localhost',
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb',
    'charset': 'utf8mb4'
}
TABLE_NAME = 'bacteria'                 # 数据库表名
HOST_TAXON_COL = 'Host Taxon ID'       # 表中存储 Host Taxon ID 的列名（与 df 列名一致）
# ============================================

def assign_strain_ids_by_count(df, host_taxon_col='Host Taxon ID'):
    """
    根据数据库表中每个 Host Taxon ID 的现有记录总数，
    为 df 分配新的 Strain ID（格式：HostTaxonID.序号）。
    """
    # 1. 连接数据库，统计每个 taxon ID 的总记录数
    conn = pymysql.connect(**DB_CONFIG)
    cursor = conn.cursor()
    query = f"SELECT {HOST_TAXON_COL}, COUNT(*) FROM {TABLE_NAME} GROUP BY {HOST_TAXON_COL}"
    cursor.execute(query)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()

    # 构建 taxon -> 现有记录数的映射
    count_map = {}
    for taxon, cnt in rows:
        taxon_str = str(taxon)
        count_map[taxon_str] = cnt

    # 2. 为 df 中的每一行分配新序号
    # current_offset 记录每个 taxon 在 df 中已经分配的次数（从0开始）
    current_offset = {taxon: 0 for taxon in count_map.keys()}
    strain_ids = []
    for _, row in df.iterrows():
        taxon = str(row[host_taxon_col]) if pd.notna(row[host_taxon_col]) else None
        if taxon is None:
            strain_ids.append(np.nan)
            continue
        
        # 该 taxon 的现有记录总数
        base_count = count_map.get(taxon, 0)
        # 当前行在该 taxon 组内的偏移（第几次出现）
        offset = current_offset.get(taxon, 0)
        # 新序号 = 现有记录总数 + 偏移 + 1
        new_num = base_count + offset + 1
        strain_ids.append(f"{taxon}.{new_num}")
        
        # 更新该 taxon 的偏移量（为下一行准备）
        current_offset[taxon] = offset + 1

    df['Strain ID'] = strain_ids
    return df

# 使用示例
# df = assign_strain_ids_by_count(df)