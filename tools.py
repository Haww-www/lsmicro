from Bio.Blast import NCBIWWW, NCBIXML
import time
import re

def blast_search(sequence, program='blastp', max_retries=2):
    """
    使用 NCBI BLAST 在线工具搜索序列，返回前 5 条比对结果。
    自动处理 FASTA 格式，只保留字母字符。
    """
    # 1. 按行拆分，提取序列部分（忽略 FASTA 头行）
    lines = sequence.strip().splitlines()
    seq_parts = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith('>'):   # FASTA 头行，跳过
            continue
        seq_parts.append(line)     # 序列行

    # 2. 合并并只保留字母（A-Z, a-z）
    raw_seq = ''.join(seq_parts)
    clean_seq = re.sub(r'[^A-Za-z]', '', raw_seq)   # 移除所有非字母字符

    if len(clean_seq) == 0:
        raise ValueError("No valid sequence data detected. Please provide a nucleotide or amino acid sequence.")

    # 3. 长度限制（NCBI 对长序列有限制）
    MAX_LEN = 10000
    if len(clean_seq) > MAX_LEN:
        raise ValueError(f"Sequence length exceeds {MAX_LEN}; please shorten it and try again.")

    # 4. 选择数据库，并校验序列字符集
    if program == 'blastp':
        database = 'nr'
        valid_chars = set("ACDEFGHIKLMNPQRSTVWYX")
        char_label = "amino acid"
    elif program == 'blastn':
        database = 'nt'
        valid_chars = set("ATCGUN")
        char_label = "nucleotide"
    else:
        raise ValueError("program must be 'blastp' or 'blastn'")

    invalid = set(clean_seq.upper()) - valid_chars
    if invalid:
        raise ValueError(
            f"Sequence contains invalid {char_label} characters: {''.join(sorted(invalid))}"
        )

    # 5. 带重试的 BLAST 请求（timeout=60 防止长时间阻塞）
    for attempt in range(max_retries + 1):
        try:
            result_handle = NCBIWWW.qblast(program, database, clean_seq, timeout=60)
            break
        except Exception as e:
            if attempt < max_retries:
                time.sleep(2 ** attempt)   # 指数退避
                continue
            # 所有重试失败，抛出包含原始错误的异常
            raise RuntimeError(f"BLAST service is temporarily unavailable, please try again later ({str(e)})")

    # 6. 解析 XML 结果
    blast_records = NCBIXML.parse(result_handle)
    try:
        record = next(blast_records)
    except StopIteration:
        # BLAST 无结果
        return []

    hits = []
    for alignment in record.alignments[:5]:
        if alignment.hsps:
            hsp = alignment.hsps[0]
            hits.append({
                'hit_id': alignment.hit_id,
                'hit_description': alignment.hit_def,
                'evalue': hsp.expect,
                'score': hsp.score,
                'length': hsp.align_length
            })
    return hits


# 示例用法
if __name__ == "__main__":
    # 测试蛋白序列（一小段人源血红蛋白 alpha 亚基）
    protein_seq = "MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSHGSAQVKGHGKKVADALTNAVAHVDDMPNALSALSDLHAHKLRVDPVNFKLLSHCLLVTLAAHLPAEFTPAVHASLDKFLASVSTVLTSKYR"
    result = blast_search(protein_seq, 'blastp')
    for i, hit in enumerate(result, 1):
        print(f"Hit {i}:")
        print(f"  ID: {hit['hit_id']}")
        print(f"  Description: {hit['hit_description']}")
        print(f"  E-value: {hit['evalue']:.2e}")
        print(f"  Score: {hit['score']}")
        print(f"  Alignment length: {hit['length']}")
        print()