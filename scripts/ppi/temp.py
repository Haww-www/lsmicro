# 读取mysql中lsmicro.ppi的数据，将除了主键之外的数据导入表结构相同的lsmicro.ppi_temp
import pymysql

# ================= 配置区域 =================
# 请根据你的实际数据库信息修改以下配置
DB_CONFIG = {
    'host': '127.0.0.1',      # 数据库地址
    'port': 3306,             # 端口
    'user': 'root',           # 用户名
    'password': 'wjt020713', # 密码（请替换为真实的密码）
    'database': 'lsmicro',    # 数据库名
    'charset': 'utf8mb4'
}

SOURCE_TABLE = 'ppi'          # 原表名
TARGET_TABLE = 'ppi_temp'     # 目标表名
BATCH_SIZE = 20000            # 每次读取和插入的数据量（可根据内存情况调整）
# ============================================

def get_insert_columns(cursor, table_name):
    """
    获取表中除了主键之外的所有列名
    """
    cursor.execute(f"SHOW COLUMNS FROM `{table_name}`")
    columns = cursor.fetchall()
    # 过滤掉 Key 为 'PRI' 的主键列
    non_pk_cols = [col['Field'] for col in columns if col['Key'] != 'PRI']
    return non_pk_cols

def transfer_data():
    # 使用 SSCursor (服务端游标) 读取数据，避免一次性加载到内存
    read_conn = pymysql.connect(**DB_CONFIG, cursorclass=pymysql.cursors.SSCursor)
    # 普通连接用于写入数据
    write_conn = pymysql.connect(**DB_CONFIG, cursorclass=pymysql.cursors.DictCursor)
    
    try:
        # 1. 获取需要插入的列（排除主键）
        with write_conn.cursor() as temp_cursor:
            insert_cols = get_insert_columns(temp_cursor, SOURCE_TABLE)
            
        if not insert_cols:
            print("错误：未找到需要插入的非主键列！")
            return

        # 构造 SQL 语句
        cols_str = ", ".join(f"`{col}`" for col in insert_cols)
        placeholders = ", ".join(["%s"] * len(insert_cols))
        
        select_sql = f"SELECT {cols_str} FROM `{SOURCE_TABLE}`"
        insert_sql = f"INSERT INTO `{TARGET_TABLE}` ({cols_str}) VALUES ({placeholders})"

        print(f"开始从 {SOURCE_TABLE} 导入数据到 {TARGET_TABLE}...")
        print(f"排除的主键列，实际插入的列: {cols_str}")

        # 2. 执行查询（流式读取）
        with read_conn.cursor() as read_cursor:
            read_cursor.execute(select_sql)
            
            total_inserted = 0
            while True:
                # 每次读取 BATCH_SIZE 条数据
                rows = read_cursor.fetchmany(BATCH_SIZE)
                if not rows:
                    break
                
                # 3. 批量插入到目标表
                with write_conn.cursor() as write_cursor:
                    # 这里的 rows 是元组的列表，直接传给 executemany
                    write_cursor.executemany(insert_sql, rows)
                    write_conn.commit()
                
                total_inserted += len(rows)
                print(f"已成功插入 {total_inserted} 条数据...")

        print(f"数据导入完成！共插入 {total_inserted} 条数据。")

    except Exception as e:
        write_conn.rollback() # 发生错误时回滚
        print(f"数据导入过程中发生错误: {e}")
    finally:
        # 关闭所有连接
        read_conn.close()
        write_conn.close()
        print("数据库连接已关闭。")

if __name__ == '__main__':
    transfer_data()