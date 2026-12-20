# ============================================================
# Genome Browser：预测注释轨道（客户端从 NCBI 自行下载基因组/官方注释）
# ============================================================
import re

from flask import Blueprint, request, jsonify, Response, abort

from sqlalchemy import text

from db import engine

bp = Blueprint("genome", __name__)

_ACC_RE = re.compile(r'^[A-Za-z0-9_.\-]+$')


def _get_accession_for_strain(strain_id: str):
    """
    Get assembly_accession / genbank_accession from the pathogen table.
    Returns (accession, type) or (None, None).
    """
    sql = text("""
        SELECT assembly_accession, genbank_accession
        FROM pathogen
        WHERE id = :sid
        LIMIT 1
    """)
    with engine.connect() as conn:
        row = conn.execute(sql, {"sid": strain_id}).mappings().first()
    if not row:
        return None, None
    asm = (row.get("assembly_accession") or "").strip()
    gb  = (row.get("genbank_accession") or "").strip()
    if asm:
        return asm, "assembly"
    if gb:
        return gb, "nuccore"
    return None, None


@bp.route('/genome/<strain_id>/info')
def genome_info(strain_id):
    """Return the strain's NCBI accession so the client can download directly."""
    if not _ACC_RE.match(strain_id):
        return jsonify({"error": "invalid strain id"}), 400

    acc, acc_type = _get_accession_for_strain(strain_id)
    if not acc:
        return jsonify({"error": "No assembly/genbank accession available for this pathogen."}), 404

    return jsonify({"accession": acc, "accession_type": acc_type})


@bp.route('/genome/<strain_id>/genes.gff3')
def genome_genes(strain_id):
    """Dynamically generate GFF3 annotation from amr_detail + vf_detail views."""
    if not _ACC_RE.match(strain_id):
        abort(400)

    sql = text("""
        SELECT 'amr' AS src,
               `AMR ID` AS fid,
               `Start`  AS s,
               `End`    AS e,
               `Strand` AS strand,
               `Best Hit Gene` AS name,
               `Gene Family`   AS note
        FROM amr_detail
        WHERE `Strain ID` = :sid

        UNION ALL

        SELECT 'vf',
               id,
               start,
               end,
               '.',
               vf_name,
               vf_desc
        FROM vf_detail
        WHERE strain_id = :sid
    """)

    with engine.connect() as conn:
        rows = list(conn.execute(sql, {"sid": strain_id}).mappings())

    # The first reference contig name is supplied by the client (parsed from the
    # FASTA it downloaded), since the genome is no longer cached server-side.
    contig_default = re.sub(r'[^A-Za-z0-9_.\-|]', '', request.args.get("contig", "chr1")) or "chr1"

    lines = ["##gff-version 3"]
    for r in rows:
        try:
            start = max(int(r["s"]) - 1, 0)   # 1-based → 0-based
            end = int(r["e"])
        except (TypeError, ValueError):
            continue

        strand = r["strand"] if r["strand"] in ('+', '-') else '.'

        # Clean spaces/semicolons from attribute values to keep GFF3 well-formed
        def clean(v):
            return str(v or "").replace(";", ",").replace("\t", " ").replace("\n", " ")

        source_tool = r["src"]  # "amr" or "vf"
        attrs = (
            f"ID={source_tool}_{r['fid']}"
            f";Name={clean(r['name'])}"
            f";Note=PREDICTED by LSmicro: {clean(r['note'])}"
            f";prediction=true"
            f";source_tool={source_tool}"
        )
        lines.append(
            f"{contig_default}\tLSmicro_predicted\t{source_tool}\t{start}\t{end}\t.\t{strand}\t.\t{attrs}"
        )

    return Response("\n".join(lines), mimetype='text/plain')