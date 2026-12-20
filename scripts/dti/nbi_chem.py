import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix, csr_matrix
import heapq
import os

def load_data(filepath, drug_col, target_col):
    df = pd.read_csv(filepath)
    drug_ids = df[drug_col].astype(str).tolist()
    target_ids = df[target_col].astype(str).tolist()
    uni_drugs = sorted(set(drug_ids))
    uni_targets = sorted(set(target_ids))
    return drug_ids, target_ids, uni_drugs, uni_targets


def build_adjacency(drug_ids, target_ids, uni_drugs, uni_targets):
    drug2idx = {d: i for i, d in enumerate(uni_drugs)}
    target2idx = {t: j for j, t in enumerate(uni_targets)}
    n_drugs, n_targets = len(uni_drugs), len(uni_targets)

    rows = np.array([drug2idx[d] for d in drug_ids])
    cols = np.array([target2idx[t] for t in target_ids])

    # 去重：同一对只算 1 条边
    pairs = set(zip(rows.tolist(), cols.tolist()))
    rows = np.array([p[0] for p in pairs])
    cols = np.array([p[1] for p in pairs])
    data = np.ones(len(rows), dtype=np.float32)

    A = coo_matrix((data, (rows, cols)), shape=(n_drugs, n_targets)).tocsr()
    return A, drug2idx, target2idx, pairs


def nbi_predict(A, inv_target_deg, inv_drug_deg,
                uni_drugs, uni_targets, top_k=50):
    """逐药物预测"""
    n_drugs, n_targets = A.shape
    A_csc = A.tocsc()

    for i in range(n_drugs):
        start, end = A.indptr[i], A.indptr[i+1]
        t_list = A.indices[start:end]
        if len(t_list) == 0:
            continue

        # 步骤 1: w1
        w1 = np.zeros(n_drugs, dtype=np.float32)
        for t in t_list:
            cs, ce = A_csc.indptr[t], A_csc.indptr[t+1]
            k_list = A_csc.indices[cs:ce]
            w1[k_list] += inv_target_deg[t]

        # 步骤 2: w2
        w2 = w1 * inv_drug_deg

        # 步骤 3: score
        score = np.zeros(n_targets, dtype=np.float32)
        for j in range(n_targets):
            cs, ce = A_csc.indptr[j], A_csc.indptr[j+1]
            k_list = A_csc.indices[cs:ce]
            if len(k_list) > 0:
                score[j] = w2[k_list].sum()

        # 行内归一化
        mx = score.max()
        if mx > 0:
            score /= mx

        # 排除已知靶点
        known = set(t_list.tolist())
        candidates = [j for j in range(n_targets)
                      if j not in known and score[j] > 0]
        if not candidates:
            continue

        top = heapq.nlargest(top_k, candidates, key=lambda j: score[j])
        for rank, j in enumerate(top, 1):
            yield {
                "Drug":   uni_drugs[i],
                "Target": uni_targets[j],
                "Score":  float(score[j]),
                "Rank":   rank,
            }


def main(input_csv, output_dir,
         drug_col="drug_chembl_id", target_col="target_chembl_id",
         top_k=50, batch_size=500):

    os.makedirs(output_dir, exist_ok=True)

    drug_ids, target_ids, uni_drugs, uni_targets = load_data(
        input_csv, drug_col, target_col)
    print(f"边数: {len(drug_ids)}, 药物: {len(uni_drugs)}, 靶点: {len(uni_targets)}")

    A, drug2idx, target2idx, known = build_adjacency(
        drug_ids, target_ids, uni_drugs, uni_targets)
    print(f"A: {A.shape}, nnz={A.nnz}")

    deg_t = np.asarray(A.sum(axis=0)).ravel()
    deg_d = np.asarray(A.sum(axis=1)).ravel()
    inv_t = np.where(deg_t > 0, 1.0 / deg_t, 0.0).astype(np.float32)
    inv_d = np.where(deg_d > 0, 1.0 / deg_d, 0.0).astype(np.float32)

    gen = nbi_predict(A, inv_t, inv_d, uni_drugs, uni_targets, top_k=top_k)

    buffer = []
    file_idx = 0
    for i, rec in enumerate(gen):
        buffer.append(rec)
        if (i + 1) % batch_size == 0:
            df = pd.DataFrame(buffer)
            path = os.path.join(output_dir, f"predict_{file_idx:04d}.csv")
            df.to_csv(path, index=False, encoding="utf-8-sig")
            print(f"已写 {path}  ({len(df)} 行)")
            buffer.clear()
            file_idx += 1

    if buffer:
        df = pd.DataFrame(buffer)
        path = os.path.join(output_dir, f"predict_{file_idx:04d}.csv")
        df.to_csv(path, index=False, encoding="utf-8-sig")
        print(f"已写 {path}  ({len(df)} 行)")

    print("完成！")


if __name__ == "__main__":
    main(
        input_csv = "E:/data/dti_0929/nbi/nbi_list.csv",
        output_dir= "E:/data/dti_0929/nbi/predictions/",
        drug_col  = "drug_chembl_id",
        target_col= "target_chembl_id",
        top_k     = 50,
        batch_size= 10000,
    )