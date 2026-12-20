from sqlalchemy import create_engine, MetaData, Table, select
import os

# 输出文件路径（注意：是文件，不是目录）
OUTPUT_FILE = 'D:/projects/LSmicro/fasta/amr_protein.fasta'
os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)  # 确保目录存在

BATCH_SIZE = 100000  # 每批读取的行数

engine = create_engine("mysql+pymysql://root:wjt020713@localhost/apdb_temp")
metadata = MetaData()
amr_seq = Table('amr_seq', metadata, autoload_with=engine)

# 连接数据库，并打开输出文件（一次性打开，全程写入）
with engine.connect() as conn, open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
    offset = 0
    while True:
        # 分批查询：按 new_amr_id 排序，确保分页稳定
        stmt = (
            select(amr_seq.c.new_amr_id, amr_seq.c.predicted_protein)
            .where(amr_seq.c.new_amr_id.isnot(None))
            .order_by(amr_seq.c.new_amr_id)
            .limit(BATCH_SIZE)
            .offset(offset)
        )
        rows = conn.execute(stmt).fetchall()
        if not rows:  # 无数据，结束循环
            break
        
        # 将本批数据写入文件（追加在文件末尾，因为文件处于打开状态）
        for row in rows:
            f.write(f">{row.new_amr_id}\n")
            f.write(f"{row.predicted_protein}\n")
        print("批次导入完成")
        
        offset += BATCH_SIZE  # 偏移量增加