# ============================================================
# 通用工具函数：
#   1) URL 参数 → 搜索条件
#   2) 下载：SQL → CSV → ZIP / FASTA 目录打包
# ============================================================
import os
import csv
import zipfile
from io import StringIO, BytesIO

from sqlalchemy import bindparam, text
from flask import current_app, jsonify, Response

from db import engine
from config import PAGE_URL_MAP, MAX_DOWNLOAD_ROWS, FASTA_ROOT


# ============================================================
# URL 参数 → 搜索条件
# ============================================================
def _make_condition(rule: dict, raw):
    """把单个 URL 参数转成前端条件字典"""
    if raw in (None, ""):
        return None
    cast = rule.get("type")
    try:
        value = cast(raw) if cast else raw
    except (ValueError, TypeError):
        return None
    op = rule.get("op", "=")
    if op == "like":
        value = f"%{value}%"
    return {"field": rule["field"], "op": op, "value": value}


def build_url_conditions(page_key, path_params, query_args):
    """根据 PAGE_URL_MAP 把 URL 参数转成前端初始化条件"""
    if query_args.get("reset") == "1":
        return {
            "searchConditions": [],
            "filterConditions": [],
            "hasParams": False,
            "reset": True,
        }

    rules = PAGE_URL_MAP.get(page_key, {})
    search_conds = []

    for name, rule in rules.get("path", {}).items():
        cond = _make_condition(rule, (path_params or {}).get(name))
        if cond:
            search_conds.append(cond)

    for name, rule in rules.get("query", {}).items():
        cond = _make_condition(rule, query_args.get(name))
        if cond:
            search_conds.append(cond)

    return {
        "searchConditions": search_conds,
        "filterConditions": [],
        "hasParams": bool(search_conds),
        "reset": False,
    }


# ============================================================
# 下载工具函数
# ============================================================
def _sql_to_zip_response(sql_text: str, csv_name: str, zip_name: str,
                         max_rows: int = MAX_DOWNLOAD_ROWS, params: dict = None):
    """
    通用逻辑：执行 SQL → 生成 CSV → 打包成 ZIP → Response
    出错返回 (json, code)，成功返回 Response。

    params：可选的绑定参数；含 "ids" 时按 IN (...) 展开（列表页勾选下载用，
            不拼字符串，避免注入）。SQL 里的占位符写作 ":ids"。
    """
    # 追加 LIMIT 提前拦截超大数据集（多取 1 行用于判断是否超限）
    limited_sql = sql_text.strip().rstrip(';') + f" LIMIT {max_rows + 1}"
    try:
        with engine.connect() as conn:
            stmt = text(limited_sql)
            if params and "ids" in params:
                stmt = stmt.bindparams(bindparam("ids", expanding=True))
            result = conn.execute(stmt, params or {})
            rows = [dict(r) for r in result.mappings()]
    except Exception as e:
        current_app.logger.error(f"[download] {zip_name} SQL execution failed: {e}", exc_info=True)
        return jsonify({"error": "Internal server error, please try again later."}), 500

    if len(rows) > max_rows:
        return jsonify({"error": f"Data too large (over {max_rows} rows), please narrow your query."}), 413

    if not rows:
        return jsonify({"error": "No data available for download."}), 404

    # 1. 生成 CSV
    si = StringIO()
    writer = csv.DictWriter(si, fieldnames=list(rows[0].keys()), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)

    # 2. 打包 ZIP
    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(csv_name, si.getvalue())
    zip_buffer.seek(0)

    # 3. 返回
    return Response(
        zip_buffer.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


def _zip_fasta_dirs(subdirs, zip_name: str):
    """
    把多个 FASTA 目录下的 fasta 文件打进一个 ZIP，保留目录结构：
      fasta/<subdir>/xxx.fasta
    """
    zip_buffer = BytesIO()
    added = 0

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for sub in subdirs:
            d = os.path.join(FASTA_ROOT, sub)
            fasta_path = _find_fasta_file(d)
            if not fasta_path:
                current_app.logger.warning(f"[download] no fasta file found in directory: {d}")
                continue
            arcname = os.path.join("fasta", sub, os.path.basename(fasta_path))
            zf.write(fasta_path, arcname)
            added += 1

    if added == 0:
        return jsonify({
            "error": "No fasta file found, please check FASTA_ROOT and subdirectories."
        }), 404

    zip_buffer.seek(0)
    return Response(
        zip_buffer.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


def _find_fasta_file(dir_path: str):
    """在目录里找第一个 fasta 文件（.fasta / .fa / .fna），没有则返回 None"""
    if not os.path.isdir(dir_path):
        return None
    for name in sorted(os.listdir(dir_path)):
        if name.lower().endswith((".fasta", ".fa", ".fna")):
            return os.path.join(dir_path, name)
    return None