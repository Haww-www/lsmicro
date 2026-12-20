"""Read-only JSON endpoint behind the DTI detail page figures.

The interaction page itself is rendered server-side; this module only supplies the
context the three client-side figures need:

* the interaction record (drug, target, score, host),
* the full predicted drug panel of the same target (up to 20 rows),
* aggregate statistics for the drug,
* the global score distribution, which needs a full scan of ``dti`` and is
  therefore built once in a background thread and cached in-process.

Everything here is read-only and bounded: no query touches more than one
``amr_id`` or one ``drug_id`` at a time, except the one-off histogram build.
"""

import logging
import math
import threading
import time

from flask import Blueprint, jsonify
from sqlalchemy import text

from db import engine
from limiter import rate_limit

bp = Blueprint("dti_viz", __name__)

log = logging.getLogger(__name__)

# Global score distribution: 24 log-spaced bins, rebuilt at most once per hour.
_HIST_BINS = 24
_HIST_TTL = 3600.0
# How long a request waits for a cold histogram before answering without it.
_HIST_WAIT = 2.0

# Per-drug aggregate: the count(distinct) scan is 0.1-0.8 s for large drugs, so
# it is cached rather than recomputed on every page view.
_DRUG_TTL = 600.0
_DRUG_MAX_ENTRIES = 512
_drug_cache = {}
_drug_lock = threading.Lock()

_hist_lock = threading.Lock()
_hist = {
    "ready": False,
    "started": False,
    "built_at": 0.0,
    "edges": [],
    "counts": [],
    "total": 0,
}


def _fetch_one(sql, params=None):
    with engine.connect() as conn:
        row = conn.execute(text(sql), params or {}).mappings().first()
    return dict(row) if row else None


def _fetch_all(sql, params=None):
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params or {}).mappings().all()]


def _load_record(dti_id):
    return _fetch_one(
        """
        select t.id as dti_id,
               t.amr_id,
               t.drug_id as chembl,
               t.score,
               t.score_norm,
               d.name as drug,
               d.action_type as action,
               d.mechanism,
               d.drug_type,
               a.best_hit_aro as gene,
               a.aro,
               a.strain_id,
               ar.drug_class,
               ar.resistance_mechanism,
               ar.amr_gene_family as family,
               p.host_common_name as host,
               p.species,
               p.genus
        from dti t
        join drug d on d.drug_id = t.drug_id
        join amr a on a.id = t.amr_id
        left join aro ar on ar.aro = a.aro
        left join pathogen p on p.id = a.strain_id
        where t.id = :dti_id
        """,
        {"dti_id": dti_id},
    )


def _load_panel(amr_id):
    rows = _fetch_all(
        """
        select t.id as dti_id,
               d.name as drug,
               d.drug_id as chembl,
               d.action_type as action,
               t.score,
               t.score_norm as norm
        from dti t
        join drug d on d.drug_id = t.drug_id
        where t.amr_id = :amr_id
        order by t.score desc
        """,
        {"amr_id": amr_id},
    )
    for row in rows:
        row["score"] = round(float(row["score"]), 2)
        row["norm"] = round(float(row["norm"]), 4)
    return rows


def _prune_drug_cache(now):
    stale = [k for k, v in _drug_cache.items() if now - v["at"] >= _DRUG_TTL]
    for key in stale:
        _drug_cache.pop(key, None)
    if len(_drug_cache) >= _DRUG_MAX_ENTRIES:
        for key, _ in sorted(_drug_cache.items(), key=lambda kv: kv[1]["at"])[: _DRUG_MAX_ENTRIES // 2]:
            _drug_cache.pop(key, None)


def _load_drug_stats(drug_id):
    now = time.time()
    with _drug_lock:
        hit = _drug_cache.get(drug_id)
        if hit and now - hit["at"] < _DRUG_TTL:
            return hit["data"]

    row = _fetch_one(
        """
        select count(*) as n,
               count(distinct amr_id) as proteins,
               min(score) as mn,
               max(score) as mx,
               avg(score) as av
        from dti
        where drug_id = :drug_id
        """,
        {"drug_id": drug_id},
    )
    data = {
        "n": int(row["n"]),
        "proteins": int(row["proteins"]),
        "mn": round(float(row["mn"]), 2),
        "mx": round(float(row["mx"]), 2),
        "av": round(float(row["av"]), 2),
    }
    with _drug_lock:
        _prune_drug_cache(now)
        _drug_cache[drug_id] = {"at": now, "data": data}
    return data


def _build_histogram():
    """Scan dti once, bucket scores logarithmically, then mark the cache ready."""
    started = time.time()
    stats = _fetch_one("select min(score) as mn, max(score) as mx, count(*) as n from dti")
    if not stats or not stats["n"]:
        raise RuntimeError("dti table is empty")

    lo = math.log10(float(stats["mn"]))
    hi = math.log10(float(stats["mx"]))
    span = hi - lo if hi > lo else 1.0

    rows = _fetch_all(
        """
        select least(:last_bin, floor((log10(score) - :lo) / :span * :bins)) as b,
               count(*) as n
        from dti
        group by b
        """,
        {"last_bin": _HIST_BINS - 1, "lo": lo, "span": span, "bins": _HIST_BINS},
    )
    counts = [0] * _HIST_BINS
    for row in rows:
        idx = int(row["b"])
        if 0 <= idx < _HIST_BINS:
            counts[idx] = int(row["n"])

    edges = [round(10 ** (lo + span * i / _HIST_BINS), 3) for i in range(_HIST_BINS + 1)]
    with _hist_lock:
        _hist.update(
            ready=True,
            built_at=time.time(),
            edges=edges,
            counts=counts,
            total=int(stats["n"]),
        )
    log.info("dti score histogram ready in %.2fs (%s rows)", time.time() - started, stats["n"])


def _histogram_worker():
    try:
        _build_histogram()
    except Exception:
        log.exception("failed to build the dti score histogram")
        with _hist_lock:
            _hist["started"] = False


def _ensure_histogram():
    with _hist_lock:
        if _hist["ready"]:
            if time.time() - _hist["built_at"] < _HIST_TTL:
                return
            _hist["ready"] = False
        if _hist["started"]:
            return
        _hist["started"] = True
    threading.Thread(target=_histogram_worker, name="dti-histogram", daemon=True).start()


def _percentile(score, edges, counts, total):
    """Percent of interactions below ``score``; half a bin of credit at the edge."""
    if not total or not counts:
        return None
    below = 0.0
    for i, count in enumerate(counts):
        if score >= edges[i + 1]:
            below += count
        elif score >= edges[i]:
            below += count * 0.5
            break
        else:
            break
    return round(below / total * 100, 2)


@bp.route("/dti/<int:dti_id>/context")
@rate_limit(60)
def dti_context(dti_id):
    record = _load_record(dti_id)
    if not record:
        return jsonify({"error": f"DTI ID {dti_id} not found"}), 404

    record["score"] = round(float(record["score"]), 2)
    record["score_norm"] = round(float(record["score_norm"]), 4)

    panel = _load_panel(record["amr_id"])
    for row in panel:
        row["current"] = row["dti_id"] == dti_id

    _ensure_histogram()
    # The scan takes well under a second in practice, so wait briefly for it
    # instead of making the visitor's first paint show a "computing" placeholder.
    deadline = time.time() + _HIST_WAIT
    while not _hist["ready"] and time.time() < deadline:
        time.sleep(0.05)

    payload = {
        "record": record,
        "panel": panel,
        "drug": _load_drug_stats(record["chembl"]),
        "global": None,
    }

    with _hist_lock:
        if _hist["ready"]:
            payload["global"] = {
                "edges": _hist["edges"],
                "counts": _hist["counts"],
                "total": _hist["total"],
                "percentile": _percentile(record["score"], _hist["edges"], _hist["counts"], _hist["total"]),
            }
    return jsonify(payload)
