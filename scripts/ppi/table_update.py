import pymysql

conn = pymysql.connect(
    host='localhost',
    user='root',
    password='wjt020713',
    database='apdb_temp',
    charset='utf8mb4',
    autocommit=False   # 手动控制事务
)
cursor = conn.cursor()

batch_size = 10000     # 根据服务器能力调整，建议1万~5万
min_id = 0
max_id = None

# 先获取amr表的最大主键id
cursor.execute("SELECT MAX(ppi_id) FROM ppi")
max_id = cursor.fetchone()[0]
if max_id is None:
    exit(0)

while min_id < max_id:
    # 更新一批：amr_id 在 (min_id, min_id+batch_size] 范围内，且protein_id为NULL
    update_sql = """
        UPDATE ppi_temp v
        INNER JOIN protein p 
            on p.ppi_id = v.prot2_id 
        SET v.protein_2_id = p.protein_id
        WHERE v.protein_2_id IS NULL
          AND v.ppi_id > %s 
          AND v.ppi_id <= %s
    """
    upper = min_id + batch_size
    cursor.execute(update_sql, (min_id, upper))
    conn.commit()
    
    updated = cursor.rowcount
    print(f"已更新 id {min_id} ~ {upper}, 影响行数: {updated}")
    
    min_id = upper

cursor.close()
conn.close()