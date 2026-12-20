# ============================================================
# 通用 API：搜索 / 统计 / BLAST
# ============================================================
from flask import Blueprint, render_template, request, jsonify, current_app

from sqlalchemy import select as sa_select, func as sa_func

from db import engine
from search import Searcher
from tools import blast_search
from config import ALLOWED_TABLES, MAX_JOINS, QUERY_MAX_EXECUTION_MS, _STATS_ALLOWED_GROUP_FIELDS
from limiter import rate_limit

bp = Blueprint("api", __name__)


@bp.route('/search', methods=['GET', 'POST'])
@rate_limit(60)
def search():
    """
    通用搜索 API：
      POST：application/json，完整功能
      GET ：?main_table=xxx&field=xxx&keyword=xxx，简化模糊匹配
    """
    # 1. 解析请求
    if request.method == 'POST':
        if not request.is_json:
            return jsonify({"error": "POST request Content-Type must be application/json"}), 400
        data = request.get_json()
        if not data:
            return jsonify({"error": "POST request body cannot be empty"}), 400
    elif request.method == 'GET':
        main_table = request.args.get('main_table')
        field = request.args.get('field')
        keyword = request.args.get('keyword')
        if not main_table or not field or keyword is None:
            return jsonify({"error": "GET request missing required parameters: main_table, field, keyword"}), 400
        data = {
            "main_table": main_table,
            "conditions": [{"field": field, "op": "like", "value": f"%{keyword}%"}],
            "page": 1,
            "per_page": 20,
        }
    else:
        return jsonify({"error": "Unsupported request method, use POST or GET."}), 405

    # 2. 提取参数
    main_table = data.get('main_table')
    if not main_table:
        return jsonify({"error": "Missing required parameter: main_table"}), 400
    if main_table not in ALLOWED_TABLES:
        return jsonify({"error": f"Illegal main_table: {main_table}"}), 400

    try:
        page = int(data.get('page', 1))
        per_page = min(max(int(data.get('per_page', 20)), 1), 100)
    except (TypeError, ValueError):
        return jsonify({"error": "page and per_page must be integers"}), 400

    # 联表数量与结构校验（表名是否在白名单由 Searcher 统一拦截）
    joins = data.get('joins')
    if joins is not None:
        if not isinstance(joins, list):
            return jsonify({"error": "joins must be a list"}), 400
        if len(joins) > MAX_JOINS:
            return jsonify({"error": f"Too many joins (at most {MAX_JOINS} allowed)"}), 400
        if not all(isinstance(item, dict) and isinstance(item.get("table"), str) for item in joins):
            return jsonify({"error": "Each join requires a table name"}), 400

    # 3. 执行
    try:
        searcher = Searcher(engine, main_table)
        result = searcher.search(
            select_fields=data.get('select_fields'),
            joins=joins,
            where=data.get('conditions'),
            group_by=data.get('group_by'),
            having=data.get('having'),
            order_by=data.get('order_by'),
            page=page,
            per_page=per_page,
        )
        return jsonify({
            "code": 200,
            "message": "success",
            "data": result.get("data", []),
            "total": result.get("total", 0),
            "page": result.get("page", page),
            "per_page": result.get("per_page", per_page),
            "total_pages": result.get("total_pages", 0),
        })
    except ValueError as e:
        return jsonify({"error": f"Invalid parameter: {str(e)}"}), 400
    except Exception as e:
        current_app.logger.error(f"Search failed: {str(e)}", exc_info=True)
        return jsonify({"error": "Internal server error, please try again later."}), 500


@bp.route('/tools/blast', methods=['GET', 'POST'])
@rate_limit(60)
def blast():
    if request.method == 'GET':
        return render_template('blast.html', result=None)

    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body cannot be empty."}), 400

    seq = data.get('sequence')
    program = data.get('program', 'blastp')
    if not seq:
        return jsonify({"error": "Missing sequence parameter."}), 400

    try:
        result = blast_search(seq, program)
        return jsonify({"code": 200, "message": "success", "data": result})
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except RuntimeError as e:
        current_app.logger.error(f"BLAST search failed: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 503
    except Exception as e:
        current_app.logger.error(f"BLAST search failed: {str(e)}", exc_info=True)
        return jsonify({"error": "Internal server error, please try again later."}), 500


@bp.route("/stats", methods=["POST"])
@rate_limit(60)
def api_stats():
    """
    灵活统计接口。

    请求体示例：
    {
      "main_table": "pathogen",              # 可选，默认 pathogen
      "group_field": "isolation_country",    # 分组维度，默认 isolation_country
      "conditions": [                         # 可选，条件和 /search 一致
        {"field": "strain_taxon_id", "op": "=", "value": 10000}
      ],
      "joins": [                              # 可选，需要联表时用
        {"table": "taxon_rank", "type": "LEFT",
         "on": "taxon_rank.ncbi_taxon_id = pathogen.strain_taxon_id"}
      ],
      "value_field": null                     # 可选，默认 COUNT(*)
    }

    返回：
    {"code": 200, "message": "success",
     "data": [{"name": "China", "value": 123}, ...]}
    """
    body = request.get_json(silent=True) or {}

    group_field = body.get("group_field", "isolation_country")
    if group_field not in _STATS_ALLOWED_GROUP_FIELDS:
        return jsonify({"error": f"Unsupported group_field: {group_field}"}), 400

    main_table = body.get("main_table", "pathogen")
    if main_table not in ALLOWED_TABLES:
        return jsonify({"error": f"Illegal main_table: {main_table}"}), 400

    conditions = body.get("conditions") or []
    joins = body.get("joins") or []

    # 联表数量与结构校验（表名是否在白名单由 Searcher 统一拦截）
    if not isinstance(joins, list):
        return jsonify({"error": "joins must be a list"}), 400
    if len(joins) > MAX_JOINS:
        return jsonify({"error": f"Too many joins (at most {MAX_JOINS} allowed)"}), 400
    if not all(isinstance(item, dict) and isinstance(item.get("table"), str) for item in joins):
        return jsonify({"error": "Each join requires a table name"}), 400

    try:
        searcher = Searcher(engine, main_table)

        # 预加载 JOIN 涉及的表，让 _resolve_column 能找到列
        for j in joins:
            searcher._get_table(j["table"])

        # 复用 Searcher 的条件构建，得到 WHERE 表达式
        where_clause = searcher._build_where_condition(conditions) if conditions else None

        # 分组列
        group_col = searcher._resolve_column(group_field)

        # 聚合表达式：默认 COUNT(*)，或对某个字段求和
        value_field = body.get("value_field")
        value_expr = (
            sa_func.count()
            if not value_field
            else sa_func.sum(searcher._resolve_column(value_field))
        )

        # 组装语句
        stmt = (
            sa_select(group_col.label("name"), value_expr.label("value"))
            .select_from(searcher.main_table)
            .where(group_col.isnot(None))
            .where(group_col != "")
            .group_by(group_col)
            .order_by(value_expr.desc())
        )

        # JOIN
        for j in joins:
            jt = searcher._get_table(j["table"])
            on_cond = searcher._parse_join_on(j["on"])
            if j.get("type", "INNER").upper() == "LEFT":
                stmt = stmt.outerjoin(jt, on_cond)
            else:
                stmt = stmt.join(jt, on_cond)

        if where_clause is not None:
            stmt = stmt.where(where_clause)

        # 统计查询同样加执行时间上限，避免分组 / 联表扫描拖垮数据库
        if QUERY_MAX_EXECUTION_MS and QUERY_MAX_EXECUTION_MS > 0:
            stmt = stmt.prefix_with(
                f"/*+ MAX_EXECUTION_TIME({int(QUERY_MAX_EXECUTION_MS)}) */"
            )

        with engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(stmt).mappings()]

    except ValueError as e:
        return jsonify({"error": f"Invalid parameter: {str(e)}"}), 400
    except Exception as e:
        current_app.logger.error(f"[stats] execution failed: {e}", exc_info=True)
        return jsonify({"error": "Internal server error, please try again later."}), 500

    data = [
        {"name": r["name"], "value": int(r["value"] or 0)}
        for r in rows
    ]
    return jsonify({"code": 200, "message": "success", "data": data})