import pandas as pd
import os

# ========== 配置参数 ==========
INPUT_DIR = r"E:\data\dti\nbi\nbi_merge_2"      # 输入目录
SUFFIX = "_amr"                                 # 输出文件后缀（在原文件名后添加）
# =============================

def add_prefix_to_target_in_csv(file_path: str, output_path: str) -> None:
    """
    为单个 CSV 文件的 Target 列添加前缀 'amr_'，并保存为新文件。
    """
    df = pd.read_csv(file_path)

    if 'Target' not in df.columns:
        print(f"⚠️ 跳过 {os.path.basename(file_path)}：缺少 'Target' 列")
        return

    # 添加前缀（将任意类型转为字符串）
    df['Target'] = 'amr_' + df['Target'].astype(str)

    df.to_csv(output_path, index=False)
    print(f"✅ 已处理：{os.path.basename(file_path)} -> {os.path.basename(output_path)}")

def main():
    # 检查输入目录是否存在
    if not os.path.isdir(INPUT_DIR):
        print(f"❌ 目录不存在：{INPUT_DIR}")
        return

    # 获取所有 CSV 文件
    csv_files = [f for f in os.listdir(INPUT_DIR) if f.lower().endswith('.csv')]
    if not csv_files:
        print(f"⚠️ 在 {INPUT_DIR} 中没有找到 CSV 文件")
        return

    print(f"📂 找到 {len(csv_files)} 个 CSV 文件，开始处理...\n")
    for filename in csv_files:
        input_path = os.path.join(INPUT_DIR, filename)
        # 生成输出文件名：例如 data.csv -> data_amr.csv
        name, ext = os.path.splitext(filename)
        output_filename = f"{name}{SUFFIX}{ext}"
        output_path = os.path.join(INPUT_DIR, output_filename)

        add_prefix_to_target_in_csv(input_path, output_path)

    print("\n🎉 所有文件处理完成！")

if __name__ == "__main__":
    main()