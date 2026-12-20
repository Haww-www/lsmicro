# ============================================================
# 网页路由：首页 / 各数据类型列表页 / 详情页
# ============================================================
from flask import Blueprint, render_template, request, jsonify, current_app, abort, redirect, url_for
from sqlalchemy import select as sa_select, func as sa_func

from db import engine
from search import Searcher
from utils import build_url_conditions

bp = Blueprint("pages", __name__)


def _run_search(main_table: str, **search_kwargs):
    """
    执行 Searcher.search 并统一异常处理。
    返回 (result, None) 或 (None, (error_response, status_code))。
    """
    try:
        searcher = Searcher(engine, main_table)
        return searcher.search(**search_kwargs), None
    except ValueError as e:
        return None, (jsonify({"error": f"Invalid parameter: {str(e)}"}), 400)
    except Exception as e:
        current_app.logger.error(f"Search failed: {str(e)}", exc_info=True)
        return None, (jsonify({"error": "Internal server error, please try again later."}), 500)


@bp.route('/')
def index():
    """首页"""
    return render_template('home.html')


# ---------- 跨模块模糊搜索结果页 ----------

# 结果页支持的检索类别；与 static/js/pages/search.js 的 CATEGORIES 保持一致（无 all）。
# 注意：路径用 /results 而非 /search —— api_bp 已占用 /search，且 pages_bp 先注册会遮蔽它。
SEARCH_SCOPES = ("pathogen", "gene", "host", "amr", "vf", "epitope")


@bp.route('/results')
def search_results():
    """跨模块模糊搜索结果页：?q=关键词&scope=类别"""
    q = (request.args.get("q") or "").strip()
    scope = (request.args.get("scope") or "").strip().lower()
    if scope not in SEARCH_SCOPES:
        scope = SEARCH_SCOPES[0]
    return render_template("search.html", q=q, scope=scope)


# ---------- Pathogens ----------
@bp.route("/pathogens/", defaults={"taxon_id": None})
@bp.route("/pathogens/<taxon_id>")
def pathogens(taxon_id):
    url_init = build_url_conditions(
        "pathogens",
        {"strain_taxon_id": taxon_id},
        request.args,
    )
    return render_template("pathogens.html", url_init=url_init)


@bp.route('/pathogens/detail/<strain_id>')
def pathogen_detail(strain_id: str):
    result, err = _run_search(
        'strain_detail',
        where=[{'field': "LSmicro ID", "op": "=", "value": strain_id}],
    )
    if err:
        return err
    detail = {"code": 200, "message": "success", "data": result.get("data", [])}
    return render_template('pathogen_detail.html', detail=detail)


@bp.route('/pathogens/accession/<accession>')
def pathogen_by_accession(accession: str):
    """
    按 NCBI assembly accession 跳转到本库的微生物详情页。

    EvoTree 的参考节点只知道 accession（如 GCF_000005845.2），不知道 LSmicro ID，
    这里反查 strain_detail 后再 302 到 /pathogens/detail/<LSmicro ID>。
    查不到时退回搜索页，避免给用户一个死链。
    """
    result, err = _run_search(
        'strain_detail',
        select_fields=["LSmicro ID"],
        where=[{'field': "Assembly Accession", "op": "=", "value": accession}],
    )
    if not err:
        rows = result.get("data") or []
        strain_id = rows[0].get("LSmicro ID") if rows else None
        if strain_id:
            return redirect(url_for('pages.pathogen_detail', strain_id=strain_id))
    return redirect(url_for('pages.search_results', q=accession, scope='pathogen'))


# ---------- AMR ----------
@bp.route('/amr/', defaults={'strain_id': None})
@bp.route('/amr/<strain_id>')
def amr(strain_id):
    url_init = build_url_conditions("amr", {"strain_id": strain_id}, request.args)
    return render_template('amr.html', url_init=url_init)


@bp.route('/amr/detail/<amr_id>')
def amr_detail(amr_id: str):
    result, err = _run_search(
        'amr_detail',
        where=[{'field': "AMR ID", "op": "=", "value": amr_id}],
    )
    if err:
        return err
    detail = {"code": 200, "message": "success", "data": result.get("data", [])}
    return render_template('amr_detail.html', detail=detail)


# ---------- VF ----------
@bp.route('/vf/', defaults={'strain_id': None})
@bp.route('/vf/<strain_id>')
def vf(strain_id=None):
    url_init = build_url_conditions("vf", {"strain_id": strain_id}, request.args)
    return render_template('vf.html', url_init=url_init)


@bp.route('/vf/detail/<vf_id>')
def vf_detail(vf_id: int):
    result, err = _run_search(
        'vf_detail',
        select_fields=['vf_detail.*'],
        where=[{'field': "vf_detail.id", "op": "=", "value": vf_id}],
    )
    if err:
        return err
    detail = {"code": 200, "message": "success", "data": result.get("data", [])}
    return render_template('vf_detail.html', detail=detail)


# ---------- Epitope ----------
@bp.route('/epitope/', defaults={'taxon_id': None})
@bp.route('/epitope/<taxon_id>')
def epitope(taxon_id=None):
    url_init = build_url_conditions("epitope", {"taxon_id": taxon_id}, request.args)
    return render_template('epitope.html', url_init=url_init)


@bp.route('/epitope/detail/<epitope_id>')
def epi_detail(epitope_id: int):
    result, err = _run_search(
        'epitope',
        select_fields=['taxon_rank.species', 'epitope.*'],
        where=[{'field': "id", "op": "=", "value": epitope_id}],
        joins=[{'table': "taxon_rank", 'type': "LEFT",
                'on': "taxon_rank.ncbi_taxon_id=epitope.taxon_id"}],
    )
    if err:
        return err
    detail = {"code": 200, "message": "success", "data": result.get("data", [])}
    return render_template('epitope_detail.html', detail=detail)


# ---------- PPI ----------
@bp.route('/ppi/', defaults={'strain_taxon_id': None})
@bp.route('/ppi/<strain_taxon_id>')
def ppi(strain_taxon_id=None):
    url_init = build_url_conditions("ppi", {"strain_taxon_id": strain_taxon_id}, request.args)
    return render_template('ppi.html', url_init=url_init)


@bp.route('/ppi/detail/<int:ppi_id>')
def ppi_detail(ppi_id: int):
    result, err = _run_search(
        'ppi',
        select_fields=['taxon_rank.species', 'ppi.*'],
        where=[{'field': "ppi_id", "op": "=", "value": ppi_id}],
        joins=[{'table': "taxon_rank", 'type': "LEFT",
                'on': "taxon_rank.ncbi_taxon_id=ppi.strain_taxon_id"}],
    )
    if err:
        return err
    detail = {"code": 200, "message": "success", "data": result.get("data", [])}
    return render_template('ppi_detail.html', detail=detail)


# ---------- DTI ----------
@bp.route('/dti/', defaults={'amr_id': None})
@bp.route('/dti/<amr_id>')
def dti(amr_id=None):
    url_init = build_url_conditions("dti", {"amr_id": amr_id}, request.args)
    return render_template('dti.html', url_init=url_init)


@bp.route('/dti/detail/<target_id>')
def dti_detail(target_id: str):
    result, err = _run_search(
        'dti_detail',
        select_fields=['dti_detail.*'],
        where=[{'field': 'dti_detail.dti_id', 'op': '=', 'value': target_id}],
        per_page=1,
    )
    if err:
        return err
    detail = {
        "code": 200,
        "message": "success",
        "data": result.get("data", [])   # 保持列表
    }
    return render_template('dti_detail.html', detail=detail, target_id=target_id)


# ---------- AMP ----------
@bp.route('/amp')
def amp():
    url_init = build_url_conditions("amp", {}, request.args)
    return render_template('amp.html', url_init=url_init)


@bp.route('/amp/detail/<amp_id>')
def amp_detail(amp_id: str):
    result, err = _run_search(
        'amp',
        select_fields=['amp.*'],
        where=[{'field': 'amp.id', 'op': '=', 'value': amp_id}],
        per_page=1,
    )
    if err:
        return err
    data = result.get('data', [])
    basic_info = data[0] if data else None
    detail = {"code": 200, "message": "success", "data": basic_info}
    return render_template('amp_detail.html', amp_data=detail, amp_id=amp_id)


# ---------- Host（畜禽宿主） ----------

# 宿主元信息；name 需与 pathogen.host_common_name 的取值对应（比较时忽略大小写）
HOSTS = {
    "pig": {
        "name": "Pig",
        "scientific_name": "Sus scrofa domesticus",
        "taxon_id": "9825",
        "group": "Mammal",
        "intro": (
            "Pigs account for the largest share of host-annotated strains in LSmicro and are a major "
            "reservoir of zoonotic and antimicrobial-resistant bacteria. Streptococcus suis, "
            "Salmonella enterica and Escherichia coli are among the pathogens most frequently "
            "sequenced from this host."
        ),
    },
    "cow": {
        "name": "Cow",
        "scientific_name": "Bos taurus",
        "taxon_id": "9913",
        "group": "Mammal",
        "intro": (
            "Cattle form the second largest livestock host group in LSmicro. Sequenced isolates are "
            "dominated by foodborne and mastitis-associated bacteria such as Escherichia coli, "
            "Staphylococcus aureus and Salmonella enterica, several of which are zoonotic."
        ),
    },
    "sheep": {
        "name": "Sheep",
        "scientific_name": "Ovis aries",
        "taxon_id": "9940",
        "group": "Mammal",
        "intro": (
            "Sheep harbour a broad range of ruminant pathogens, including zoonotic agents such as "
            "Brucella spp. and Campylobacter spp., alongside a substantial burden of antimicrobial "
            "resistance determinants shared with other livestock."
        ),
    },
    "chicken": {
        "name": "Chicken",
        "scientific_name": "Gallus gallus",
        "taxon_id": "9031",
        "group": "Bird",
        "intro": (
            "Chicken is the main avian host in LSmicro and a key reservoir of Campylobacter jejuni, "
            "Salmonella enterica and Escherichia coli — the leading bacterial causes of human "
            "foodborne infection worldwide."
        ),
    },
    "goat": {
        "name": "Goat",
        "scientific_name": "Capra hircus",
        "taxon_id": "9925",
        "group": "Mammal",
        "intro": (
            "Goats are an economically important ruminant host that is still comparatively "
            "under-sequenced in this database. Recorded isolates include zoonotic agents such as "
            "Brucella melitensis and Campylobacter spp."
        ),
    },
}

# 宿主页表格中最多展示的分组条数
TOP_GROUP_LIMIT = 25


def _stored_host_value(spec_name: str):
    """
    查库中 pathogen.host_common_name 实际存储的宿主取值（忽略大小写比较）。
    未找到返回 None，供调用方退回模糊匹配。
    """
    searcher = Searcher(engine, "pathogen")
    host_col = searcher._resolve_column("host_common_name")
    stmt = (
        sa_select(host_col)
        .select_from(searcher.main_table)
        .where(host_col.isnot(None))
        .where(host_col != "")
        .group_by(host_col)
    )
    with engine.connect() as conn:
        values = [str(row[0]).strip() for row in conn.execute(stmt)]

    for value in values:
        if value.lower() == spec_name.lower():
            return value
    return None


def _host_filter_condition(spec_name: str) -> dict:
    """宿主过滤条件；取值以库中实际写法为准，找不到时退回 LIKE 模糊匹配"""
    stored = _stored_host_value(spec_name)
    if stored:
        return {"field": "host_common_name", "op": "=", "value": stored}
    return {"field": "host_common_name", "op": "like", "value": spec_name}


def _host_strain_counts(zoonosis=None) -> dict:
    """
    按 host_common_name 分组统计菌株数。
    zoonosis=None 统计全部菌株，zoonosis=1 仅统计人畜共患菌株。
    返回 {宿主名小写: 菌株数}
    """
    searcher = Searcher(engine, "pathogen")
    host_col = searcher._resolve_column("host_common_name")
    count_expr = sa_func.count()

    stmt = (
        sa_select(host_col.label("name"), count_expr.label("value"))
        .select_from(searcher.main_table)
        .where(host_col.isnot(None))
        .where(host_col != "")
        .group_by(host_col)
    )
    if zoonosis is not None:
        where_clause = searcher._build_where_condition(
            [{"field": "zoonosis", "op": "=", "value": zoonosis}]
        )
        if where_clause is not None:
            stmt = stmt.where(where_clause)

    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(stmt).mappings()]

    return {str(row["name"]).strip().lower(): int(row["value"] or 0) for row in rows}


def _host_strain_total(host_condition: dict, zoonosis=None) -> int:
    """统计单个宿主的菌株总数"""
    searcher = Searcher(engine, "pathogen")

    conditions = [host_condition]
    if zoonosis is not None:
        conditions.append({"field": "zoonosis", "op": "=", "value": zoonosis})
    where_clause = searcher._build_where_condition(conditions)

    stmt = sa_select(sa_func.count()).select_from(searcher.main_table)
    if where_clause is not None:
        stmt = stmt.where(where_clause)

    with engine.connect() as conn:
        return int(conn.execute(stmt).scalar() or 0)


def _host_species_counts(host_condition: dict, zoonosis=None) -> list:
    """
    按 species 分组统计某宿主的菌株数（降序）。
    → [{"name": 物种, "value": 菌株数}]
    """
    searcher = Searcher(engine, "pathogen")
    species_col = searcher._resolve_column("species")
    count_expr = sa_func.count()

    conditions = [host_condition]
    if zoonosis is not None:
        conditions.append({"field": "zoonosis", "op": "=", "value": zoonosis})
    where_clause = searcher._build_where_condition(conditions)

    stmt = (
        sa_select(species_col.label("name"), count_expr.label("value"))
        .select_from(searcher.main_table)
        .where(species_col.isnot(None))
        .where(species_col != "")
        .group_by(species_col)
        .order_by(count_expr.desc())
    )
    if where_clause is not None:
        stmt = stmt.where(where_clause)

    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(stmt).mappings()]

    return [{"name": str(row["name"]), "value": int(row["value"] or 0)} for row in rows]


def _host_species_index() -> dict:
    """按 (宿主, 物种) 分组统计；→ {宿主名小写: [{"name": 物种, "value": 菌株数}]}"""
    searcher = Searcher(engine, "pathogen")
    host_col = searcher._resolve_column("host_common_name")
    species_col = searcher._resolve_column("species")
    count_expr = sa_func.count()

    stmt = (
        sa_select(
            host_col.label("host"),
            species_col.label("name"),
            count_expr.label("value"),
        )
        .select_from(searcher.main_table)
        .where(host_col.isnot(None))
        .where(host_col != "")
        .where(species_col.isnot(None))
        .where(species_col != "")
        .group_by(host_col, species_col)
        .order_by(count_expr.desc())
    )

    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(stmt).mappings()]

    index = {}
    for row in rows:
        index.setdefault(str(row["host"]).strip().lower(), []).append(
            {"name": str(row["name"]), "value": int(row["value"] or 0)}
        )
    return index


def _with_share(rows: list, total: int) -> list:
    """为分组统计结果附加占比（%）"""
    return [
        {**row, "share": (row["value"] / total * 100) if total else 0.0}
        for row in rows
    ]


@bp.route("/host")
@bp.route("/host/")
def host_index():
    """宿主总览页：5 种畜禽宿主及其菌株 / 物种 / 人畜共患统计"""
    total_counts = _host_strain_counts()
    zoonotic_counts = _host_strain_counts(zoonosis=1)
    species_index = _host_species_index()

    hosts = []
    for slug, info in HOSTS.items():
        key = info["name"].lower()
        hosts.append({
            **info,
            "slug": slug,
            "strains": total_counts.get(key, 0),
            "zoonoses": zoonotic_counts.get(key, 0),
            "species_count": len(species_index.get(key, [])),
        })

    return render_template(
        "host.html",
        hosts=hosts,
        total_strains=sum(host["strains"] for host in hosts),
    )


@bp.route("/host/<slug>")
def host_detail(slug: str):
    """单个宿主页：相关物种统计 + 人畜共患病原体统计"""
    info = HOSTS.get(slug)
    if info is None:
        abort(404)

    host_condition = _host_filter_condition(info["name"])
    species_all = _host_species_counts(host_condition)
    zoonoses_all = _host_species_counts(host_condition, zoonosis=1)
    strains = _host_strain_total(host_condition)
    zoonotic_strains = _host_strain_total(host_condition, zoonosis=1)

    return render_template(
        "host_detail.html",
        host={**info, "slug": slug},
        host_condition=host_condition,
        strains=strains,
        zoonotic_strains=zoonotic_strains,
        species_rows=_with_share(species_all[:TOP_GROUP_LIMIT], strains),
        species_total=len(species_all),
        zoonoses_rows=_with_share(zoonoses_all[:TOP_GROUP_LIMIT], zoonotic_strains),
        zoonoses_total=len(zoonoses_all),
        other_hosts=[
            {"slug": other_slug, "name": other_info["name"]}
            for other_slug, other_info in HOSTS.items()
            if other_slug != slug
        ],
    )


# ---------- 静态页 ----------
@bp.route('/tools')
def tools():
    return render_template('tools.html')


@bp.route('/tools/download')
def download():
    """数据下载页面"""
    return render_template('download.html')


@bp.route('/about')
def found_us():
    return render_template('about.html')


@bp.route('/tools/amp_models')
def amp_models():
    return render_template('amp_models.html')