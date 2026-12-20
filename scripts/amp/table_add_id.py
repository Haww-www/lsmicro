import mysql.connector
import pandas as pd
import os

# ========== 数据库配置 ==========
DB_CONFIG = {
    'host': 'localhost',
    'user': 'root',
    'password': 'wjt020713',
    'database': 'apdb',
    'raise_on_warnings': True
}

# ========== 输出目录配置 ==========
SAVE_DIR = "E:/数据备份/0526/new"          # CSV 保存目录

# ========== 表处理配置 ==========
# 每个表配置项：
# - table_name     : 数据库中的表名（必填）
# - old_id_column  : 原主键列名（必填）
# - new_id_prefix  : 新主键前缀（必填），后面会自动添加行号（从1开始）
# - output_filename: 输出的 CSV 文件名（必填），如 'bacteria_new.csv'
# - show_columns   : 需要展示的列名列表（可选），用于输出示例
# - rename_new_id_to: (可选) 若指定，则将新主键列重命名为该名称；若不指定或设为 None，则覆盖原列
TABLES_CONFIG = [
    {
        'table_name': 'amp',
        'old_id_column': 'ID',
        'new_id_prefix': 'amp_',
        'output_filename': 'amp_0526.csv',
        'show_columns': ['AMP ID', 'Length', 'Sequence'],
        'rename_new_id_to': 'AMP ID',
    },
    
    # 添加更多表配置...
]

# 可选：只处理部分表（填写表名列表），若为空列表则处理所有配置的表
TABLES_TO_PROCESS = []  # 例如 ['bacteria'] 或留空处理全部


def generate_new_id(row_num, prefix):
    """按行号生成新主键，从 1 开始编号"""
    return f"{prefix}{row_num + 1}"


def process_table(config):
    """处理单个表：读取 -> 重写主键 -> 保存CSV -> 输出示例"""
    table = config['table_name']
    old_col = config['old_id_column']
    prefix = config['new_id_prefix']
    out_filename = config.get('output_filename')
    if not out_filename:
        raise ValueError(f"表 {table} 缺少 'output_filename' 配置，请指定输出的 CSV 文件名")

    show_cols = config.get('show_columns', [old_col])
    rename_to = config.get('rename_new_id_to', None)

    print(f"\n===== 处理表: {table} =====")

    conn = mysql.connector.connect(**DB_CONFIG)
    try:
        query = f"SELECT * FROM {table}"
        df = pd.read_sql(query, conn)
        if df.empty:
            print("  表为空，跳过")
            return

        if old_col not in df.columns:
            print(f"  错误：表中不存在列 '{old_col}'，跳过")
            return

        # 保存原始值用于展示
        original_ids = df[old_col].copy()

        # 生成新主键（按行号）
        new_ids = [generate_new_id(idx, prefix) for idx in range(len(df))]

        # 将新主键写入 DataFrame
        df[old_col] = new_ids

        # 如果需要重命名主键列
        if rename_to and rename_to != old_col:
            df.rename(columns={old_col: rename_to}, inplace=True)
            old_col = rename_to  # 更新列名用于后续展示

        # 确保保存目录存在
        os.makedirs(SAVE_DIR, exist_ok=True)
        save_path = os.path.join(SAVE_DIR, out_filename)
        df.to_csv(save_path, index=False, encoding='utf-8-sig')
        print(f"  成功保存至：{save_path}")
        print(f"  共 {len(df)} 行数据")

        # 输出修改示例（前5行，表格格式）
        print("\n  修改示例（前5行）：")

        # 构建展示用的列：原主键、新主键（可能改名）、其他列
        new_col_display = old_col   # 新主键列在当前 df 中的名称
        # 准备展示数据
        sample_data = []
        for i in range(min(5, len(df))):
            orig = str(original_ids.iloc[i])
            new = str(df[new_col_display].iloc[i])
            others = []
            for col in show_cols:
                if col == config['old_id_column']:
                    continue  # 原主键已单独处理
                if col in df.columns:
                    others.append(str(df[col].iloc[i]))
                else:
                    others.append("?")
            sample_data.append((orig, new, others))

        # 动态计算列宽
        headers = [f"原 {config['old_id_column']}", f"新 {new_col_display}"]
        for col in show_cols:
            if col != config['old_id_column']:
                headers.append(col)
        col_widths = [len(h) for h in headers]
        for row in sample_data:
            for j, val in enumerate([row[0], row[1]] + row[2]):
                col_widths[j] = max(col_widths[j], len(val))

        # 打印表头
        header_line = "  ".join([h.ljust(col_widths[i]) for i, h in enumerate(headers)])
        print("  " + header_line)
        print("  " + "-" * len(header_line))
        # 打印数据行
        for row in sample_data:
            cells = [row[0].ljust(col_widths[0]), row[1].ljust(col_widths[1])]
            for j, val in enumerate(row[2]):
                cells.append(val.ljust(col_widths[2 + j]))
            print("  " + "  ".join(cells))
        print("  " + "-" * len(header_line))

        if len(df) > 5:
            print(f"  ... 其余 {len(df)-5} 行类似处理")

    except Exception as e:
        print(f"  处理失败：{e}")
    finally:
        conn.close()


def main():
    # 确定要处理的表
    if TABLES_TO_PROCESS:
        configs = [cfg for cfg in TABLES_CONFIG if cfg['table_name'] in TABLES_TO_PROCESS]
        if not configs:
            print("错误：TABLES_TO_PROCESS 中的表名未在 TABLES_CONFIG 中找到")
            return
    else:
        configs = TABLES_CONFIG

    for cfg in configs:
        process_table(cfg)


if __name__ == "__main__":
    main()