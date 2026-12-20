# 将提取的序列转换成 fasta 格式

import csv

input = "E:/data/dti_0929/target/target_seq.csv"
output = "E:/data/dti_0929/target/target_seq.fasta"

with open(input, 'r', newline='', encoding='utf-8') as i, open(output, 'w', encoding='utf-8') as o:
    reader = csv.DictReader(i)
    for row in reader:
        accession = row.get('id', '').strip()
        sequence = row.get('sequence', '').strip()
        description = row.get('target_name', '').strip()  # 可选，作为描述
        if accession and sequence:
            # FASTA 头部：>accession 描述
            header = f">{accession}"
            if description:
                header += f" {description}"
            o.write(header + "\n")
            o.write(sequence + "\n")