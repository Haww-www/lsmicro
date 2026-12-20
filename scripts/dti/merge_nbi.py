import pandas as pd
import glob
import os

# ================== 配置 ==================
INPUT_DIR   = "E:/data/dti_0929/nbi/predictions/"
OUTPUT_FILE = "E:/data/dti_0929/nbi/merged_predictions.csv"
PATTERN     = "*.csv"
CHUNK_SIZE  = 200_000     # 每块读多少行

# ================== 拼接 ==================
files = sorted(glob.glob(os.path.join(INPUT_DIR, PATTERN)))
print(f"找到 {len(files)} 个文件")

first_write = True
total_rows = 0

for i, f in enumerate(files, 1):
    print(f"[{i}/{len(files)}] 处理 {os.path.basename(f)}")
    for chunk in pd.read_csv(f, chunksize=CHUNK_SIZE):
        # 逐块追加写入
        chunk.to_csv(
            OUTPUT_FILE,
            mode="w" if first_write else "a",
            header=first_write,
            index=False,
            encoding="utf-8-sig"
        )
        total_rows += len(chunk)
        first_write = False
        print(f"  累计 {total_rows} 行", end="\r")

print(f"\n完成！总行数: {total_rows}")
print(f"输出: {OUTPUT_FILE}")