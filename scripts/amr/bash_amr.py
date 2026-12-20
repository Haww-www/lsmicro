import subprocess
import glob
import os
import re

INPUT = "./data/genome_fasta_amrfinder/"
OUTPUT_BASE = "./output_vf/"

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
    # 在该子目录下查找所有 .fasta 文件
    fasta_files = glob.glob(os.path.join(batch_dir, "*.fasta"))
    
    for fasta_path in fasta_files:
        # 获取文件名（不含扩展名）
        base_name = os.path.splitext(os.path.basename(fasta_path))[0]
        # 构造输出文件路径
        output_file = os.path.join(OUTPUT_BASE, batch_name, f"{base_name}.amr.tsv")
        
        # 创建输出目录
        os.makedirs(os.path.dirname(output_file), exist_ok=True)
        
        # 构建 AMRFinderPlus 命令（不指定物种）
        cmd = [
            "amrfinder",
            "-n", fasta_path,
            "--plus",           # plus模式：包含毒力、消毒剂抗性等
            "--name", base_name,  # 样本名称
            "--threads", "32"      # 使用4个线程
        ]
        
        # 将输出重定向到文件
        cmd_str = " ".join(cmd)
        full_cmd = f"{cmd_str} > {output_file}"
        
        print(f"处理: {fasta_path} -> {output_file}")
        try:
            subprocess.run(full_cmd, shell=True, check=True, executable="/bin/bash")
            print(f"完成: {fasta_path}")
        except subprocess.CalledProcessError as e:
            print(f"错误: {fasta_path}, 返回码 {e.returncode}")
            continue

print("\n所有样本处理完成！")