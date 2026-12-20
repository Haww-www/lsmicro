import pymysql
from pymysql.cursors import DictCursor

# 源数据库配置（apdb）
SOURCE_DB = {
    'host': 'localhost',
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb',
    'charset': 'utf8mb4',
    'cursorclass': DictCursor
}

# 目标数据库配置（可以是同一个库，也可以不同，这里假设也是apdb）
TARGET_DB = {
    'host': 'localhost',
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb_temp',
    'charset': 'utf8mb4',
    'cursorclass': DictCursor
}

BATCH_SIZE = 10000

def main():
    src_conn = pymysql.connect(**SOURCE_DB)
    tgt_conn = pymysql.connect(**TARGET_DB)

    try:
        src_cursor = src_conn.cursor()
        tgt_cursor = tgt_conn.cursor()

        # 确保目标表存在（如果不存在则创建）
        create_table_sql = """
        CREATE TABLE IF NOT EXISTS `amr` (
            `amr_id` VARCHAR(50) PRIMARY KEY,
            `orf_id` varchar(50),
            `contig` varchar(50),
            `start` bigint DEFAULT NULL,
            `end` bigint DEFAULT NULL,
            `orientation` char(1),
            `cut_off` varchar(20),
            `best_hit_aro` varchar(20),
            `best_identities` double DEFAULT NULL,
            `percentage` double,
            `aro` bigint DEFAULT NULL,
            `model_type` varchar(50),
            `drug_class` varchar(200),
            `resistance_mechanism` varchar(100),
            `amr_gene_family` varchar(200),
            `antibiotic` text
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """
        tgt_cursor.execute(create_table_sql)
        tgt_conn.commit()

        # 统计源表总行数
        src_cursor.execute("SELECT COUNT(*) AS cnt FROM `amr_fin_2`")
        total_rows = src_cursor.fetchone()['cnt']
        print(f"源表共有 {total_rows} 行数据，将分批导入（每批 {BATCH_SIZE} 行）")

        offset = 0
        batch_num = 0
        while True:
            # 分批查询源表，注意列名要与源表实际字段完全一致（反引号括起来）
            select_sql = """
                SELECT 
                    `AMR ID` AS amr_id,
                    `ORF_ID` AS orf_id,
                    `Contig` AS contig,
                    `Start` AS start,
                    `Stop` AS end,
                    `Orientation` AS orientation,
                    `Cut_Off` AS cut_off,
                    `Best_Hit_ARO` AS best_hit_aro,
                    `Best_Identities` AS best_identities,
                    `Percentage Length of Reference Sequence` AS percentage,
                    `ARO` AS aro,
                    `Model_type` AS model_type,
                    `Drug Class` AS drug_class,
                    `Resistance Mechanism` AS resistance_mechanism,
                    `AMR Gene Family` AS amr_gene_family,
                    `Antibiotic` AS antibiotic
                FROM amr_fin_2
                LIMIT %s OFFSET %s
            """
            src_cursor.execute(select_sql, (BATCH_SIZE, offset))
            rows = src_cursor.fetchall()
            if not rows:
                break

            # 准备插入数据：将每行转换为元组，顺序与目标表列一致
            insert_data = []
            for row in rows:
                insert_data.append((
                    row['amr_id'],
                    row['orf_id'],
                    row['contig'],
                    row['start'],
                    row['end'],
                    row['orientation'],
                    row['cut_off'],
                    row['best_hit_aro'],
                    row['best_identities'],
                    row['percentage'],
                    row['aro'],
                    row['model_type'],
                    row['drug_class'],
                    row['resistance_mechanism'],
                    row['amr_gene_family'],
                    row['antibiotic']
                ))

            # 批量插入，使用 INSERT IGNORE 避免主键冲突导致失败
            insert_sql = """
                INSERT IGNORE INTO `amr` (
                    `amr_id`, `orf_id`, `contig`, `start`, `end`, `orientation`,
                    `cut_off`, `best_hit_aro`, `best_identities`, `percentage`,
                    `aro`, `model_type`, `drug_class`, `resistance_mechanism`,
                    `amr_gene_family`, `antibiotic`
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            tgt_cursor.executemany(insert_sql, insert_data)
            tgt_conn.commit()

            batch_num += 1
            offset += BATCH_SIZE
            print(f"已处理批次 {batch_num}，本批 {len(rows)} 行，累计 {offset} / {total_rows}")

        print("所有数据导入完成！")

    except Exception as e:
        print(f"发生错误：{e}")
        tgt_conn.rollback()
    finally:
        src_cursor.close()
        src_conn.close()
        tgt_cursor.close()
        tgt_conn.close()

if __name__ == "__main__":
    main()