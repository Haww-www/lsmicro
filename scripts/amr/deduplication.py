import os
import json
import mysql.connector
from mysql.connector import Error
from glob import glob

# ========== 配置区域 ==========
# 存放下载的 JSON 报告文件的目录
INPUT_DIR = "D:/APDB/data/raw/amr/new"

# MySQL 连接参数
DB_CONFIG = {
    'host': 'localhost',
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb',
    'charset': 'utf8mb4'
}

# 要检查的表名（存放基因组主信息的表）
TABLE_NAME = "bacteria"

# 是否将删除的文件移动到备份目录（而不是彻底删除）
BACKUP_DIR = None   # 若设为路径如 "D:/APDB/data/duplicates_backup"，则移动而非删除
# ============================

def get_accession_from_file(file_path):
    """从 JSON 文件中提取 accession 字段"""
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        # 根据实际 JSON 结构提取 accession
        # 如果文件是 {"reports": [{"accession": "..."}]} 格式
        if 'reports' in data and len(data['reports']) > 0:
            return data['reports'][0].get('accession')
        # 如果是直接包含 accession 的字典
        elif 'accession' in data:
            return data['accession']
        else:
            print(f"警告: 文件 {file_path} 中未找到 accession 字段")
            return None
    except Exception as e:
        print(f"读取文件失败 {file_path}: {e}")
        return None

def accession_exists_in_db(accession, cursor):
    """检查数据库中是否存在该 accession"""
    query = f"SELECT 1 FROM {TABLE_NAME} WHERE `Assembly Accession` = %s LIMIT 1"
    cursor.execute(query, (accession,))
    return cursor.fetchone() is not None

def delete_or_move_file(file_path, accession):
    """删除文件或移动到备份目录"""
    try:
        if BACKUP_DIR:
            os.makedirs(BACKUP_DIR, exist_ok=True)
            dest = os.path.join(BACKUP_DIR, os.path.basename(file_path))
            # 如果目标已存在，添加后缀避免覆盖
            counter = 1
            while os.path.exists(dest):
                name, ext = os.path.splitext(os.path.basename(file_path))
                dest = os.path.join(BACKUP_DIR, f"{name}_dup{counter}{ext}")
                counter += 1
            os.rename(file_path, dest)
            print(f"移动重复文件: {file_path} -> {dest}")
        else:
            os.remove(file_path)
            print(f"删除重复文件: {file_path}")
    except Exception as e:
        print(f"处理文件失败 {file_path}: {e}")

def main():
    # 获取所有 JSON 文件（可根据实际扩展名调整）
    json_files = glob(os.path.join(INPUT_DIR, "*.json")) + glob(os.path.join(INPUT_DIR, "*.txt"))
    if not json_files:
        print(f"在 {INPUT_DIR} 中未找到 JSON/TXT 文件")
        return

    # 连接数据库
    try:
        conn = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor()
    except Error as e:
        print(f"数据库连接失败: {e}")
        return

    for file_path in json_files:
        accession = get_accession_from_file(file_path)
        if not accession:
            continue
        print(f"检查 {accession} ...")
        if accession_exists_in_db(accession, cursor):
            print(f"数据库已存在 {accession}，将删除本地文件")
            delete_or_move_file(file_path, accession)
        else:
            print(f"{accession} 为新记录，保留文件")

    cursor.close()
    conn.close()
    print("处理完成")

if __name__ == "__main__":
    main()