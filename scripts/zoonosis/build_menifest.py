#!/usr/bin/env python3
# 提取下载后的 fasta 元数据
import os
import csv
from collections import defaultdict

root = "E:/data/fasta"
meta_dir = "E:/data/vf/statistic"
os.makedirs(meta_dir, exist_ok=True)

records = []

for batch in os.listdir(root):
    bdir = os.path.join(root, batch)
    if not os.path.isdir(bdir) or not batch.startswith("batch_"):
        continue

    for f in os.listdir(bdir):
        ext = None
        for e in (".fna", ".faa", ".gff"):
            if f.endswith(e):
                ext = e[1:]
                sample = f[:-len(e)]
                break

        if ext:
            records.append((sample, batch, ext, os.path.join(bdir, f)))

records.sort()

# 1) files.tsv：每个文件一行
with open(os.path.join(meta_dir, "files.tsv"), "w", newline="") as fh:
    w = csv.writer(fh, delimiter="\t")
    w.writerow(["sample", "batch", "ext", "path"])
    for r in records:
        w.writerow(r)

# 2) 汇总到样本级
samples = defaultdict(lambda: {"batches": set(), "paths": defaultdict(list)})

for sample, batch, ext, path in records:
    samples[sample]["batches"].add(batch)
    samples[sample]["paths"][ext].append(path)

# 3) sample_manifest.tsv：每个微生物一行
with open(os.path.join(meta_dir, "sample_manifest.tsv"), "w", newline="") as fh:
    w = csv.writer(fh, delimiter="\t")
    w.writerow([
        "sample", "batches", "has_fna", "has_faa", "has_gff",
        "use", "fna_path", "faa_path", "gff_path", "note"
    ])

    for sample in sorted(samples):
        d = samples[sample]
        paths = d["paths"]

        fna = paths.get("fna", [])
        faa = paths.get("faa", [])
        gff = paths.get("gff", [])

        note = []
        if len(d["batches"]) > 1:
            note.append("multi_batch")
        if len(fna) > 1:
            note.append("multi_fna")
        if len(faa) > 1:
            note.append("multi_faa")
        if len(gff) > 1:
            note.append("multi_gff")
        if not fna:
            note.append("no_fna")
        if not gff:
            note.append("no_gff")

        # 有 faa 用 blastp；无 faa 时，如果毒力库是蛋白库，应该用 blastx
        use = "blastp" if faa else "blastx"

        w.writerow([
            sample,
            ",".join(sorted(d["batches"])),
            "yes" if fna else "no",
            "yes" if faa else "no",
            "yes" if gff else "no",
            use,
            fna[0] if fna else "",
            faa[0] if faa else "",
            gff[0] if gff else "",
            ";".join(note)
        ])