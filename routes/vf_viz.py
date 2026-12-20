# ============================================================
# VF detail page — visualization endpoints (read-only)
#
# The two figures on /vf/detail/<vf_id> are fed from here:
#
#   GET /vf/<int:vf_id>/profile      strain's VF composition by category + VFG count (~50 ms)
#   GET /vf/<int:vf_id>/prevalence   VFG-level prevalence + host breakdown (~0.9 s, cached per VFG)
#
# Only two blocks are needed because the VF record has no genomic coordinate:
# vf.start / vf.end are qstart / qend, i.e. positions on the QUERY sequence
# (a protein for blastp, a contig for blastn), so neither a genome track nor an
# alignment quality figure can be drawn from this table.
#
# Prevalence does count(distinct strain_id) over the 1.79M-row vf table, so it
# is split out and cached per VFG; the strain profile is a single grouped scan.
# ============================================================
import threading
import time

from flask import Blueprint, jsonify

from sqlalchemy import text

from db import engine
from limiter import rate_limit

bp = Blueprint("vf_viz", __name__)

_MAX_HOSTS = 6

# Prevalence cache: every hit of one VFG shares the same counts, so a 10-minute
# TTL removes almost all repeat cost. Single gunicorn worker (see web.py), so a
# plain dict behind a lock is enough.
_PREV_TTL = 600
_PREV_MAX_ENTRIES = 512
_prev_cache = {}
_prev_lock = threading.Lock()


def _fetch_one(sql, params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).mappings().first()


def _fetch_all(sql, params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).mappings().all()


def _load_context(vf_id):
    """VFG id, strain and category of one VF record; None when the id does not exist."""
    return _fetch_one(
        """
        SELECT v.id            AS vf_id,
               v.vfg_id        AS vfg_id,
               v.strain_id     AS strain_id,
               v.vfc_name      AS vfc_name,
               p.host_common_name AS host
        FROM vf_detail v
        LEFT JOIN pathogen p ON p.id = v.strain_id
        WHERE v.id = :vf_id
        LIMIT 1
        """,
        {"vf_id": vf_id},
    )


def _load_profile(strain_id):
    """VF composition of the strain by VFDB category, plus how many distinct VFGs it carries."""
    if not strain_id:
        return {"items": [], "total": 0, "distinctVfg": 0}

    rows = _fetch_all(
        """
        SELECT COALESCE(vfc_name, 'Unclassified') AS c, COUNT(*) AS n
        FROM vf_detail
        WHERE strain_id = :sid
        GROUP BY 1
        ORDER BY n DESC
        """,
        {"sid": strain_id},
    )
    distinct = _fetch_one(
        "SELECT COUNT(DISTINCT vfg_id) AS n FROM vf_detail WHERE strain_id = :sid",
        {"sid": strain_id},
    )

    items = [{"c": (r["c"] or "Unclassified").strip(), "n": int(r["n"])} for r in rows]
    return {
        "items": items,
        "total": sum(it["n"] for it in items),
        "distinctVfg": int(distinct["n"] or 0) if distinct else 0,
    }


def _load_prevalence(vfg_id):
    """VFG-level counts plus host breakdown (~0.9 s: one grouped scan, one distinct count)."""
    stats = _fetch_one(
        """
        SELECT COUNT(*) AS rows_, COUNT(DISTINCT strain_id) AS strains
        FROM vf
        WHERE vfg_id = :vfg_id
        """,
        {"vfg_id": vfg_id},
    )
    hosts = _fetch_all(
        """
        SELECT COALESCE(p.host_common_name, 'Unknown') AS h, COUNT(*) AS n
        FROM vf v
        JOIN pathogen p ON p.id = v.strain_id
        WHERE v.vfg_id = :vfg_id
        GROUP BY 1
        ORDER BY n DESC
        LIMIT :lim
        """,
        {"vfg_id": vfg_id, "lim": _MAX_HOSTS},
    )
    total = _fetch_one("SELECT COUNT(DISTINCT strain_id) AS n FROM vf", {})

    return {
        "rows": int(stats["rows_"] or 0) if stats else 0,
        "strains": int(stats["strains"] or 0) if stats else 0,
        "hosts": [{"h": (r["h"] or "Unknown").strip(), "n": int(r["n"])} for r in hosts],
        "strainTotal": int(total["n"] or 0) if total else 0,
    }


def _prevalence_cached(vfg_id):
    now = time.time()
    with _prev_lock:
        hit = _prev_cache.get(vfg_id)
        if hit and now - hit[0] < _PREV_TTL:
            return hit[1]

    value = _load_prevalence(vfg_id)

    with _prev_lock:
        if len(_prev_cache) >= _PREV_MAX_ENTRIES:
            # Approximate LRU: drop the older half instead of tracking access order.
            for key in sorted(_prev_cache, key=lambda k: _prev_cache[k][0])[: _PREV_MAX_ENTRIES // 2]:
                _prev_cache.pop(key, None)
        _prev_cache[vfg_id] = (now, value)
    return value


@bp.route('/vf/<int:vf_id>/profile')
@rate_limit(60)
def vf_profile(vf_id):
    """Strain-level VF composition for the 'Strain virulence profile' block."""
    ctx = _load_context(vf_id)
    if not ctx:
        return jsonify({"error": f"VF ID {vf_id} not found"}), 404

    profile = _load_profile(ctx["strain_id"])
    return jsonify({
        "strain": ctx["strain_id"],
        "host": (ctx["host"] or "").strip(),
        "vfc": (ctx["vfc_name"] or "").strip(),
        "vfg": (ctx["vfg_id"] or "").strip(),
        "items": profile["items"],
        "total": profile["total"],
        "distinctVfg": profile["distinctVfg"],
    })


@bp.route('/vf/<int:vf_id>/prevalence')
@rate_limit(60)
def vf_prevalence(vf_id):
    """VFG-level prevalence and host breakdown, cached for 10 minutes per VFG."""
    ctx = _load_context(vf_id)
    if not ctx:
        return jsonify({"error": f"VF ID {vf_id} not found"}), 404

    payload = dict(_prevalence_cached(ctx["vfg_id"]))
    payload["host"] = (ctx["host"] or "").strip()
    return jsonify(payload)
