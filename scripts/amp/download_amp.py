import requests
import pandas as pd
import time
import math

# ===================== 配置参数 =====================
BASE_URL = "https://dbaasp.org/peptides"
LIMIT = 1000                     # API允许的最大单次返回数量
BATCH_SIZE = 5000                # 每个CSV文件保存的记录数
OUTPUT_DIR = "E:/data/amp/raw/DBAASP/"   # 输出目录（请根据实际情况调整）

# 查询条件
QUERY_PARAMS = {
    "sequence.length": "1-100",
    "complexity.value": "monomer"
}
# ===================================================

def get_total_count(base_url, params):
    """获取符合条件的总记录数"""
    params_copy = params.copy()
    params_copy["limit"] = 1
    params_copy["offset"] = 0
    try:
        resp = requests.get(base_url, params=params_copy, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        return data.get("totalCount", 0)
    except Exception as e:
        print(f"获取总数失败: {e}")
        return 0

def fetch_page(base_url, params, offset, limit):
    """获取一页数据"""
    params_copy = params.copy()
    params_copy["limit"] = limit
    params_copy["offset"] = offset
    try:
        resp = requests.get(base_url, params=params_copy, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        # API返回的数据在"results"字段中
        return data.get("data", [])
    except Exception as e:
        print(f"获取offset={offset}失败: {e}")
        return []

def flatten_peptide(peptide_dict):
    """
    将单个肽的字典展平，便于存入DataFrame。
    可以根据需要保留或删除某些字段，此处保留全部字段并展平嵌套结构。
    """
    # 使用pandas的json_normalize展平嵌套字典/列表
    flat = pd.json_normalize(peptide_dict, sep="_")
    return flat.iloc[0].to_dict()

def save_batch(data_records, file_index):
    """将一批记录保存为CSV文件"""
    if not data_records:
        return
    df = pd.DataFrame(data_records)
    filename = f"{OUTPUT_DIR}DBAASP_{file_index}.csv"
    df.to_csv(filename, index=False, encoding="utf-8-sig")
    print(f"已保存: {filename} (共{len(data_records)}条)")

def main():
    # 1. 获取总记录数
    print("正在获取总记录数...")
    total = get_total_count(BASE_URL, QUERY_PARAMS)
    if total == 0:
        print("未找到任何数据，请检查查询条件。")
        return
    print(f"共找到 {total} 条符合条件的数据")

    # 2. 计算需要请求的次数
    total_pages = math.ceil(total / LIMIT)
    print(f"需要分 {total_pages} 次请求（每页{LIMIT}条）")

    # 3. 循环分页获取并分批保存
    all_records = []          # 临时缓存记录
    file_counter = 1
    for page in range(total_pages):
        offset = page * LIMIT
        print(f"正在获取第 {page+1}/{total_pages} 页 (offset={offset})...")
        page_data = fetch_page(BASE_URL, QUERY_PARAMS, offset, LIMIT)
        if not page_data:
            print("获取数据为空，可能已达末尾或出错")
            break

        # 展平每条记录（可选：如果希望保留原始json结构可跳过展平）
        for item in page_data:
            try:
                flat_item = flatten_peptide(item)
                all_records.append(flat_item)
            except Exception as e:
                print(f"展平记录时出错: {e}, 跳过该条")
                continue

        # 达到批量大小则保存
        if len(all_records) >= BATCH_SIZE:
            # 取出 BATCH_SIZE 条保存
            batch = all_records[:BATCH_SIZE]
            save_batch(batch, file_counter)
            file_counter += 1
            # 保留剩余部分
            all_records = all_records[BATCH_SIZE:]

        # 礼貌性延时，避免请求过快
        time.sleep(0.5)

    # 4. 保存剩余不足一批的数据
    if all_records:
        save_batch(all_records, file_counter)
        file_counter += 1

    print("全部数据下载完成！")

if __name__ == "__main__":
    # 确保输出目录存在
    import os
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    main()