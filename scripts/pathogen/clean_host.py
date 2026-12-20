#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
根据 Host Name 和 Host Common Name 补全缺失的 Host Scientific Name 和 Host Taxon ID，
并删除不属于目标物种（猪、鸡、牛、羊）的行。
支持通过 TABLE_NAME 变量处理不同表格。
"""

import re
import mysql.connector
from mysql.connector import Error

# ==================== 需要人工修改的变量 ====================
# MySQL 连接配置
DB_HOST = "localhost"
DB_USER = "root"
DB_PASSWORD = "wjt020713"
DB_DATABASE = "apdb"
DB_PORT = 3306

# 要处理的表名（可多次运行修改此变量处理不同表）
TABLE_NAME = "genome_bacteria"

# 目标物种的 Taxon ID 及其对应的 Scientific Name
# 只有这些物种会被保留，其他行将被删除
TARGET_SPECIES = {
    9031: "Gallus gallus",          # 鸡
    9825: "Sus scrofa domesticus",  # 家猪
    9913: "Bos taurus",             # 牛
    9940: "Ovis aries",             # 绵羊
    9925: "Capra hircus"            # 山羊
}

# 关键词匹配规则（按优先级从高到低排列）
# 每条规则格式: (regex_pattern, (taxon_id, scientific_name))
# 顺序很重要，先匹配到的规则生效
KEYWORD_RULES = [
    # 鸡
    (r"\b(chicken|hen|broiler|layer|gallus|fowl|poultry|egg|cef|embryonated)\b", (9031, "Gallus gallus")),
    (r"\b(silkie|cochin|qingyuan|taihang|aseel|brahma)\b", (9031, "Gallus gallus")),
    # 猪
    (r"\b(pig|swine|porcine|sus scrofa|wild boar|sow|farrow|weaner|piglet)\b", (9825, "Sus scrofa domesticus")),
    # 牛
    (r"\b(cow|cattle|bovine|bos taurus|calf|heifer|bull|dairy|beef|holstein|jersey)\b", (9913, "Bos taurus")),
    # 绵羊
    (r"\b(sheep|ovis aries|lamb|ewe|ram|mutton)\b", (9940, "Ovis aries")),
    # 山羊
    (r"\b(goat|capra hircus|kid|billy|nanny)\b", (9925, "Capra hircus")),
]

# 是否开启调试日志（打印每次更新和删除的详细信息）
DEBUG = True
# ============================================================

def get_db_connection():
    """创建数据库连接"""
    return mysql.connector.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_DATABASE,
        port=DB_PORT
    )

def infer_species(host_name, host_common_name):
    """根据 Host Name 和 Host Common Name 推断物种，返回 (taxon_id, scientific_name) 或 None"""
    # 合并两列，优先使用 Host Name，若为空则使用 Common Name，两者都非空则拼接
    combined = ""
    if host_name and str(host_name).strip():
        combined += str(host_name).lower()
    if host_common_name and str(host_common_name).strip():
        if combined:
            combined += " "
        combined += str(host_common_name).lower()
    if not combined:
        return None
    
    for pattern, species in KEYWORD_RULES:
        if re.search(pattern, combined):
            return species
    return None

def update_missing_host_info(cursor, table_name):
    """补全 Host Scientific Name 和 Host Taxon ID 为空的记录"""
    # 找出缺失 Taxon ID 或 Scientific Name 的行（允许 NULL、0、空字符串）
    select_sql = f"""
        SELECT id, `Host Name`, `Host Common Name`
        FROM `{table_name}`
        WHERE (`Host Taxon ID` IS NULL OR `Host Taxon ID` = 0 OR `Host Scientific Name` IS NULL OR `Host Scientific Name` = '')
    """
    cursor.execute(select_sql)
    rows = cursor.fetchall()
    print(f"找到 {len(rows)} 条缺失宿主信息的记录。")

    updated = 0
    update_sql = f"""
        UPDATE `{table_name}`
        SET `Host Scientific Name` = %s, `Host Taxon ID` = %s
        WHERE id = %s
    """
    for row_id, host_name, host_common in rows:
        species = infer_species(host_name, host_common)
        if species:
            tax_id, sci_name = species
            cursor.execute(update_sql, (sci_name, tax_id, row_id))
            updated += 1
            if DEBUG:
                print(f"  更新 ID={row_id}: Name='{host_name}', Common='{host_common}' -> {sci_name} ({tax_id})")
        else:
            if DEBUG:
                print(f"  无法推断 ID={row_id}: Name='{host_name}', Common='{host_common}'，将保持缺失并随后删除")
    print(f"共更新 {updated} 条记录。")
    return updated

def delete_non_target_species(cursor, table_name, target_ids):
    """删除所有 Host Taxon ID 不在目标列表中的行，以及仍然缺失信息的行"""
    if not target_ids:
        raise ValueError("目标物种列表为空，无法执行删除")
    placeholders = ','.join(['%s'] * len(target_ids))
    delete_sql = f"""
        DELETE FROM `{table_name}`
        WHERE `Host Taxon ID` IS NULL
           OR `Host Taxon ID` = 0
           OR `Host Scientific Name` IS NULL
           OR `Host Scientific Name` = ''
           OR `Host Taxon ID` NOT IN ({placeholders})
    """
    params = list(target_ids)
    cursor.execute(delete_sql, params)
    deleted = cursor.rowcount
    print(f"删除了 {deleted} 条非目标物种（或缺失信息）的记录。")
    return deleted

def main():
    connection = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor()

        print(f"处理表: {TABLE_NAME}")
        # 1. 补全缺失信息
        update_missing_host_info(cursor, TABLE_NAME)

        # 2. 删除非目标物种的行
        target_ids = list(TARGET_SPECIES.keys())
        delete_non_target_species(cursor, TABLE_NAME, target_ids)

        connection.commit()
        print("所有更改已提交。")

        # 可选：验证最终剩余的行数
        cursor.execute(f"SELECT COUNT(*) FROM `{TABLE_NAME}`")
        remaining = cursor.fetchone()[0]
        print(f"表 `{TABLE_NAME}` 最终保留 {remaining} 行。")

    except Error as e:
        print(f"数据库错误: {e}")
        if connection:
            connection.rollback()
    except Exception as e:
        print(f"其他错误: {e}")
        if connection:
            connection.rollback()
    finally:
        if connection and connection.is_connected():
            cursor.close()
            connection.close()
            print("数据库连接已关闭。")

if __name__ == "__main__":
    main()