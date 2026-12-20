#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import mysql.connector
from mysql.connector import Error
import requests
import gzip
import shutil
import time
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

# ==================== 用户配置区域 ====================

# ----- STRING 下载配置 -----
STRING_VERSION = "12.0"
BASE_URL = "https://stringdb-downloads.org/download"

FILE_TYPES = {
    "links": {
        "subdir": f"protein.links.v{STRING_VERSION}",
        "filename": lambda taxid: f"{taxid}.protein.links.v{STRING_VERSION}.txt.gz"
    },
    "info": {
        "subdir": f"protein.info.v{STRING_VERSION}",
        "filename": lambda taxid: f"{taxid}.protein.info.v{STRING_VERSION}.txt.gz"
    },
    "aliases": {   # 新增 aliases 文件
        "subdir": f"protein.aliases.v{STRING_VERSION}",
        "filename": lambda taxid: f"{taxid}.protein.aliases.v{STRING_VERSION}.txt.gz"
    }
}

DOWNLOAD_LINKS = True       # 互作网络边列表（核心）
DOWNLOAD_INFO = True         # 蛋白质基本信息
DOWNLOAD_ALIASES = True      # 别名映射（用于 ID 转换）

# 下载保存目录
OUTPUT_DIR = "E:/ppi"

# 请求间隔（秒）– 每个物种下载后暂停，避免服务器压力
SLEEP_BETWEEN_SPECIES = 1.0

# 失败重试次数和等待秒数
MAX_RETRIES = 3
RETRY_BACKOFF = 5

# 是否跳过已存在的文件（下载压缩包时）
SKIP_EXISTING = True

# ----- 解压配置 -----
AUTO_UNPACK = True               # 是否自动解压 .gz 文件
DELETE_GZ_AFTER_UNPACK = False   # 解压后是否删除原 .gz 压缩包
SKIP_EXISTING_UNPACKED = True    # 若已存在解压后的文件，是否跳过解压

# ----- 线程配置 -----
USE_MULTITHREADING = True        # 是否启用多线程
MAX_WORKERS = 3                  # 线程池大小（同时处理的物种数），建议 2-5，不要超过 10

# ----- MySQL 数据库配置 -----
DB_HOST = "localhost"
DB_PORT = 3306
DB_USER = "root"
DB_PASSWORD = "wjt020713"
DB_DATABASE = "apdb"

# 查询 Taxonomy ID 的 SQL 语句（必须返回一列名为 taxid 的结果）
# 示例1：从某个表中获取所有 taxid
SQL_QUERY = "SELECT DISTINCT `NCBI Taxon ID` FROM genome_bacteria;"

# ----- 批次处理配置 -----
BATCH_SIZE = 10   # 每批处理 100 个 taxid（仅用于打印进度，实际仍顺序下载）

# ==================== 脚本实现（一般无需修改） ====================

OUTPUT_DIR = Path(OUTPUT_DIR)
OUTPUT_DIR.mkdir(exist_ok=True)

# active_types = {"links"} if not DOWNLOAD_INFO else {"links", "info"}

active_types = set()
if DOWNLOAD_LINKS:
    active_types.add("links")
if DOWNLOAD_INFO:
    active_types.add("info")
if DOWNLOAD_ALIASES:
    active_types.add("aliases")

# 用于多线程下安全打印的锁
print_lock = threading.Lock()

def safe_print(*args, **kwargs):
    with print_lock:
        print(*args, **kwargs)

def download_file(url, destination):
    """下载单个文件，支持重试"""
    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.get(url, stream=True, timeout=60)
            if resp.status_code == 200:
                with open(destination, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        f.write(chunk)
                safe_print(f"  ✅ 下载成功: {destination.name}")
                return True
            elif resp.status_code == 404:
                safe_print(f"  ❌ 404 不存在: {url}")
                return False
            else:
                safe_print(f"  ⚠️ HTTP {resp.status_code}: {url}")
                return False
        except requests.exceptions.RequestException as e:
            safe_print(f"  🔁 尝试 {attempt+1}/{MAX_RETRIES} 失败: {e}")
            if attempt < MAX_RETRIES - 1:
                time.sleep(RETRY_BACKOFF)
            else:
                safe_print(f"  ❌ 放弃: {url}")
                return False
    return False

def unpack_gz_file(gz_path, delete_after=False, skip_if_exists=True):
    """
    解压 .gz 文件到同一目录下的 .txt 文件
    返回: 解压后的 .txt 路径，若失败或跳过则返回 None
    """
    gz_path = Path(gz_path)
    if not gz_path.suffix == '.gz':
        safe_print(f"  ⚠️ 跳过非 .gz 文件: {gz_path.name}")
        return None
    
    txt_path = gz_path.with_suffix('')
    
    if skip_if_exists and txt_path.exists():
        safe_print(f"  ⏭️ 解压文件已存在，跳过: {txt_path.name}")
        return txt_path
    
    try:
        with gzip.open(gz_path, 'rb') as f_in:
            with open(txt_path, 'wb') as f_out:
                shutil.copyfileobj(f_in, f_out)
        safe_print(f"  📂 解压成功: {txt_path.name}")
        
        if delete_after:
            gz_path.unlink()
            safe_print(f"  🗑️ 已删除压缩包: {gz_path.name}")
        
        return txt_path
    except Exception as e:
        safe_print(f"  ❌ 解压失败 {gz_path.name}: {e}")
        return None

def process_species(taxid):
    """处理单个物种：下载 + 解压（线程安全）"""
    safe_print(f"\n📦 处理物种: {taxid}")
    species_dir = OUTPUT_DIR / str(taxid)
    species_dir.mkdir(exist_ok=True)

    for key in active_types:
        info = FILE_TYPES[key]
        subdir = info["subdir"]
        filename = info["filename"](taxid)
        url = f"{BASE_URL}/{subdir}/{filename}"
        dest_gz = species_dir / filename

        # 下载压缩包
        if SKIP_EXISTING and dest_gz.exists():
            safe_print(f"  ⏭️ 压缩包已存在，跳过下载: {dest_gz.name}")
        else:
            success = download_file(url, dest_gz)
            if not success:
                continue  # 下载失败则跳过该文件

        # 解压（如果启用）
        if AUTO_UNPACK and dest_gz.exists():
            unpack_gz_file(dest_gz,
                           delete_after=DELETE_GZ_AFTER_UNPACK,
                           skip_if_exists=SKIP_EXISTING_UNPACKED)
    
    time.sleep(SLEEP_BETWEEN_SPECIES)

def fetch_taxids_from_db():
    """从 MySQL 数据库读取 taxid 列表"""
    taxids = []
    try:
        conn = mysql.connector.connect(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=DB_PASSWORD,
            database=DB_DATABASE
        )
        cursor = conn.cursor()
        cursor.execute(SQL_QUERY)
        rows = cursor.fetchall()
        for row in rows:
            taxid = str(row[0]).strip()
            if taxid:
                taxids.append(taxid)
        cursor.close()
        conn.close()
        print(f"📊 从数据库读取到 {len(taxids)} 个 Taxonomy ID")
        return taxids
    except Error as e:
        print(f"❌ 数据库连接失败: {e}")
        sys.exit(1)

def run_sequential(taxids):
    """顺序执行（原逻辑）"""
    total = len(taxids)
    print(f"🚀 顺序下载，共 {total} 个物种")
    for i, taxid in enumerate(taxids, start=1):
        process_species(taxid)
        if i % BATCH_SIZE == 0 or i == total:
            print(f"\n✨ 已完成 {i}/{total} 个物种")
    print("\n🎉 全部完成！")

def run_multithreaded(taxids):
    """多线程执行"""
    total = len(taxids)
    print(f"🚀 多线程下载，线程数: {MAX_WORKERS}，共 {total} 个物种")
    completed = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        # 提交所有任务
        future_to_taxid = {executor.submit(process_species, taxid): taxid for taxid in taxids}
        # 监控完成情况
        for future in as_completed(future_to_taxid):
            taxid = future_to_taxid[future]
            try:
                future.result()  # 如果异常会抛出
                completed += 1
                print(f"\n✅ 完成物种 {taxid} （进度: {completed}/{total}）")
            except Exception as e:
                print(f"\n❌ 处理物种 {taxid} 时出错: {e}")
    print(f"\n🎉 所有任务完成！成功处理 {completed}/{total} 个物种")

def main():
    # 1. 从数据库获取 taxid 列表
    all_taxids = fetch_taxids_from_db()
    if not all_taxids:
        print("❌ 未获取到任何 Taxonomy ID，请检查数据库配置和 SQL 查询。")
        sys.exit(1)

    # 2. 根据配置选择执行模式
    print(f"📁 保存目录: {OUTPUT_DIR}")
    print(f"📦 自动解压: {'是' if AUTO_UNPACK else '否'}")
    if AUTO_UNPACK:
        print(f"🗑️  解压后删除压缩包: {'是' if DELETE_GZ_AFTER_UNPACK else '否'}")
    
    if USE_MULTITHREADING:
        run_multithreaded(all_taxids)
    else:
        run_sequential(all_taxids)

if __name__ == "__main__":
    main()