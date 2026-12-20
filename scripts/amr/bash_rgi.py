import subprocess
import glob
import os
import re

INPUT = "./data/genome_fasta/"
OUTPUT_BASE = "./output_rgi/"

# 确保输出根目录存在
os.makedirs(OUTPUT_BASE, exist_ok=True)

# 匹配 batch_ 后跟数字的文件夹
batch_pattern = re.compile(r'^batch_\d+$')

# 获取 INPUT 下所有符合 batch_* 的子目录
batch_dirs = [
    d for d in glob.glob(os.path.join(INPUT, "*"))
    if os.path.isdir(d) and batch_pattern.match(os.path.basename(d))
]

for batch_dir in batch_dirs:
    batch_name = os.path.basename(batch_dir)  # 例如 batch_1
    # 在该子目录下查找所有 .fasta 文件（也支持 .fa 等，可按需修改）
    fasta_files = glob.glob(os.path.join(batch_dir, "*.fasta"))
    
    for fasta_path in fasta_files:
        # 获取文件名（不含扩展名）
        base_name = os.path.splitext(os.path.basename(fasta_path))[0]
        # 构造输出路径: ./output_rgi/batch_1/base_name/
        output_path = os.path.join(OUTPUT_BASE, batch_name, base_name)
        
        # 创建该输出目录
        os.makedirs(output_path, exist_ok=True)
        
        cmd = [
            "rgi", "load",
            "--card_json", "data/databases/card/card.json",
            "--local",
            "-i", fasta_path,
            "-o", output_path,
            "-t", "contig",
            "--clean",
            "--low_quality",
            "--include_loose",
            "--alignment_tool", "DIAMOND",
            "--num_threads", "64",
            "--debug"
        ]
        
        print(f"处理: {fasta_path} -> {output_path}")
        try:
            subprocess.run(cmd, check=True)
            print(f"完成: {fasta_path}")
        except subprocess.CalledProcessError as e:
            print(f"错误: {fasta_path}, 返回码 {e.returncode}")
            # 继续处理下一个文件
            continue