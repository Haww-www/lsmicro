# ============================================================
# 下载路由：批量元数据（CSV→ZIP）/ FASTA 打包 / 单条序列
#            列表页勾选下载（selected / selection-ids）
# ============================================================
import os
import re
import subprocess

from flask import Blueprint, request, jsonify, Response, current_app
from sqlalchemy import select as sa_select

from db import engine
from search import Searcher
from config import DNA_SUBDIRS, PRO_SUBDIRS, SELECTION_MAX_ROWS
from limiter import rate_limit
from utils import _sql_to_zip_response, _zip_fasta_dirs

bp = Blueprint("downloads", __name__)


# ============================================================
# 单条 AMR 序列下载（samtools faidx）
# ============================================================
@bp.route('/tools/download/sequences/<id>', methods=['GET'])
@rate_limit(10)
def download_sequences(id):
    """
    根据 AMR id 下载预测序列（DNA 或蛋白质）。
      /tools/download/sequences/1149615?type=dna
      /tools/download/sequences/1149615?type=protein
    """
    # 1. 参数检查
    seq_type = request.args.get('type', '').lower()
    if seq_type not in ('dna', 'protein'):
        return jsonify({'code': 400, 'message': "Invalid type. Must be 'dna' or 'protein'."}), 400

    # 2. 查询 fasta 路径
    searcher = Searcher(engine, 'amr')
    if seq_type == 'dna':
        file_field, filename_suffix = 'amr.dna_file', 'dna'
    else:
        file_field, filename_suffix = 'amr.pro_file', 'protein'

    try:
        result = searcher.search(
            select_fields=[file_field],
            where=[{'field': 'amr.id', 'op': '=', 'value': id}],
        )
    except Exception as e:
        return jsonify({'code': 500, 'message': f'Database query failed: {e}'}), 500

    rows = result.get("data") or []
    if not rows:
        return jsonify({'code': 404, 'message': 'Record not found'}), 404

    row = rows[0]
    fasta_path = row.get(file_field) or row.get(file_field.split('.')[-1])
    if not fasta_path:
        return jsonify({'code': 404, 'message': 'FASTA file path is empty'}), 404

    if not os.path.exists(fasta_path):
        return jsonify({'code': 404, 'message': f'FASTA file not found: {fasta_path}'}), 404

    # 3. 用 samtools faidx 提取
    seq_name = str(id)
    fai_path = fasta_path + '.fai'
    try:
        if not os.path.exists(fai_path):
            subprocess.run(['samtools', 'faidx', fasta_path],
                           capture_output=True, text=True, check=True, timeout=30)
        proc = subprocess.run(['samtools', 'faidx', fasta_path, seq_name],
                              capture_output=True, text=True, check=True, timeout=30)
        fasta_content = proc.stdout
    except FileNotFoundError:
        return jsonify({'code': 500, 'message': 'samtools not found on server. Please install samtools.'}), 500
    except subprocess.TimeoutExpired:
        return jsonify({'code': 500, 'message': 'samtools faidx timed out (over 30 seconds)'}), 500
    except subprocess.CalledProcessError as e:
        return jsonify({'code': 500, 'message': f'samtools faidx failed: {e.stderr}'}), 500

    if not fasta_content or not fasta_content.strip():
        return jsonify({'code': 404, 'message': f'Sequence "{seq_name}" not found in FASTA file'}), 404

    # 4. 返回 FASTA
    filename = f'amr_{id}_{filename_suffix}.fasta'
    return Response(
        fasta_content,
        mimetype='text/plain',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


# ============================================================
# 批量元数据下载规格表
# 一处定义 SQL / CSV 名 / ZIP 名 / 勾选下载需要的主键信息：
#   /download/<key>            → 全量（Tools → Batch Download 用，内容不变）
#   /download/selected         → 勾选行（同一段 SQL 追加主键过滤，CSV 完全一致）
#   /download/selection-ids    → 按当前搜索/筛选条件取主键（Select all matching）
#
# 字段说明：
#   sql       完整的 SELECT（不带 WHERE，勾选下载需要在其后追加主键过滤）
#   csv/zip   ZIP 内的 CSV 名与下载文件名（与 Tools 批量下载保持完全一致）
#   table     勾选取主键时查询的主表 / 视图
#   pk_column 主键列名
#   pk_type   主键类型（str / int），前端回传值据此归一化
#   filter    勾选下载追加的 "WHERE ... IN (:ids)" 中使用的限定主键表达式
# ============================================================
DOWNLOAD_SPECS = {
    "pathogens": {
        "sql": """
        select
            p.id as lsmicro_id,
            p.genome_name as `name`,
            p.genbank_accession as genbank_accession,
            p.assembly_accession as assembly_accession,
            p.bioproject_accession as bioproject_accession,
            p.biosample_accession as biosample_accession,
            p.sra_accession as sra_accession,
            p.strain_taxon_id as taxon_id,
            t.kingdom as kingdom,
            t.phylum as phylum,
            t.`class` as `class`,
            t.`order` as `order`,
            t.`family` as `family`,
            t.genus as genus,
            t.species as species,
            p.strain as strain,
            p.host_common_name as `host`,
            p.isolation_country as isolation_country,
            m.host_health as host_health,
            m.other_clinical as clinical,
            m.isolation_source as isolation_source,
            m.isolation_date as isolation_date,
            a.`status` as `status`,
            a.quality as quality,
            a.platform as platform,
            a.`depth` as `depth`,
            a.`method` as `method`,
            a.`size` as `size`,
            a.gc_content as gc_content,
            a.cds as cds,
            a.contigs as contigs
        from pathogen p
        left join taxon_rank t on p.strain_taxon_id = t.ncbi_taxon_id
        left join metadata   m on p.id = m.strain_id
        left join `assembly` a on p.id = a.strain_id
        """,
        "csv": "pathogens.csv",
        "zip": "pathogens.zip",
        "table": "pathogen",
        "pk_column": "id",
        "pk_type": "str",
        "filter": "p.id",
    },
    "amr_metadata": {
        "sql": """
        select
            amr.id as lsmicro_amr_id,
            amr.aro as aro,
            amr.best_hit_aro as best_hit_aro,
            aro.amr_gene_family as amr_gene_family,
            aro.drug_class as drug_class,
            aro.resistance_mechanism as resistance_mechanism,
            aro.antibiotic as antibiotic,
            amr.start as `start`,
            amr.end as `end`,
            amr.strand as strand,
            amr.strain_id as lsmicro_pathogen_id,
            amr.source_strain as source_strain
        from amr
        left join aro on amr.aro = aro.aro
        """,
        "csv": "amr_metadata.csv",
        "zip": "amr_metadata.zip",
        "table": "amr",
        "pk_column": "id",
        "pk_type": "int",
        "filter": "amr.id",
    },
    "vf": {
        # 注意：vf 基表只有 id/source/qseqid/qstart/qend/pident/length/bitscore/
        # qcovhsp/vfg_id/strain_id，基因名与功能分类要经 vf_rank 关联，视图
        # vf_view 已做好这层 join，故导出与列表页共用 vf_view，保证列一致。
        "sql": """
        select
            vf.id as lsmicro_vf_id,
            vf.gene as gene,
            vf.vf as virulence_factor,
            vf.vfc as vfc,
            vf.source as source,
            vf.pident as pident,
            vf.bitscore as bitscore,
            vf.strain_id as lsmicro_pathogen_id,
            vf.source_strain as source_strain
        from vf_view vf
        """,
        "csv": "vf.csv",
        "zip": "vf.zip",
        "table": "vf_view",
        "pk_column": "id",
        "pk_type": "int",
        "filter": "vf.id",
    },
    "ppi": {
        "sql": """
        select
            ppi.ppi_id as lsmicro_ppi_id,
            ppi.prot1_id as prot1_id,
            ppi.prot1_name as prot1_name,
            ppi.prot2_id as prot2_id,
            ppi.prot2_name as prot2_name,
            ppi.interaction_type as interaction_type,
            ppi.score as score,
            ppi.species as source_species,
            ppi.strain_taxon_id as taxon_id
        from ppi
        """,
        "csv": "ppi.csv",
        "zip": "ppi.zip",
        "table": "ppi",
        "pk_column": "ppi_id",
        "pk_type": "int",
        "filter": "ppi.ppi_id",
    },
    "dti": {
        "sql": """
        select
            d.id as lsmicro_dti_id,
            d.amr_id as lsmicro_amr_id,
            a.best_hit_aro as `target`,
            a.aro as aro,
            d.drug_id as chembl_id,
            dr.drug_type as drug_type,
            dr.name as drug_name,
            dr.action_type as action_type,
            dr.mechanism as mechanism,
            d.score as score,
            a.strain_id as lsmicro_pathogen_id,
            a.source_strain as source_strain
        from dti d
        left join amr a on d.amr_id = a.id
        left join drug dr on dr.drug_id = d.drug_id
        """,
        "csv": "dti.csv",
        "zip": "dti.zip",
        "table": "dti_view",
        "pk_column": "dti_id",
        "pk_type": "int",
        "filter": "d.id",
    },
    "ast": {
        "sql": """
        select
            ast.id as lsmicro_ast_id,
            ast.antibiotic as antibiotic,
            ast.resistance_phenotype as resistance_phenotype,
            ast.measurement as measurement,
            ast.measurement_units as measurement_units,
            ast.measurement_sign as measurement_sign,
            ast.lab_method as lab_method,
            ast.biosample_id as biosample_id,
            ast.computational_method as computational_method,
            ast.computational_performance as computational_performance,
            ast.strain_id as lsmicro_pathogen_id,
            p.genome_name as pathogen_name
        from ast
        left join pathogen p on ast.strain_id = p.id
        """,
        "csv": "ast.csv",
        "zip": "ast.zip",
        "table": "ast",
        "pk_column": "id",
        "pk_type": "int",
        "filter": "ast.id",
    },
    "epitope": {
        "sql": """
        select
            epitope.id as lsmicro_epitope_id,
            epitope.protein_name as protein_name,
            epitope.`start` as `start`,
            epitope.`end` as `end`,
            epitope.`sequence` as `sequence`,
            epitope.protein_ncbi_id as protein_ncbi_id,
            epitope.protein_accession as protein_accession,
            epitope.total_assay as total_assay,
            epitope.bcell_assay as bcell_assay,
            epitope.tcell_assay as tcell_assay,
            epitope.mhc_assay as mhc_assay,
            epitope.taxon_id as taxon_id,
            epitope.species as source_species
        from epitope
        """,
        "csv": "epitope.csv",
        "zip": "epitope.zip",
        "table": "epitope",
        "pk_column": "id",
        "pk_type": "int",
        "filter": "epitope.id",
    },
    "amp": {
        "sql": "select * from amp",
        "csv": "amp.csv",
        "zip": "amp.zip",
        "table": "amp",
        "pk_column": "id",
        "pk_type": "str",
        "filter": "amp.id",
    },
}


def _spec_zip(key: str):
    """按 DOWNLOAD_SPECS 输出全量元数据（内容与旧路由完全一致）"""
    spec = DOWNLOAD_SPECS[key]
    return _sql_to_zip_response(spec["sql"], spec["csv"], spec["zip"])


# ============================================================
# 批量下载：元数据（CSV → ZIP）
# ============================================================
@bp.route('/download/pathogens')
@rate_limit(10)
def download_pathogens():
    return _spec_zip("pathogens")


@bp.route('/download/amr_metadata')
@rate_limit(10)
def download_amr_metadata():
    return _spec_zip("amr_metadata")


@bp.route('/download/vf')
@rate_limit(10)
def download_vf():
    return _spec_zip("vf")


@bp.route('/download/ppi')
@rate_limit(10)
def download_ppi():
    return _spec_zip("ppi")


@bp.route('/download/dti')
@rate_limit(10)
def download_dti():
    return _spec_zip("dti")


@bp.route('/download/ast')
@rate_limit(10)
def download_ast():
    return _spec_zip("ast")


@bp.route('/download/epitope')
@rate_limit(10)
def download_epitope():
    return _spec_zip("epitope")


@bp.route('/download/amp')
@rate_limit(10)
def download_amp():
    return _spec_zip("amp")


# ============================================================
# 列表页勾选下载
# ============================================================
def _normalise_ids(raw, pk_type: str):
    """
    前端回传的 id 列表 → 去重后的绑定参数值。
    int 主键强制转 int（非法值丢弃），str 主键按字符串保留。
    """
    if not isinstance(raw, (list, tuple)):
        return []

    cleaned, seen = [], set()
    for value in raw:
        if value is None:
            continue
        if pk_type == "int":
            try:
                key = int(str(value).strip())
            except (TypeError, ValueError):
                continue
        else:
            key = str(value).strip()
            if not key or len(key) > 64:
                continue
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(key)
    return cleaned


@bp.route('/download/selected', methods=['POST'])
@rate_limit(10)
def download_selected():
    """
    列表页勾选下载：POST JSON {module, ids: [...]}

    与 /download/<module> 共用同一段 SQL 与 CSV 列（内容完全一致），
    只在 SQL 末尾追加 "where <主键> in :ids"，单次最多 SELECTION_MAX_ROWS 条。
    """
    body = request.get_json(silent=True) or {}
    module = str(body.get("module") or "").strip()
    spec = DOWNLOAD_SPECS.get(module)
    if not spec:
        return jsonify({"error": f"Unknown module: {module}"}), 400

    ids = _normalise_ids(body.get("ids"), spec["pk_type"])
    if not ids:
        return jsonify({"error": "No valid row ids were provided."}), 400
    if len(ids) > SELECTION_MAX_ROWS:
        return jsonify({
            "error": f"Too many rows selected ({len(ids)}). "
                     f"At most {SELECTION_MAX_ROWS} rows can be downloaded at once."
        }), 413

    # 下载 SQL 本身不带 WHERE，这里追加主键过滤（占位符由 _sql_to_zip_response 绑定展开）
    sql = f"{spec['sql'].strip().rstrip(';')}\n        where {spec['filter']} in :ids"
    zip_name = spec["zip"][:-4] + "_selected.zip" if spec["zip"].endswith(".zip") else spec["zip"] + "_selected"

    return _sql_to_zip_response(
        sql, spec["csv"], zip_name,
        max_rows=SELECTION_MAX_ROWS, params={"ids": ids},
    )


# 列表页 ORDER BY 的排序超时预算（毫秒）：视图上带 join 列筛选再排序时，MySQL
# 会把所有命中行物化后 filesort（vf_view 上实测 21s），超过这个预算就退回「按
# 主键顺序取前 N 条」，前端会提示本次不是按列表顺序选的。
_SELECTION_ORDER_BUDGET_MS = 3000


def _parse_order_by(raw):
    """
    解析列表页的 orderBy 字符串（形如 "strain_taxon_id ASC" / "id DESC"）。
    只接受单个 "字段 [ASC|DESC]"，避免把任意 SQL 拼进语句。
    返回 (字段, 是否降序) 或 None。
    """
    if not isinstance(raw, str):
        return None

    parts = raw.strip().split()
    if len(parts) not in (1, 2):
        return None

    field = parts[0]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?", field):
        return None

    direction = (parts[1].upper() if len(parts) == 2 else "ASC")
    if direction not in ("ASC", "DESC"):
        return None

    return field, direction == "DESC"


def _is_timeout_error(exc) -> bool:
    """MySQL 的 MAX_EXECUTION_TIME 到点报 3024（不同驱动包装层数不同，按码/文案判断）"""
    orig = getattr(exc, "orig", exc)
    args = getattr(orig, "args", ())
    if args and args[0] == 3024:
        return True
    return "maximum statement execution time" in str(exc).lower()


@bp.route('/download/selection-ids', methods=['POST'])
@rate_limit(30)
def download_selection_ids():
    """
    「Select all matching」用：POST JSON {module, conditions: [...], order_by: "id DESC"}

    按当前页面的搜索 / 筛选条件在主表上查主键，返回最多 SELECTION_MAX_ROWS 个：
      - 带上列表页的排序时，取到的就是「列表里最前面的 N 条」；
      - 排序在视图上太慢（超过 _SELECTION_ORDER_BUDGET_MS）时自动退回按扫描顺序取，
        响应里 ordered=false，前端据此提示。
    超过上限时 truncated=true（前端提示只选中了前 N 条）。
    """
    body = request.get_json(silent=True) or {}
    module = str(body.get("module") or "").strip()
    spec = DOWNLOAD_SPECS.get(module)
    if not spec:
        return jsonify({"error": f"Unknown module: {module}"}), 400

    conditions = body.get("conditions") or []
    if not isinstance(conditions, list):
        return jsonify({"error": "conditions must be a list."}), 400

    try:
        searcher = Searcher(engine, spec["table"])
        pk_col = searcher._resolve_column(spec["pk_column"])
    except Exception as e:
        return jsonify({"error": f"Unsupported table or column: {e}"}), 400

    try:
        base = sa_select(pk_col).select_from(searcher.main_table)
        where_clause = searcher._build_where_condition(conditions)
        if where_clause is not None:
            base = base.where(where_clause)
    except (ValueError, TypeError) as e:
        return jsonify({"error": f"Invalid condition: {e}"}), 400
    except Exception as e:
        current_app.logger.error(f"[download] selection-ids condition failed: {e}", exc_info=True)
        return jsonify({"error": "Invalid condition."}), 400

    # 1) 先按列表页的排序取前 N+1 条（与 /search 看到的顺序一致）
    ordered = False
    order_spec = _parse_order_by(body.get("order_by"))
    values = None

    if order_spec:
        field, desc = order_spec
        try:
            order_col = searcher._resolve_column(field)
        except Exception:
            # 排序字段不在主表上（例如前端状态里残留的旧字段）：当作没给排序
            order_col = None

        if order_col is not None:
            try:
                ordered_stmt = (
                    base
                    .prefix_with(f"/*+ MAX_EXECUTION_TIME({_SELECTION_ORDER_BUDGET_MS}) */")
                    .order_by(order_col.desc() if desc else order_col.asc())
                    .limit(SELECTION_MAX_ROWS + 1)
                )
                with engine.connect() as conn:
                    values = list(conn.execute(ordered_stmt).scalars().all())
                ordered = True
            except Exception as e:
                if _is_timeout_error(e):
                    current_app.logger.info(
                        f"[download] selection-ids ordering exceeded "
                        f"{_SELECTION_ORDER_BUDGET_MS}ms, falling back to scan order: {e}"
                    )
                    values = None
                else:
                    current_app.logger.error(f"[download] selection-ids ordered query failed: {e}", exc_info=True)
                    return jsonify({"error": "Database query failed, please try again later."}), 500

    # 2) 排序不可用（太慢 / 前端没给 / 字段解析失败）时退回扫描顺序
    if values is None:
        try:
            with engine.connect() as conn:
                values = list(conn.execute(base.limit(SELECTION_MAX_ROWS + 1)).scalars().all())
        except Exception as e:
            current_app.logger.error(f"[download] selection-ids query failed: {e}", exc_info=True)
            return jsonify({"error": "Database query failed, please try again later."}), 500

    truncated = len(values) > SELECTION_MAX_ROWS
    values = values[:SELECTION_MAX_ROWS]

    def _order_key(value):
        # int 主键按数值升序，varchar 主键（pathogen / amp）按字符串升序
        return (0, int(value)) if isinstance(value, int) else (1, str(value))

    values.sort(key=_order_key)

    return jsonify({
        "code": 200,
        "ids": [str(v) for v in values],
        "count": len(values),
        "truncated": truncated,
        "ordered": ordered,
        "limit": SELECTION_MAX_ROWS,
    })


# ============================================================
# 批量下载：AMR FASTA 序列（DNA / Protein）
# ============================================================
@bp.route('/download/amr_sequences')
@rate_limit(10)
def download_amr_sequences():
    """
    下载 AMR 全部 FASTA 序列（不拼接，不按 ID 过滤）：
      /download/amr_sequences?type=dna
      /download/amr_sequences?type=protein

    ZIP 内部结构：
      fasta/dna_1/xxx.fasta
      fasta/dna_1149615/xxx.fasta
    """
    seq_type = request.args.get('type', '').lower()
    if seq_type not in ('dna', 'protein'):
        return jsonify({"error": "Invalid type. Must be 'dna' or 'protein'."}), 400

    subdirs = DNA_SUBDIRS if seq_type == 'dna' else PRO_SUBDIRS
    return _zip_fasta_dirs(subdirs, f"amr_{seq_type}.zip")
