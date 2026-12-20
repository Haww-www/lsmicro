import pandas as pd
from sqlalchemy import create_engine, text

# ---------------------------
# 1. 读取 .fai 文件
# ---------------------------
fai_path = r"D:\projects\LSmicro\fasta\pro_1149615\amr_protein.fasta.fai"

df = pd.read_csv(
    fai_path,
    sep="\t",
    header=None,
    usecols=[0, 1, 2],          # 只用前三列
    names=["amr_id", "pro_len", "pro_offset"],
    dtype={"amr_id": str, "pro_len": int, "pro_offset": int}
)

print(f"共读取 {len(df)} 行数据")
print(df.head())

# ---------------------------
# 2. 连接数据库
# ---------------------------
engine = create_engine("mysql+pymysql://root:wjt020713@localhost/new_micro")

# ---------------------------
# 3. 批量 UPDATE
# ---------------------------
update_sql = text("""
    UPDATE amr_zoonosis
    SET protein_len = :pro_len,
        pro_offset = :pro_offset
    WHERE amr_id = :amr_id
""")

# 转成 list[dict] 传给 executemany
records = df.to_dict(orient="records")

with engine.begin() as conn:
    conn.execute(update_sql, records)

print(f"已更新 {len(records)} 条记录到 amr_zoonosis 表")