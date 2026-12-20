/* ============================================================
 * VF detail page — the two figures (Prevalence by host /
 * Strain virulence profile)
 *
 * Rendered client-side from two read-only endpoints:
 *   /vf/<id>/profile      strain composition by VFDB category  (~50 ms)
 *   /vf/<id>/prevalence   VFG-level counts + host breakdown    (~0.9 s, cached)
 *
 * No alignment or genome track here on purpose: vf.start / vf.end are
 * qstart / qend, i.e. coordinates on the query sequence, not on the genome.
 * ============================================================ */
"use strict";

const INK = "#1a2332";
const MUTED = "#718096";
const ACCENT = "#8b2e2e";

/* Category colours: stable per name so the donut and the table always agree */
const PALETTE = [ACCENT, INK, "#4a5568", MUTED, "#9a6b3f", "#4d6f86", "#6f5f92", "#7c8a52", "#a14f6f", "#3f7d6f"];

const TOP_HOSTS = 5;
const TOP_CLASSES = 6;

const $ = (id) => document.getElementById(id);
const fmt = (n) => (n == null || Number.isNaN(Number(n)) ? "—" : Number(n).toLocaleString("en-US"));
const esc = (s) =>
    String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const state = { prevScale: "log" };

let tipEl = null;

function showTip(html, ev) {
    if (!tipEl) {
        tipEl = document.createElement("div");
        tipEl.id = "vizTip";
        document.body.appendChild(tipEl);
    }
    tipEl.innerHTML = html;
    tipEl.style.opacity = "1";
    const pad = 14;
    const w = tipEl.offsetWidth;
    const h = tipEl.offsetHeight;
    let x = ev.clientX + pad;
    let y = ev.clientY + pad;
    if (x + w > window.innerWidth - 10) x = ev.clientX - w - pad;
    if (y + h > window.innerHeight - 10) y = ev.clientY - h - pad;
    tipEl.style.left = `${x}px`;
    tipEl.style.top = `${y}px`;
}

function hideTip() {
    if (tipEl) tipEl.style.opacity = "0";
}

function classColor(name) {
    let h = 0;
    const s = String(name || "");
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 100000;
    return PALETTE[h % PALETTE.length];
}

async function loadJSON(url) {
    const resp = await fetch(url, { headers: { Accept: "application/json" } });
    let payload = null;
    try {
        payload = await resp.json();
    } catch (err) {
        /* non-JSON body (HTML error page) falls through to the status check */
    }
    if (!resp.ok) throw new Error((payload && payload.error) || `HTTP ${resp.status}`);
    return payload;
}

function showError(target, message) {
    if (!target) return;
    target.innerHTML = `<div class="viz-empty">${esc(message)}</div>`;
}

function polar(cx, cy, r, deg) {
    const a = ((deg - 90) * Math.PI) / 180;
    return [cx + r * Math.cos(a), cy + r * Math.sin(a)];
}

function arcPath(cx, cy, rOut, rIn, a0, a1) {
    const p0 = polar(cx, cy, rOut, a1);
    const p1 = polar(cx, cy, rOut, a0);
    const q0 = polar(cx, cy, rIn, a0);
    const q1 = polar(cx, cy, rIn, a1);
    const large = a1 - a0 > 180 ? 1 : 0;
    return (
        `M${p0[0].toFixed(2)},${p0[1].toFixed(2)}` +
        ` A${rOut},${rOut} 0 ${large} 0 ${p1[0].toFixed(2)},${p1[1].toFixed(2)}` +
        ` L${q0[0].toFixed(2)},${q0[1].toFixed(2)}` +
        ` A${rIn},${rIn} 0 ${large} 1 ${q1[0].toFixed(2)},${q1[1].toFixed(2)} Z`
    );
}

/* ---------- § 03 prevalence by host ---------- */
function renderPrevalence(p) {
    const kpisEl = $("prevKpis");
    const barsEl = $("hostBars");
    const footEl = $("prevFoot");
    if (!barsEl) return;

    if (!p || !p.rows) {
        if (kpisEl) kpisEl.innerHTML = "";
        barsEl.innerHTML = '<div class="viz-empty">No other records for this VFG in the database.</div>';
        if (footEl) footEl.textContent = "";
        return;
    }

    if (kpisEl) {
        kpisEl.innerHTML = [
            ["Predictions", p.rows],
            ["Strains", p.strains],
            ["Hosts", (p.hosts || []).length],
        ]
            .map(
                ([label, value]) =>
                    `<div class="metric"><div class="metric-value">${fmt(value)}</div><div class="metric-label">${label}</div></div>`
            )
            .join("");
    }

    const hosts = (p.hosts || []).slice(0, TOP_HOSTS);
    const max = Math.max(...hosts.map((h) => h.n), 1);
    const lmax = Math.log10(Math.max(max, 10));
    const useLog = state.prevScale !== "lin";

    barsEl.innerHTML = hosts
        .map((h) => {
            /* Log scale keeps the top host from pinning every other bar to ~0 */
            const pct = useLog
                ? Math.max(3, (Math.log10(Math.max(h.n, 1)) / lmax) * 100)
                : Math.max(1.5, (h.n / max) * 100);
            const isCur = h.h === p.host;
            return (
                `<div class="viz-bar hosts${isCur ? " current" : ""}" title="${esc(h.h)} · ${fmt(h.n)} records (${
                    useLog ? "log" : "linear"
                } scale)">` +
                `<span class="viz-name">${esc(h.h)}</span>` +
                `<div class="viz-track-bar"><div class="viz-fill${isCur ? " acc" : ""}" style="width:${pct.toFixed(
                    1
                )}%"></div></div>` +
                `<span class="viz-val">${fmt(h.n)}</span></div>`
            );
        })
        .join("");

    if (footEl) {
        const share = (p.strains / (p.strainTotal || p.strains || 1)) * 100;
        footEl.textContent =
            `This VFG is carried by ${share.toFixed(2)}% of all strains (${fmt(p.strainTotal)}) · ` +
            `host of this strain (${p.host || "—"}) highlighted in red`;
    }
}

/* ---------- § 04 strain virulence profile ---------- */
function renderProfile(p) {
    const donutEl = $("profDonut");
    const legendEl = $("profLegend");
    const footEl = $("profFoot");
    if (!donutEl) return;

    const items = (p && p.items ? p.items : []).slice();
    if (!items.length) {
        donutEl.innerHTML = "";
        if (legendEl) legendEl.innerHTML = '<div class="viz-empty">No other predicted virulence genes in this strain.</div>';
        if (footEl) footEl.textContent = "";
        return;
    }

    const total = items.reduce((a, b) => a + b.n, 0) || 1;
    const curClass = (p.vfc || "").trim();

    /* Small strains (<= 8 categories) are shown in full; large ones keep the top 6 plus a remainder */
    const showAll = items.length <= 8;
    const top = showAll ? items.slice() : items.slice(0, TOP_CLASSES);
    if (!showAll) {
        const rest = items.slice(TOP_CLASSES).reduce((a, b) => a + b.n, 0);
        if (rest > 0) top.push({ c: "Other categories", n: rest });
    }

    const cx = 66;
    const cy = 66;
    const rOut = 62;
    const rIn = 40;
    const parts = [];

    if (top.length === 1) {
        /* A single category would otherwise be a ring with a highlight stroke all the way round */
        parts.push(
            `<circle cx="${cx}" cy="${cy}" r="${(rOut + rIn) / 2}" fill="none" stroke="${classColor(top[0].c)}" stroke-width="${
                rOut - rIn
            }"/>`
        );
    } else {
        let a = 0;
        top.forEach((it) => {
            const ang = (it.n / total) * 360;
            const isCur = it.c === curClass;
            parts.push(
                `<path d="${arcPath(cx, cy, isCur ? rOut : rOut - 2, rIn, a, a + ang - 0.6)}" fill="${classColor(
                    it.c
                )}" opacity="${isCur ? 1 : 0.78}" stroke="${isCur ? ACCENT : "none"}" stroke-width="${isCur ? 2 : 0}"/>`
            );
            a += ang;
        });
    }

    parts.push(
        `<text x="${cx}" y="${cy - 1}" text-anchor="middle" style="font:700 20px 'Source Serif 4', Georgia, serif;fill:${INK}">${total}</text>`
    );
    parts.push(
        `<text x="${cx}" y="${cy + 14}" text-anchor="middle" style="font:8.5px 'JetBrains Mono', monospace;fill:${MUTED};letter-spacing:.1em">HITS</text>`
    );
    donutEl.innerHTML = parts.join("");

    if (legendEl) {
        legendEl.classList.toggle("compact", top.length <= 3);
        legendEl.innerHTML = top
            .map((it) => {
                const isCur = it.c === curClass;
                return `<div class="viz-res-row${isCur ? " current" : ""}"><i style="background:${classColor(it.c)}"></i><span>${esc(
                    it.c
                )}</span><b>${it.n}</b></div>`;
            })
            .join("");
    }

    if (footEl) {
        const inTop = top.some((it) => it.c === curClass);
        footEl.textContent =
            `${fmt(p.total)} predicted virulence hits in this strain · ${fmt(p.distinctVfg)} distinct VFG · ` +
            `current gene belongs to ${curClass || "—"}` +
            (inTop ? "" : " (not in the top categories)");
    }
}

/* ---------- log / linear segment control (bound once) ---------- */
function bindScale() {
    const seg = $("prevScale");
    if (!seg || seg.dataset.bound) return;
    seg.dataset.bound = "1";
    seg.addEventListener("click", (ev) => {
        const btn = ev.target.closest("button[data-s]");
        if (!btn || btn.classList.contains("on")) return;
        state.prevScale = btn.dataset.s;
        seg.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === btn));
        const barsEl = $("hostBars");
        if (barsEl && barsEl.dataset.payload) renderPrevalence(JSON.parse(barsEl.dataset.payload));
    });
}

/* ---------- bootstrap ---------- */
async function init() {
    const root = $("vfViz");
    if (!root) return;
    const vfId = root.dataset.vfId;
    if (!vfId) return;

    bindScale();

    try {
        const profile = await loadJSON(`/vf/${encodeURIComponent(vfId)}/profile`);
        renderProfile(profile);
    } catch (err) {
        showError($("profLegend"), `Failed to load strain profile: ${err.message}`);
    }

    try {
        const prevalence = await loadJSON(`/vf/${encodeURIComponent(vfId)}/prevalence`);
        const barsEl = $("hostBars");
        if (barsEl) barsEl.dataset.payload = JSON.stringify(prevalence);
        renderPrevalence(prevalence);
    } catch (err) {
        showError($("hostBars"), `Failed to load prevalence: ${err.message}`);
    }
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
