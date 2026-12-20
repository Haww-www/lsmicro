import mysql.connector
from mysql.connector import Error
import requests
from io import StringIO
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import os

# ======================= 配置区域 =======================
# MySQL数据库配置（请按需修改）
MYSQL_CONFIG = {
    'host': 'localhost',
    'port': 3306,
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb',
    'charset': 'utf8mb4'
}

# 数据表配置
DB_TABLE_NAME = 'genome_virus'          # 从MySQL获取ID的总表名
DB_ID_COLUMN = 'BVBRC Genome ID'                   # 数据库表中存储ID的列名
FEATURE_TABLE_PATTERN = 'ast_virus_%'  # 已下载数据的分表匹配模式（MySQL）
API_TABLE_NAME = 'genome_amr'          # BV-BRC API中要下载的表名
API_KEY_FIELD = 'genome_id'                 # API查询时使用的字段名（通常为genome_id）

# 下载配置
DEFAULT_SAVE_DIR = 'E:/data/ast_bvbrc'     # 默认保存目录
DEFAULT_MAX_WORKERS = 10                     # 默认并发线程数
DEFAULT_RANGE_SIZE = 10000                  # API每页记录数
DEFAULT_LOG_DIR = './data/log/ppi.txt'              # 日志
# ======================================================

def get_connection():
    """获取MySQL数据库连接"""
    return mysql.connector.connect(**MYSQL_CONFIG)


def get_ids_from_db(table=DB_TABLE_NAME,
                    start_idx=0,
                    limit=None,
                    condition=None):
    """
    从数据库表中获取ID列表
    """
    conn = get_connection()
    cursor = conn.cursor()

    if condition:
        where_clause = f"WHERE {condition}"
    else:
        where_clause = ""

    if limit:
        sql = f"""
            SELECT DISTINCT `{DB_ID_COLUMN}` FROM `{table}`
            {where_clause}
            LIMIT {limit} OFFSET {start_idx}
        """
    else:
        sql = f"""
            SELECT DISTINCT `{DB_ID_COLUMN}` FROM `{table}`
            {where_clause}
        """

    cursor.execute(sql)
    result = cursor.fetchall()
    result = [r[0] for r in result]

    cursor.close()
    conn.close()

    print(f"从数据库获取到 {len(result)} 个ID")
    return result


def get_all_ids_from_total_table(table=DB_TABLE_NAME,
                                 condition=None):
    """
    获取总表中所有的ID
    """
    conn = get_connection()
    
    if condition:
        where_clause = f"WHERE {condition}"
    else:
        where_clause = ""
    
    sql = f"SELECT DISTINCT `{DB_ID_COLUMN}` FROM `{table}` {where_clause}"
    
    try:
        df = pd.read_sql(sql, conn)
        conn.close()
        ids_set = set(df[DB_ID_COLUMN].tolist())
        print(f"总表中共有 {len(ids_set)} 个ID")
        return ids_set
    except Error as e:
        print(f"读取数据库失败: {e}")
        conn.close()
        return set()


def get_existing_ids_from_feature_tables(pattern=FEATURE_TABLE_PATTERN):
    """
    获取所有分表中已存在的ID
    """
    conn = get_connection()
    cursor = conn.cursor()
    
    # 查找所有符合模式的分表
    cursor.execute("""
        SELECT table_name 
        FROM information_schema.tables 
        WHERE table_schema = %s AND table_name LIKE %s
    """, (MYSQL_CONFIG['database'], pattern))
    
    tables = cursor.fetchall()
    
    existing_ids = set()
    
    for (table_name,) in tables:
        try:
            cursor.execute(f"SELECT DISTINCT `{DB_ID_COLUMN}` FROM `{table_name}`")
            ids = [row[0] for row in cursor.fetchall()]
            existing_ids.update(ids)
            print(f"  表 {table_name}: 包含 {len(ids)} 个ID")
        except Error as e:
            if "doesn't exist" in str(e).lower() or "unknown column" in str(e).lower():
                print(f"  表 {table_name}: 跳过（无{DB_ID_COLUMN}列或表不存在）")
            else:
                print(f"  表 {table_name}: 读取失败 - {e}")
    
    cursor.close()
    conn.close()
    
    print(f"\n所有分表中共有 {len(existing_ids)} 个唯一的ID")
    return existing_ids


def get_missing_ids(total_table=DB_TABLE_NAME,
                    condition=None):
    """
    获取总表中存在但分表中不存在的ID
    """
    print("=" * 50)
    print("开始对比数据库ID...")
    print("=" * 50)
    
    total_ids = get_all_ids_from_total_table(total_table, condition)
    existing_ids = get_existing_ids_from_feature_tables()
    
    missing_ids = list(total_ids - existing_ids)
    missing_ids.sort()
    
    print(f"\n需要下载的缺失ID数量: {len(missing_ids)}")
    
    if missing_ids and len(missing_ids) <= 20:
        print(f"缺失的ID: {missing_ids}")
    elif missing_ids:
        print(f"缺失的ID示例: {missing_ids[:10]}... (共{len(missing_ids)}个)")
    
    return missing_ids


def get_ids_from_db_with_missing_check(table=DB_TABLE_NAME,
                                        start_idx=0,
                                        limit=None,
                                        condition=None,
                                        auto_check_missing=True):
    """
    获取ID列表，可选择自动检查缺失ID
    """
    if auto_check_missing:
        missing_ids = get_missing_ids(table, condition)
        if limit is not None:
            result = missing_ids[start_idx:start_idx + limit]
        else:
            result = missing_ids[start_idx:]
        print(f"根据缺失ID列表，返回 {len(result)} 个ID")
        return result
    else:
        return get_ids_from_db(table, start_idx, limit, condition)


def get_total_count(table=DB_TABLE_NAME,
                    condition=None):
    """获取总记录数"""
    conn = get_connection()
    cursor = conn.cursor()

    if condition:
        where_clause = f"WHERE {condition}"
    else:
        where_clause = ""

    sql = f"SELECT COUNT(DISTINCT `{DB_ID_COLUMN}`) FROM `{table}` {where_clause}"
    cursor.execute(sql)
    total = cursor.fetchone()[0]

    cursor.close()
    conn.close()

    return total


def get_missing_count(table=DB_TABLE_NAME,
                      condition=None):
    """获取缺失的ID数量"""
    missing_ids = get_missing_ids(table, condition)
    return len(missing_ids)


def get_ids_with_pagination(table=DB_TABLE_NAME,
                            batch_size=1000,
                            condition=None,
                            auto_check_missing=True):
    """
    使用生成器分批获取ID
    """
    if auto_check_missing:
        missing_ids = get_missing_ids(table, condition)
        total = len(missing_ids)
        print(f"缺失ID总数: {total}")
        for offset in range(0, total, batch_size):
            batch_ids = missing_ids[offset:offset + batch_size]
            yield batch_ids
            print(f"已获取 {min(offset + batch_size, total)}/{total} 个缺失ID")
    else:
        total = get_total_count(table, condition)
        print(f"总ID数: {total}")
        for offset in range(0, total, batch_size):
            ids = get_ids_from_db(table, offset, batch_size, condition, auto_check_missing=False)
            yield ids
            print(f"已获取 {min(offset + batch_size, total)}/{total} 个ID")


def download_single_item(item_id, table_name=API_TABLE_NAME, key=API_KEY_FIELD,
                         range_size=DEFAULT_RANGE_SIZE, save_dir=DEFAULT_SAVE_DIR):
    """
    下载单个ID的数据并保存为CSV
    """
    all_data = []
    start = 0

    try:
        while True:
            url = f"https://www.bv-brc.org/api/{table_name}?eq({key},{item_id})&limit({range_size},{start})"
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                'Accept-Encoding': 'gzip',
                'Accept': 'text/csv'
            }
            response = requests.get(url, headers=headers, timeout=30)

            if response.status_code != 200:
                print(f"  ID {item_id} 请求失败: {response.status_code}")
                break

            df = pd.read_csv(StringIO(response.text))

            if df.empty:
                break

            if key not in df.columns:
                df[key] = item_id

            all_data.append(df)

            if len(df) < range_size:
                break

            start += range_size

        if all_data:
            final_df = pd.concat(all_data, ignore_index=True)
            os.makedirs(save_dir, exist_ok=True)
            filename = f"item_{item_id}.csv"
            filepath = os.path.join(save_dir, filename)
            final_df.to_csv(filepath, index=False, encoding='utf-8')
            return True, len(final_df), filepath

        return False, 0, None

    except Exception as e:
        print(f"  ID {item_id} 下载失败: {e}")
        return False, 0, None


def download_batch_by_ids(item_ids, table_name=API_TABLE_NAME, max_workers=DEFAULT_MAX_WORKERS,
                          range_size=DEFAULT_RANGE_SIZE, save_dir=DEFAULT_SAVE_DIR,
                          log_file=DEFAULT_LOG_DIR):
    """
    根据ID列表批量下载数据
    """
    print(f"开始下载 {len(item_ids)} 个ID的数据...")
    print(f"并发数: {max_workers}, 保存目录: {save_dir}")

    os.makedirs(save_dir, exist_ok=True)
    os.makedirs(os.path.dirname(log_file), exist_ok=True)

    total_success = 0
    total_records = 0
    failed_ids = []
    success_ids = []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_id = {
            executor.submit(download_single_item, item_id, table_name, API_KEY_FIELD, range_size, save_dir): item_id
            for item_id in item_ids
        }

        for i, future in enumerate(as_completed(future_to_id), 1):
            item_id = future_to_id[future]
            try:
                success, records, filepath = future.result()
                if success:
                    total_success += 1
                    total_records += records
                    success_ids.append(item_id)
                    print(f"[{i}/{len(item_ids)}] ✓ {item_id}: {records} 条记录 -> {os.path.basename(filepath)}")
                else:
                    failed_ids.append(item_id)
                    print(f"[{i}/{len(item_ids)}] ✗ {item_id}: 下载失败")
            except Exception as e:
                failed_ids.append(item_id)
                print(f"[{i}/{len(item_ids)}] ✗ {item_id}: 处理异常 - {e}")

    with open(log_file, 'a', encoding='utf-8') as f:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        f.write(f"\n{timestamp} 下载完成\n")
        f.write(f"总ID数: {len(item_ids)}, 成功: {total_success}, 失败: {len(failed_ids)}, 总记录数: {total_records}\n")
        if failed_ids:
            f.write(f"失败ID: {failed_ids}\n")

    print("\n" + "=" * 50)
    print("下载完成统计:")
    print(f"总ID数: {len(item_ids)}")
    print(f"成功: {total_success}")
    print(f"失败: {len(failed_ids)}")
    print(f"总记录数: {total_records}")

    if failed_ids:
        print(f"\n失败的ID: {failed_ids[:10]}{'...' if len(failed_ids) > 10 else ''}")

    return success_ids, failed_ids, total_records


def download_by_db_ids(table=DB_TABLE_NAME,
                       start_idx=0,
                       limit=None,
                       condition=None,
                       table_name=API_TABLE_NAME,
                       max_workers=DEFAULT_MAX_WORKERS,
                       save_dir=DEFAULT_SAVE_DIR,
                       save_mode='separate',
                       auto_check_missing=True,
                       skip_missing_check=False):
    """
    根据数据库中的ID下载数据
    
    参数:
        skip_missing_check: 是否跳过缺失信息统计，直接下载所有ID
    """
    if skip_missing_check:
        # 直接获取所有ID，不检查缺失
        print("=" * 50)
        print("跳过缺失信息统计，直接下载模式")
        print("=" * 50)
        item_ids = get_ids_from_db(table, start_idx, limit, condition)
        if not item_ids:
            print("没有获取到任何ID")
            return
        print(f"获取到 {len(item_ids)} 个ID，将全部下载")
    else:
        # 原有的缺失检查模式
        item_ids = get_ids_from_db_with_missing_check(
            table, start_idx, limit, condition, auto_check_missing
        )
        if not item_ids:
            print("没有获取到任何需要下载的ID（所有ID可能都已下载）")
            return
        print(f"获取到 {len(item_ids)} 个需要下载的ID")

    if save_mode == 'merged':
        download_and_merge(item_ids, table_name, max_workers, save_dir)
    else:
        download_batch_by_ids(item_ids, table_name, max_workers, save_dir=save_dir)


def download_and_merge(item_ids, table=API_TABLE_NAME, max_workers=DEFAULT_MAX_WORKERS,
                       save_dir=DEFAULT_SAVE_DIR, batch_size=10,
                       log_file=os.path.join(DEFAULT_LOG_DIR, 'download.log')):
    """
    下载多个ID的数据并合并到一个CSV文件
    """
    print(f"将下载 {len(item_ids)} 个ID并合并到一个文件")

    os.makedirs(save_dir, exist_ok=True)
    os.makedirs(os.path.dirname(log_file), exist_ok=True)

    all_data = []
    total_records = 0
    failed_ids = []
    log_list = []

    for i in range(0, len(item_ids), batch_size):
        batch_ids = item_ids[i:i + batch_size]
        print(f"\n处理第 {i // batch_size + 1} 批，共 {len(batch_ids)} 个ID")

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(download_single_item_data, item_id, table): item_id
                       for item_id in batch_ids}

            for future in as_completed(futures):
                item_id = futures[future]
                try:
                    df = future.result()
                    if df is not None:
                        all_data.append(df)
                        total_records += len(df)
                        log_list.append(f"✓ {item_id}: {len(df)} 条记录")
                        print(f"  ✓ {item_id}: {len(df)} 条记录")
                    else:
                        failed_ids.append(item_id)
                        log_list.append(f"✗ {item_id}: 下载失败")
                        print(f"  ✗ {item_id}: 下载失败")
                except Exception as e:
                    failed_ids.append(item_id)
                    log_list.append(f"✗ {item_id}: {e}")
                    print(f"  ✗ {item_id}: {e}")

    if log_list:
        with open(log_file, 'a', encoding='utf-8') as f:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write(f"\n{timestamp}\n")
            for log in log_list:
                f.write(log + '\n')
            f.write(f"总计: 成功 {len(all_data)} 个ID, {total_records} 条记录, 失败 {len(failed_ids)} 个ID\n")

    if all_data:
        merged_df = pd.concat(all_data, ignore_index=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"merged_items_{timestamp}.csv"
        filepath = os.path.join(save_dir, filename)
        merged_df.to_csv(filepath, index=False, encoding='utf-8')

        print(f"\n合并完成!")
        print(f"总记录数: {len(merged_df)}")
        print(f"保存路径: {filepath}")
        print(f"成功的ID数: {len(all_data)}")
        print(f"失败的ID: {len(failed_ids)} 个")

        return merged_df
    else:
        print("没有成功下载任何数据")
        return None


def download_single_item_data(item_id, table=API_TABLE_NAME, range_size=DEFAULT_RANGE_SIZE):
    """
    下载单个ID的数据并返回DataFrame（不保存文件）
    """
    all_data = []
    start = 0

    try:
        while True:
            url = f"https://www.bv-brc.org/api/{table}?eq({API_KEY_FIELD},{item_id})&limit({range_size},{start})"
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                'Accept-Encoding': 'gzip',
                'Accept': 'text/csv'
            }
            response = requests.get(url, headers=headers, timeout=(5, 30))

            if response.status_code != 200:
                break

            df = pd.read_csv(StringIO(response.text))

            if df.empty:
                break

            if API_KEY_FIELD not in df.columns:
                df[API_KEY_FIELD] = item_id

            all_data.append(df)

            if len(df) < range_size:
                break

            start += range_size

        if all_data:
            return pd.concat(all_data, ignore_index=True)
        return None

    except Exception:
        return None


def show_missing_summary(total_table=DB_TABLE_NAME,
                         condition=None):
    """
    显示缺失ID的汇总信息
    """
    print("\n" + "=" * 60)
    print("缺失ID汇总报告")
    print("=" * 60)
    
    total_ids = get_all_ids_from_total_table(total_table, condition)
    print(f"总表 '{total_table}' 中的ID总数: {len(total_ids)}")
    
    existing_ids = get_existing_ids_from_feature_tables()
    
    missing_ids = total_ids - existing_ids
    
    print(f"\n已下载的ID数: {len(existing_ids)}")
    print(f"缺失的ID数: {len(missing_ids)}")
    print(f"下载完成度: {len(existing_ids)/len(total_ids)*100:.2f}%")
    
    if missing_ids:
        print(f"\n缺失ID列表 (共{len(missing_ids)}个):")
        missing_list = sorted(list(missing_ids))
        if len(missing_list) <= 30:
            for item_id in missing_list:
                print(f"  - {item_id}")
        else:
            for item_id in missing_list[:20]:
                print(f"  - {item_id}")
            print(f"  ... 还有 {len(missing_list)-20} 个")
    
    return missing_ids


def interactive_download():
    """交互式下载"""
    print("=" * 60)
    print("数据库ID驱动的BV-BRC数据下载工具")
    print("=" * 60)

    print(f"MySQL配置: {MYSQL_CONFIG['host']}:{MYSQL_CONFIG['port']}/{MYSQL_CONFIG['database']}")
    print(f"数据表配置: 总表={DB_TABLE_NAME}, ID列={DB_ID_COLUMN}, 分表模式={FEATURE_TABLE_PATTERN}")
    print(f"API配置: 表名={API_TABLE_NAME}, 键字段={API_KEY_FIELD}")

    try:
        total = get_total_count()
        print(f"数据库中共有 {total} 个ID")
    except Exception as e:
        print(f"无法连接数据库: {e}")
        print("请检查MYSQL_CONFIG配置是否正确")
        return

    # 新增：选择下载模式
    print("\n请选择下载模式:")
    print("1. 增量下载模式（只下载缺失的数据，需要统计缺失信息）")
    print("2. 直接下载模式（跳过缺失统计，下载所有ID，速度快）")
    
    while True:
        mode_choice = input("请选择 (1/2, 默认1): ").strip()
        if not mode_choice or mode_choice == '1':
            skip_missing_check = False
            print("\n使用增量下载模式（将检查缺失信息）")
            break
        elif mode_choice == '2':
            skip_missing_check = True
            print("\n使用直接下载模式（跳过缺失信息统计，将下载所有ID）")
            break
        else:
            print("请输入 1 或 2")

    condition = None
    start = 0
    limit = None
    
    if not skip_missing_check:
        # 原有的交互流程（增量下载模式）
        print("\n是否显示缺失ID汇总信息？")
        show_summary = input("(y/n, 默认y): ").strip().lower()
        if show_summary != 'n':
            show_missing_summary()

        use_condition = input("\n是否使用条件筛选？(y/n, 默认n): ").strip().lower() == 'y'
        if use_condition:
            print(f"请输入SQL条件（例如: `{DB_ID_COLUMN}` > 1000 或 `species` = 'E.coli'）")
            print("注意：列名需要使用反引号括起来")
            condition = input("条件: ").strip()
            if condition:
                filtered_total = get_total_count(condition=condition)
                print(f"符合条件的ID数: {filtered_total}")

        missing_count = get_missing_count(condition=condition)
        print(f"\n当前缺失的ID数量: {missing_count}")

        if missing_count == 0:
            print("没有缺失的ID，所有数据已下载完成！")
            return

        while True:
            try:
                start_input = input(f"\n请输入起始位置 (默认0, 最大{missing_count-1}): ").strip()
                start = int(start_input) if start_input else 0
                if start < 0 or start >= missing_count:
                    print(f"起始位置应在0-{missing_count-1}之间")
                    continue
                break
            except ValueError:
                print("请输入有效的数字")

        while True:
            try:
                limit_input = input(f"请输入要下载的数量 (默认全部, 最大{missing_count-start}): ").strip()
                if limit_input:
                    limit = int(limit_input)
                    if limit <= 0:
                        print("下载数量应为正数")
                        continue
                    if limit > missing_count - start:
                        print(f"下载数量超出范围，最大为{missing_count-start}")
                        continue
                else:
                    limit = None
                break
            except ValueError:
                print("请输入有效的数字")
    else:
        # 直接下载模式：直接询问起始位置和数量
        total_ids_count = get_total_count(condition=condition)
        print(f"\n数据库中共有 {total_ids_count} 个ID")
        
        use_condition = input("\n是否使用条件筛选？(y/n, 默认n): ").strip().lower() == 'y'
        if use_condition:
            print(f"请输入SQL条件（例如: `{DB_ID_COLUMN}` > 1000 或 `species` = 'E.coli'）")
            print("注意：列名需要使用反引号括起来")
            condition = input("条件: ").strip()
            if condition:
                total_ids_count = get_total_count(condition=condition)
                print(f"符合条件的ID数: {total_ids_count}")
        
        if total_ids_count == 0:
            print("没有找到任何ID")
            return
        
        while True:
            try:
                start_input = input(f"\n请输入起始位置 (默认0, 最大{total_ids_count-1}): ").strip()
                start = int(start_input) if start_input else 0
                if start < 0 or start >= total_ids_count:
                    print(f"起始位置应在0-{total_ids_count-1}之间")
                    continue
                break
            except ValueError:
                print("请输入有效的数字")
        
        while True:
            try:
                limit_input = input(f"请输入要下载的数量 (默认全部, 最大{total_ids_count-start}): ").strip()
                if limit_input:
                    limit = int(limit_input)
                    if limit <= 0:
                        print("下载数量应为正数")
                        continue
                    if limit > total_ids_count - start:
                        print(f"下载数量超出范围，最大为{total_ids_count-start}")
                        continue
                else:
                    limit = None
                break
            except ValueError:
                print("请输入有效的数字")

    print("\n请选择保存模式:")
    print("1. 每个ID单独保存为CSV文件")
    print("2. 合并所有数据到一个CSV文件")

    while True:
        mode_choice = input("请选择 (1/2, 默认1): ").strip()
        if not mode_choice or mode_choice == '1':
            save_mode = 'separate'
            break
        elif mode_choice == '2':
            save_mode = 'merged'
            break

    save_dir = input(f"\n请输入保存目录 (默认: {DEFAULT_SAVE_DIR}): ").strip()
    if not save_dir:
        save_dir = DEFAULT_SAVE_DIR

    max_workers = input(f"请输入并发线程数 (默认{DEFAULT_MAX_WORKERS}): ").strip()
    max_workers = int(max_workers) if max_workers else DEFAULT_MAX_WORKERS

    print("\n" + "=" * 40)
    print("下载配置:")
    print(f"下载模式: {'直接下载（跳过缺失统计）' if skip_missing_check else '增量下载（检查缺失）'}")
    print(f"数据库: {MYSQL_CONFIG['database']}@{MYSQL_CONFIG['host']}")
    print(f"起始位置: {start}")
    print(f"下载数量: {limit if limit else '全部'}")
    if condition:
        print(f"条件: {condition}")
    print(f"保存模式: {'单独文件' if save_mode == 'separate' else '合并文件'}")
    print(f"保存目录: {save_dir}")
    print(f"并发数: {max_workers}")
    print("=" * 40)

    confirm = input("\n是否开始下载？(y/n): ").strip().lower()
    if confirm != 'y':
        print("下载已取消")
        return

    download_by_db_ids(
        table=DB_TABLE_NAME,
        condition=condition,
        start_idx=start,
        limit=limit,
        max_workers=max_workers,
        save_dir=save_dir,
        save_mode=save_mode,
        auto_check_missing=True,  # 这个参数在skip_missing_check模式下会被忽略
        skip_missing_check=skip_missing_check  # 新增参数
    )


if __name__ == '__main__':
    interactive_download()