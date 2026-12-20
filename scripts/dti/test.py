import pandas as pd

input = "E:\\data\\dti_0929\\blast\\1e-5\\blast_dti_1005_202610051131.csv"

pairs = pd.read_csv(input)
print("药物数:", pairs["drug"].nunique())
print("靶点数:", pairs["sseqid"].nunique())
print("药靶对数:", len(pairs))
print("每药平均靶点:", len(pairs)/pairs["drug"].nunique())