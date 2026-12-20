#!/bin/bash
# run_batch_per_file.sh <blastp|blastn> <batch_num>

set -e

TASK=$1
BATCH=$2

if [ "$TASK" != "blastp" ] && [ "$TASK" != "blastn" ]; then
    echo "错误: 参数必须是 blastp 或 blastn"
    exit 1
fi

WORK=~/blast
IN_DIR=$WORK/input
OUT_DIR=$WORK/output
PAD=$(printf "%03d" $BATCH)
SRC=/mnt/e/data/vf/interim/$TASK/batch_$PAD
DST=/mnt/e/data/vf/result/$TASK/batch_$PAD

# ============ 防呆 ============
if [ "$IN_DIR" = "$OUT_DIR" ]; then
    echo "❌ 输入输出目录不能相同"
    exit 1
fi
mkdir -p "$IN_DIR" "$OUT_DIR" "$DST"
if [ "$(stat -c %i "$IN_DIR")" = "$(stat -c %i "$OUT_DIR")" ]; then
    echo "❌ 输入输出指向同一位置"
    exit 1
fi

# ============ 参数 ============
EVALUE=1e-5
MAX_TARGET=5
PARALLEL=20
THREADS=1

# 注意：这里定义的是不含 "6" 的字段部分，实际用时直接写在命令里
OUTFMT_FIELDS="qseqid qstart qend sseqid pident length evalue bitscore qcovhsp mismatch gapopen sstart send"
HEADER=$(printf "qseqid\tqstart\tqend\tsseqid\tpident\tlength\tevalue\tbitscore\tqcovhsp\tmismatch\tgapopen\tsstart\tsend")
# ==============================

if [ ! -d "$SRC" ]; then
    echo "❌ 输入目录不存在: $SRC"
    exit 1
fi

rm -rf "$IN_DIR"/*
rm -rf "$OUT_DIR"/*

echo "===== [$TASK / batch_$PAD] ====="
echo "WSL 输入: $IN_DIR"
echo "WSL 输出: $OUT_DIR"
echo "E 盘结果: $DST"
echo ""

cp $SRC/* "$IN_DIR/"

if [ "$TASK" = "blastp" ]; then
    DIAMOND_DB=$WORK/database/vf_pro/vfdb_prot.dmnd
    if [ ! -f "$DIAMOND_DB" ]; then
        echo "❌ DIAMOND 库不存在: $DIAMOND_DB"
        exit 1
    fi

    cd "$IN_DIR"
    # DIAMOND 的 --outfmt 语法：字段用空格分隔，不用引号包整串
    ls *.faa | xargs -P $PARALLEL -I {} bash -c '
        f="{}"
        s="${f%.faa}"
        diamond blastp \
            -q "'"$IN_DIR"'/$f" \
            -d "'"$DIAMOND_DB"'" \
            --outfmt 6 qseqid qstart qend sseqid pident length evalue bitscore qcovhsp mismatch gapopen sstart send \
            -e '"$EVALUE"' \
            -k '"$MAX_TARGET"' \
            --threads '"$THREADS"' \
            -o "'"$OUT_DIR"'/${s}.tsv"
    '

elif [ "$TASK" = "blastn" ]; then
    BLAST_DB=$WORK/database/vf_nt/vf_nt
    if [ ! -f "${BLAST_DB}.nin" ] && [ ! -f "${BLAST_DB}.nsq" ]; then
        echo "❌ BLAST 核酸库不存在: $BLAST_DB"
        exit 1
    fi

    cd "$IN_DIR"
    # BLAST+ 的 -outfmt 语法：整串（含 6）必须是一个参数，用双引号包起来
    ls *.fna | xargs -P $PARALLEL -I {} bash -c '
        f="{}"
        s="${f%.fna}"
        blastn \
            -query "'"$IN_DIR"'/$f" \
            -db "'"$BLAST_DB"'" \
            -outfmt "6 qseqid qstart qend sseqid pident length evalue bitscore qcovhsp mismatch gapopen sstart send" \
            -evalue '"$EVALUE"' \
            -max_target_seqs '"$MAX_TARGET"' \
            -num_threads '"$THREADS"' \
            -out "'"$OUT_DIR"'/${s}.tsv"
    '
fi

echo ""
echo "--- 回传结果 ---"
cp $OUT_DIR/*.tsv "$DST/"

echo "--- 加表头 ---"
for f in "$DST"/*.tsv; do
    [ -e "$f" ] || continue
    tmp="${f}.tmp"
    printf "%s\n" "$HEADER" > "$tmp"
    cat "$f" >> "$tmp"
    mv "$tmp" "$f"
done

rm -rf "$IN_DIR"/*
rm -rf "$OUT_DIR"/*

n_files=$(ls "$DST"/*.tsv 2>/dev/null | wc -l)
echo ""
echo "[完成] $TASK batch_$PAD: $n_files 个 tsv -> $DST/"