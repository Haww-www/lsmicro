#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NBI 药物靶点预测 - 服务器优化版本
支持多进程、自动分块输出、断点续传（可选）
适用于大规模 DTI 数据（百万级药物，千万级互作）
"""

import sys
import os
import argparse
import time
import logging
import heapq
import csv
from collections import defaultdict
import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from multiprocessing import Pool, cpu_count
import signal

# ------------------------------------------------------------
# 日志配置
# ------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("nbi_predict.log"),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# ------------------------------------------------------------
# 数据加载与邻接矩阵构建
# ------------------------------------------------------------
def load_data(filepath):
    """读取已知 DTI，返回原始 ID 列表及去重后的药物、靶点列表"""
    logger.info(f"Loading data from {filepath}")
    df = pd.read_csv(filepath)
    drug_ids = df['molregno'].tolist()
    target_ids = df['tid'].tolist()
    uni_drugs = sorted(np.unique(drug_ids).tolist())
    uni_targets = sorted(np.unique(target_ids).tolist())
    logger.info(f"Known interactions: {len(drug_ids)}")
    logger.info(f"Unique drugs: {len(uni_drugs)}, unique targets: {len(uni_targets)}")
    return drug_ids, target_ids, uni_drugs, uni_targets

def build_adjacency(drug_ids, target_ids, uni_drugs, uni_targets):
    """构建二部图邻接矩阵 A (n_drugs × n_targets)，返回 CSR 格式"""
    drug2idx = {d: i for i, d in enumerate(uni_drugs)}
    target2idx = {t: j for j, t in enumerate(uni_targets)}
    n_drugs = len(uni_drugs)
    n_targets = len(uni_targets)
    rows = [drug2idx[d] for d in drug_ids]
    cols = [target2idx[t] for t in target_ids]
    data = np.ones(len(rows), dtype=np.float32)
    A_coo = coo_matrix((data, (rows, cols)), shape=(n_drugs, n_targets))
    A = A_coo.tocsr()
    logger.info(f"Adjacency matrix shape: {A.shape}, nnz: {A.nnz}")
    return A, drug2idx, target2idx

# ------------------------------------------------------------
# 核心预测函数（单个药物）
# ------------------------------------------------------------
def predict_one_drug(i, A_csr, A_csc, inv_target_deg, inv_drug_deg,
                     uni_drugs, uni_targets, top_k, include_known):
    """对单个药物进行 NBI 预测，返回预测记录列表"""
    start, end = A_csr.indptr[i], A_csr.indptr[i+1]
    t_list = A_csr.indices[start:end]
    if len(t_list) == 0:
        return []

    # 步骤1: 计算 w2 (字典形式)
    w2_dict = defaultdict(float)
    for t in t_list:
        col_start, col_end = A_csc.indptr[t], A_csc.indptr[t+1]
        k_list = A_csc.indices[col_start:col_end]
        for k in k_list:
            w2_dict[k] += inv_target_deg[t]
    for k in list(w2_dict.keys()):
        w2_dict[k] *= inv_drug_deg[k]

    # 步骤2: 计算靶点得分
    score_dict = defaultdict(float)
    for k, w2k in w2_dict.items():
        k_start, k_end = A_csr.indptr[k], A_csr.indptr[k+1]
        for j in A_csr.indices[k_start:k_end]:
            score_dict[j] += w2k

    if not score_dict:
        return []

    indices = list(score_dict.keys())
    scores = np.array([score_dict[j] for j in indices])
    max_score = scores.max()
    if max_score > 0:
        scores /= max_score

    known_set = set(t_list) if not include_known else set()
    candidates = [(indices[idx], scores[idx]) for idx in range(len(indices))
                  if indices[idx] not in known_set and scores[idx] > 0]
    if not candidates:
        return []

    top_items = heapq.nlargest(top_k, candidates, key=lambda x: x[1])
    drug_id = uni_drugs[i]
    return [{
        'Drug': drug_id,
        'Target': uni_targets[j],
        'Score': float(scr),
        'Rank': rank,
        'Label': 'Predicted'
    } for rank, (j, scr) in enumerate(top_items, 1)]

def predict_wrapper(args):
    """包装函数，用于多进程解包"""
    return predict_one_drug(*args)

# ------------------------------------------------------------
# 主流程（支持并行和断点续传）
# ------------------------------------------------------------
def run_predictions(args):
    """主执行函数"""
    start_time = time.time()

    # 1. 加载数据
    drug_ids, target_ids, uni_drugs, uni_targets = load_data(args.input)

    # 2. 构建邻接矩阵
    A, _, _ = build_adjacency(drug_ids, target_ids, uni_drugs, uni_targets)
    A_csr = A.tocsr()
    A_csc = A.tocsc()

    # 3. 预计算度的倒数
    target_deg = np.asarray(A_csr.sum(axis=0)).flatten()
    drug_deg   = np.asarray(A_csr.sum(axis=1)).flatten()
    inv_target_deg = np.where(target_deg > 0, 1.0 / target_deg, 0.0)
    inv_drug_deg   = np.where(drug_deg   > 0, 1.0 / drug_deg, 0.0)

    total_drugs = A_csr.shape[0]
    logger.info(f"Total drugs to process: {total_drugs}")

    # 4. 确定进程数
    if args.workers <= 0:
        args.workers = cpu_count()
    logger.info(f"Using {args.workers} worker processes")

    # 5. 断点续传支持（读取已处理的药物索引）
    processed_set = set()
    if args.resume and os.path.exists(args.output):
        logger.info("Resume mode: scanning existing output files")
        # 假设输出文件命名模式为 predictions_*.csv
        import glob
        for f in glob.glob(f"{args.output_dir}/predictions_*.csv"):
            # 从文件名提取已处理的药物索引范围（自定义逻辑）
            # 简化：读取已存在文件中的最大药物ID，这里省略具体实现
            pass
        # 更简单的方式：记录每个药物是否已完成（需要额外保存进度文件）
        progress_file = args.output_dir + "/progress.txt"
        if os.path.exists(progress_file):
            with open(progress_file, 'r') as pf:
                processed_set = set(int(line.strip()) for line in pf)
            logger.info(f"Resuming from {len(processed_set)} already processed drugs")
    else:
        # 清空输出目录
        os.makedirs(args.output_dir, exist_ok=True)
        # 保留进度文件

    # 6. 准备任务列表（跳过已处理的药物）
    tasks = []
    for i in range(total_drugs):
        if i in processed_set:
            continue
        tasks.append((i, A_csr, A_csc, inv_target_deg, inv_drug_deg,
                      uni_drugs, uni_targets, args.top_k, args.include_known))

    logger.info(f"Remaining drugs to process: {len(tasks)}")

    # 7. 并行执行
    buffer = []
    part_idx = 0
    records_in_part = 0
    current_part_file = None

    # 辅助函数：写入当前分片
    def flush_buffer():
        nonlocal part_idx, records_in_part, current_part_file
        if not buffer:
            return
        part_idx += 1
        current_part_file = os.path.join(args.output_dir, f"predictions_{part_idx:06d}.csv")
        df = pd.DataFrame(buffer)
        df.to_csv(current_part_file, index=False)
        logger.info(f"Written {len(buffer)} predictions to {current_part_file}")
        buffer.clear()
        records_in_part = 0

    # 进度计数器
    processed_count = 0
    last_log_time = time.time()

    if args.workers == 1:
        # 单进程顺序执行
        for i in range(len(tasks)):
            records = predict_one_drug(*tasks[i])
            if records:
                buffer.extend(records)
                records_in_part += len(records)
            processed_count += 1
            if processed_count % 1000 == 0:
                logger.info(f"Processed {processed_count}/{len(tasks)} drugs, buffered {len(buffer)} records")
            if records_in_part >= args.batch_records:
                flush_buffer()
            # 定期保存进度
            if processed_count % 10000 == 0:
                with open(os.path.join(args.output_dir, "progress.txt"), 'a') as pf:
                    for t in tasks[processed_count-10000:processed_count]:
                        pf.write(f"{t[0]}\n")
        flush_buffer()
    else:
        # 多进程
        with Pool(processes=args.workers) as pool:
            # imap_unordered 流式返回
            for records in pool.imap_unordered(predict_wrapper, tasks, chunksize=args.chunksize):
                if records:
                    buffer.extend(records)
                    records_in_part += len(records)
                processed_count += 1
                if processed_count % 1000 == 0:
                    now = time.time()
                    if now - last_log_time > 30:  # 每30秒输出一次
                        logger.info(f"Processed {processed_count}/{len(tasks)} drugs, buffered {len(buffer)} records")
                        last_log_time = now
                if records_in_part >= args.batch_records:
                    flush_buffer()
                # 定期保存进度
                if processed_count % 10000 == 0:
                    # 注意：这里需要知道哪些任务已完成，但imap_unordered返回顺序不确定，为了简单可每批全量写
                    # 实际生产可用更稳健的方法（如使用队列）
                    pass
            flush_buffer()

    # 8. 合并所有分片（可选）
    if args.merge:
        logger.info("Merging all part files...")
        all_files = sorted([os.path.join(args.output_dir, f) for f in os.listdir(args.output_dir)
                            if f.startswith("predictions_") and f.endswith(".csv")])
        if all_files:
            # 合并第一份文件带表头，其余追加
            df_all = pd.concat([pd.read_csv(f) for f in all_files], ignore_index=True)
            merged_path = os.path.join(args.output_dir, "all_predictions.csv")
            df_all.to_csv(merged_path, index=False)
            logger.info(f"Merged {len(all_files)} files into {merged_path}")

    elapsed = time.time() - start_time
    logger.info(f"Prediction completed in {elapsed:.2f} seconds")

# ------------------------------------------------------------
# 命令行参数解析
# ------------------------------------------------------------
def parse_args():
    parser = argparse.ArgumentParser(description="NBI Drug-Target Interaction Prediction")
    parser.add_argument("-i", "--input", required=True, help="Input CSV file with columns 'molregno' and 'tid'")
    parser.add_argument("-o", "--output_dir", required=True, help="Output directory for prediction files")
    parser.add_argument("-k", "--top_k", type=int, default=100, help="Number of top predictions per drug (default: 100)")
    parser.add_argument("-w", "--workers", type=int, default=0, help="Number of worker processes (0 = auto detect)")
    parser.add_argument("-b", "--batch_records", type=int, default=500000,
                        help="Number of prediction records to buffer before writing (default: 500000)")
    parser.add_argument("-c", "--chunksize", type=int, default=100,
                        help="Chunksize for multiprocessing (default: 100)")
    parser.add_argument("--include_known", action="store_true", help="Include known interactions in output")
    parser.add_argument("--resume", action="store_true", help="Resume from last progress (experimental)")
    parser.add_argument("--merge", action="store_true", help="Merge all part CSV files into one")
    return parser.parse_args()

if __name__ == "__main__":
    args = parse_args()
    # 忽略 Ctrl+C 信号，保证池子能干净关闭
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    run_predictions(args)