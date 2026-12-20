import logging
import pandas as pd
import glob
import os
import re
import time
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool  # 关键：不使用连接池

# MySQL数据库配置
MYSQL_CONFIG = {
    'host': 'localhost',
    'port': 3306,
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb',
    'charset': 'utf8mb4',
}

# 表名配置
TABLE_CONFIG = {
    'genome_virus': 'genome_bacteria',           # 主表名（用于检查）
    'genome_feature_prefix': 'dti_20_',         # 特征表前缀
    'max_records_per_table': 10000000,            # 每张表最大记录数限制
}

# 错误日志配置
ERROR_LOG = './data/log/import.log'
SKIP_ON_ERROR = True
MAX_RETRIES = 2          # 每个批次最多重试次数
RETRY_DELAY_SECONDS = 3  # 重试间隔

logging.basicConfig(
    filename=ERROR_LOG,
    level=logging.ERROR,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)

def create_new_engine():
    """创建一个全新的数据库引擎（不使用连接池，每次都是独立连接）"""
    return create_engine(
        f"mysql+pymysql://{MYSQL_CONFIG['user']}:{MYSQL_CONFIG['password']}@{MYSQL_CONFIG['host']}:{MYSQL_CONFIG['port']}/{MYSQL_CONFIG['database']}?charset={MYSQL_CONFIG['charset']}",
        poolclass=NullPool,
        echo=False
    )

def table_exists(engine, table_name):
    """检查表是否存在（使用给定的引擎）"""
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = :db AND table_name = :table"),
            {"db": MYSQL_CONFIG['database'], "table": table_name}
        )
        return result.fetchone() is not None

def get_table_count(engine, table_name):
    """获取表的记录数（调用前需保证表存在）"""
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT COUNT(*) FROM `{table_name}`")).scalar()

def save(save_file='./downloads', mode='replace', batch_size=100, limit=None):
    """
    保存CSV文件到MySQL数据库
    每批写入前检查当前表行数，若已达上限则自动切换到下一张表（序号递增）
    """
    csv_files = glob.glob(os.path.join(save_file, '*.csv'))
    print(f"找到 {len(csv_files)} 个CSV文件")
    
    if limit is not None and limit > 0:
        csv_files = csv_files[:limit]
        print(f"限制处理数量为 {limit} 个文件，实际将处理 {len(csv_files)} 个")
    
    if not csv_files:
        print("没有找到CSV文件")
        return

    # ---------- 初始化检查：主表是否存在 ----------
    init_engine = create_new_engine()
    try:
        with init_engine.connect() as conn:
            result = conn.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = :db AND table_name = :table"),
                {"db": MYSQL_CONFIG['database'], "table": TABLE_CONFIG['genome_virus']}
            )
            if not result.fetchone():
                print(f"错误：{TABLE_CONFIG['genome_virus']}表不存在，请先创建该表。")
                return
    finally:
        init_engine.dispose()

    # ---------- 获取现有特征表，确定初始表 ----------
    feature_prefix = TABLE_CONFIG['genome_feature_prefix']
    max_records = TABLE_CONFIG['max_records_per_table']
    
    meta_engine = create_new_engine()
    try:
        with meta_engine.connect() as conn:
            result = conn.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = :db AND table_name LIKE :prefix"),
                {"db": MYSQL_CONFIG['database'], "prefix": f'{feature_prefix}%'}
            )
            existing_tables = [row[0] for row in result]
    finally:
        meta_engine.dispose()
    
    def get_table_num(table_name):
        match = re.search(rf'{re.escape(feature_prefix)}(\d+)$', table_name)
        return int(match.group(1)) if match else 0
    
    existing_tables.sort(key=get_table_num)
    
    current_table = None
    if existing_tables:
        # 从最大的表开始向前查找第一个未满的表
        for tbl in reversed(existing_tables):
            cnt_engine = create_new_engine()
            try:
                cnt = get_table_count(cnt_engine, tbl)
            finally:
                cnt_engine.dispose()
            if cnt < max_records:
                current_table = tbl
                print(f"找到未满的表 {tbl}，当前行数 {cnt}，将作为初始表")
                break
        if current_table is None:
            # 所有表都满了，创建新表（最大序号+1）
            max_num = get_table_num(existing_tables[-1]) if existing_tables else 0
            next_num = max_num + 1
            current_table = f"{feature_prefix}{next_num}"
            print(f"所有现有表均已满，将创建新表 {current_table}")
    else:
        current_table = f"{feature_prefix}1"
        print(f"没有找到特征表，将创建新表 {current_table}")

    # ---------- 分批处理CSV文件 ----------
    total_processed_files = 0
    for i in range(0, len(csv_files), batch_size):
        batch_files = csv_files[i:i + batch_size]
        
        # ----- 批次开始时检查当前表是否已满，若满则切换到新表 -----
        check_engine = create_new_engine()
        try:
            if table_exists(check_engine, current_table):
                current_count = get_table_count(check_engine, current_table)
                if current_count >= max_records:
                    # 当前表已满，递增序号创建新表
                    current_num = get_table_num(current_table)
                    next_num = current_num + 1
                    new_table = f"{feature_prefix}{next_num}"
                    print(f"当前表 {current_table} 行数 {current_count} 已达限制 {max_records}，将切换到新表 {new_table}")
                    current_table = new_table
            else:
                # 表不存在（首次使用的新表名），直接使用，无需切换
                print(f"当前表 {current_table} 尚未创建，将作为新表使用")
        finally:
            check_engine.dispose()
        
        print(f"\n正在处理第 {i // batch_size + 1} 批，共 {len(batch_files)} 个文件")
        print(f"目标表名: {current_table}")

        # 读取并合并CSV
        dfs = []
        for csv_file in batch_files:
            try:
                df = pd.read_csv(csv_file)
                dfs.append(df)
                print(f"  读取文件: {os.path.basename(csv_file)}，包含 {len(df)} 行数据")
            except Exception as e:
                print(f"  读取文件失败 {csv_file}: {e}")
        if not dfs:
            print("  本批次没有成功读取的文件，跳过")
            continue

        combined_df = pd.concat(dfs, ignore_index=True)
        print(f"  合并后共 {len(combined_df)} 行数据，{len(combined_df.columns)} 列")
        print(f"  列名: {list(combined_df.columns)}")

        # 写入数据库（带重试机制）
        success = False
        for attempt in range(1, MAX_RETRIES + 1):
            batch_engine = create_new_engine()
            try:
                # 检查表是否存在，决定使用 replace（新建）还是 append（追加）
                tbl_exists = table_exists(batch_engine, current_table)
                if not tbl_exists:
                    combined_df.to_sql(current_table, batch_engine, if_exists='replace', index=False)
                    print(f"  创建表 {current_table}，插入 {len(combined_df)} 条数据")
                else:
                    combined_df.to_sql(current_table, batch_engine, if_exists='append', index=False)
                    print(f"  向表 {current_table} 追加 {len(combined_df)} 条数据")
                
                # 写入成功，删除源文件（取消注释以启用）
                # for csv_file in batch_files:
                #     try:
                #         os.remove(csv_file)
                #     except Exception as e:
                #         print(f"  删除文件失败 {csv_file}: {e}")
                
                total_processed_files += len(batch_files)
                print(f"  累计已处理 {total_processed_files}/{len(csv_files)} 个文件")
                success = True
                break  # 成功则跳出重试循环
            
            except Exception as e:
                print(f"  第 {attempt} 次写入失败: {e}")
                logging.error(f"批次文件: {batch_files}\n目标表: {current_table}\n错误详情: {e}\n{'='*60}")
                batch_engine.dispose()
                
                if attempt < MAX_RETRIES:
                    print(f"  等待 {RETRY_DELAY_SECONDS} 秒后重试...")
                    time.sleep(RETRY_DELAY_SECONDS)
                else:
                    print(f"  已达到最大重试次数，跳过该批次。错误记录于 {ERROR_LOG}")
                    if not SKIP_ON_ERROR:
                        print("SKIP_ON_ERROR 为 False，停止导入。")
                        return
            finally:
                batch_engine.dispose()
        
        if not success:
            print(f"  批次处理失败，已跳过。")

    print("\n所有批次处理完成")
    print(f"共处理了 {total_processed_files} 个文件")

    # 最终汇总
    final_engine = create_new_engine()
    try:
        with final_engine.connect() as conn:
            result = conn.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = :db AND table_name LIKE :prefix ORDER BY table_name"),
                {"db": MYSQL_CONFIG['database'], "prefix": f'{feature_prefix}%'}
            )
            batch_tables = [row[0] for row in result]
        print(f"\n最终存在的批次表: {batch_tables}")
    finally:
        final_engine.dispose()

if __name__ == '__main__':
    # 确保已安装 pymysql: pip install pymysql
    save(save_file='E:/data/dti/nbi/nbi_clean', mode='replace', batch_size=100, limit=50000)