#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 E:/data/vf/interim/{blastp,blastn} 下的文件按批次移动（不是复制）到
    E:/data/vf/interim/blastp/batch_001/
    E:/data/vf/interim/blastn/batch_001/
"""

import os
import shutil
from math import ceil

# ============ 配置 ============
BASE_DIR   = "E:/data/vf/interim"
BATCH_SIZE = 1500

TASKS = {
    "blastp": ".faa",
    "blastn": ".fna",
}
# ==============================


def split_one(task: str, ext: str):
    src_dir = os.path.join(BASE_DIR, task)
    if not os.path.isdir(src_dir):
        print(f"[跳过] {task}: 目录不存在 -> {src_dir}")
        return

    # 只取顶层文件，排除已有 batch_xxx 子目录
    files = sorted(
        f for f in os.listdir(src_dir)
        if os.path.isfile(os.path.join(src_dir, f)) and f.endswith(ext)
    )
    total = len(files)
    if total == 0:
        print(f"[{task}] 没有待分批的 {ext} 文件（可能已经分批过）")
        return

    n_batches = ceil(total / BATCH_SIZE)
    print(f"\n[{task}] 待处理 {total} 个 {ext} 文件，切成 {n_batches} 批（每批 {BATCH_SIZE}）")

    for i in range(n_batches):
        batch_name = f"batch_{i+1:03d}"
        batch_dir = os.path.join(src_dir, batch_name)
        os.makedirs(batch_dir, exist_ok=True)

        chunk = files[i * BATCH_SIZE:(i + 1) * BATCH_SIZE]
        moved = 0
        skipped = 0

        for name in chunk:
            src = os.path.join(src_dir, name)
            dst = os.path.join(batch_dir, name)

            if os.path.exists(dst):
                # 目标已存在：如果源还在，就删掉源（幂等，避免残留）
                if os.path.exists(src):
                    os.remove(src)
                skipped += 1
                continue

            shutil.move(src, dst)
            moved += 1

        print(f"  {batch_name}: 移动 {moved} 个，跳过 {skipped} 个 -> {batch_dir}")


def main():
    for task, ext in TASKS.items():
        split_one(task, ext)


if __name__ == "__main__":
    main()