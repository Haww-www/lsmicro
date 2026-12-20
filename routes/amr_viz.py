# ============================================================
# AMR detail page — visualization endpoints (read-only)
#
# The four blocks on /amr/detail/<amr_id> (Genome context /
# Drug–target interactions / Prevalence / Strain resistome) are fed from here:
#
#   GET /amr/<int:amr_id>/viz          record + same-strain gene coordinates + resistome + DTI (~20 ms)
#   GET /amr/<int:amr_id>/prevalence   ARO-level prevalence + host breakdown (~1.5 s, cached per ARO)
#
# They are split because prevalence needs two count(distinct ...) scans over
# the 1.16M-row amr table; the other three blocks together take ~20 ms.
# The page renders the fast payload first and fills prevalence in afterwards.
# ============================================================
import threading
import time

from flask import Blueprint, jsonify

from sqlalchemy import text

from db import engine
from limiter import rate_limit

bp = Blueprint("amr_viz", __name__)

# Same-strain feature cap: the busiest strain has 453 predictions before dedup;
# 2000 is a safe upper bound for the strip. DTI cap matches the page (top 5 → 50 is plenty).
_MAX_FEATURES = 2000
_MAX_DTI = 50
_MAX_HOSTS = 6

# Prevalence cache: one ARO value is identical for every strain carrying it,
# so a 10-minute TTL removes almost all repeat cost. Single gunicorn worker
# (see web.py), so a plain dict behind a lock is enough.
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


def _load_record(amr_id):
    """Join amr + aro + pathogen into one record; None when the id does not exist."""
    return _fetch_one(
        """
        SELECT a.id            AS amr_id,
               a.aro           AS aro,
               ar.best_hit_aro AS gene,
               ar.amr_gene_family AS gene_family,
               ar.resistance_mechanism AS mechanism,
               ar.drug_class   AS drug_class,
               ar.antibiotic   AS antibiotic,
               a.start         AS start_pos,
               a.`end`         AS end_pos,
               a.strand        AS strand,
               a.dna_len       AS dna_len,
               a.protein_len   AS protein_len,
               a.strain_id     AS strain_id,
               a.source_strain AS source_strain,
               p.genus         AS genus,
               p.species       AS species,
               p.host_common_name AS host,
               p.assembly_accession AS accession
        FROM amr a
        JOIN aro ar ON ar.aro = a.aro
        LEFT JOIN pathogen p ON p.id = a.strain_id
        WHERE a.id = :amr_id
        LIMIT 1
        """,
        {"amr_id": amr_id},
    )


def _load_features(strain_id):
    """
    All predicted resistance genes of the strain, deduplicated by locus.

    One locus often carries several amr rows (different AROs hit the same ORF);
    drawing them on top of each other is meaningless, so group by
    (start, end, strand, gene, first drug class) and keep min(id) as the
    representative row — every gene on the strip then links to an openable page.
    """
    if not strain_id:
        return []
    rows = _fetch_all(
        """
        SELECT MIN(a.id) AS i,
               a.start   AS s,
               a.`end`   AS e,
               a.strand  AS st,
               ar.best_hit_aro AS g,
               SUBSTRING_INDEX(COALESCE(ar.drug_class, 'Unclassified'), ';', 1) AS c
        FROM amr a
        JOIN aro ar ON ar.aro = a.aro
        WHERE a.strain_id = :sid AND a.start IS NOT NULL AND a.`end` IS NOT NULL
        GROUP BY a.start, a.`end`, a.strand, ar.best_hit_aro, c
        ORDER BY a.start
        LIMIT :lim
        """,
        {"sid": strain_id, "lim": _MAX_FEATURES},
    )
    return [
        {
            "i": int(r["i"]),
            "s": int(r["s"]),
            "e": int(r["e"]),
            "st": (r["st"] or "").strip() or "+",
            "g": (r["g"] or "").strip() or "unknown",
            "c": (r["c"] or "Unclassified").strip(),
        }
        for r in rows
    ]


def _load_resistome(strain_id):
    """Resistance-gene composition of the strain by drug class (first value of the list)."""
    if not strain_id:
        return []
    rows = _fetch_all(
        """
        SELECT SUBSTRING_INDEX(COALESCE(ar.drug_class, 'Unclassified'), ';', 1) AS c,
               COUNT(*) AS n
        FROM amr a
        JOIN aro ar ON ar.aro = a.aro
        WHERE a.strain_id = :sid
        GROUP BY 1
        ORDER BY n DESC
        """,
        {"sid": strain_id},
    )
    return [{"c": (r["c"] or "Unclassified").strip(), "n": int(r["n"])} for r in rows]


def _load_dti(amr_id):
    rows = _fetch_all(
        """
        SELECT d.name AS drug, t.score AS score, d.action_type AS action
        FROM dti t
        JOIN drug d ON d.drug_id = t.drug_id
        WHERE t.amr_id = :amr_id
        ORDER BY t.score DESC
        LIMIT :lim
        """,
        {"amr_id": amr_id, "lim": _MAX_DTI},
    )
    return [
        {
            "drug": (r["drug"] or "").strip(),
            "score": round(float(r["score"]), 1) if r["score"] is not None else 0.0,
            "action": (r["action"] or "").strip(),
        }
        for r in rows
    ]


def _load_prevalence(aro):
    """ARO-level prevalence plus host breakdown (two scans, ~1.5 s in total)."""
    total = _fetch_one("SELECT COUNT(*) AS n FROM pathogen", {})
    stats = _fetch_one(
        """
        SELECT COUNT(*) AS rows_,
               COUNT(DISTINCT a.strain_id) AS strains,
               COUNT(DISTINCT p.genus) AS genera
        FROM amr a
        LEFT JOIN pathogen p ON p.id = a.strain_id
        WHERE a.aro = :aro
        """,
        {"aro": aro},
    )
    hosts = _fetch_all(
        """
        SELECT COALESCE(p.host_common_name, 'Unknown') AS h,
               COUNT(*) AS n
        FROM amr a
        JOIN pathogen p ON p.id = a.strain_id
        WHERE a.aro = :aro
        GROUP BY 1
        ORDER BY n DESC
        LIMIT :lim
        """,
        {"aro": aro, "lim": _MAX_HOSTS},
    )
    return {
        "rows": int(stats["rows_"] or 0) if stats else 0,
        "strains": int(stats["strains"] or 0) if stats else 0,
        "genera": int(stats["genera"] or 0) if stats else 0,
        "hosts": [{"h": (r["h"] or "Unknown").strip(), "n": int(r["n"])} for r in hosts],
        "strainTotal": int(total["n"] or 0) if total else 0,
    }


def _prevalence_cached(aro):
    now = time.time()
    with _prev_lock:
        hit = _prev_cache.get(aro)
        if hit and now - hit[0] < _PREV_TTL:
            return hit[1]

    value = _load_prevalence(aro)

    with _prev_lock:
        if len(_prev_cache) >= _PREV_MAX_ENTRIES:
            # Approximate LRU: drop the older half instead of tracking access order.
            for key in sorted(_prev_cache, key=lambda k: _prev_cache[k][0])[: _PREV_MAX_ENTRIES // 2]:
                _prev_cache.pop(key, None)
        _prev_cache[aro] = (now, value)
    return value


@bp.route('/amr/<int:amr_id>/viz')
@rate_limit(60)
def amr_viz(amr_id):
    """
    Record + genome context + resistome + DTI.
    The response maps one-to-one onto the page blocks, so the client does no aggregation.
    """
    record = _load_record(amr_id)
    if not record:
        return jsonify({"error": f"AMR ID {amr_id} not found"}), 404

    features = _load_features(record["strain_id"])
    span = max([f["e"] for f in features], default=0)
    if not span:
        span = int(record["end_pos"] or record["start_pos"] or 0)

    return jsonify({
        "record": {
            "amr_id": int(record["amr_id"]),
            "aro": record["aro"],
            "gene": (record["gene"] or "").strip(),
            "gene_family": (record["gene_family"] or "").strip(),
            "mechanism": (record["mechanism"] or "").strip(),
            "drug_class": (record["drug_class"] or "").strip(),
            "antibiotic": (record["antibiotic"] or "").strip(),
            "start": record["start_pos"],
            "end": record["end_pos"],
            "strand": (record["strand"] or "").strip(),
            "dna_len": record["dna_len"],
            "protein_len": record["protein_len"],
            "strain": record["strain_id"],
            "source_strain": (record["source_strain"] or "").strip(),
            "genus": (record["genus"] or "").strip(),
            "species": (record["species"] or "").strip(),
            "host": (record["host"] or "").strip(),
            "accession": (record["accession"] or "").strip(),
        },
        "genome": {
            "strain": record["strain_id"],
            "span": span,
            "features": features,
            "featureNum": len(features),
        },
        "resistome": _load_resistome(record["strain_id"]),
        "dti": _load_dti(amr_id),
    })


@bp.route('/amr/<int:amr_id>/prevalence')
@rate_limit(60)
def amr_prevalence(amr_id):
    """ARO-level prevalence, cached for 10 minutes per ARO."""
    aro = _fetch_one("SELECT aro FROM amr WHERE id = :amr_id LIMIT 1", {"amr_id": amr_id})
    if not aro:
        return jsonify({"error": f"AMR ID {amr_id} not found"}), 404
    return jsonify(_prevalence_cached(aro["aro"]))
