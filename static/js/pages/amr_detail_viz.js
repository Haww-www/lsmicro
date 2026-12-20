/* ============================================================
 * AMR detail page visualizations (Genome context / DTI / Prevalence / Strain resistome)
 *
 * Data sources:
 *   GET /amr/<id>/viz          record + same-strain gene coordinates + resistome + DTI
 *   GET /amr/<id>/prevalence   ARO-level prevalence (slow, requested separately so the
 *                              three fast blocks paint first)
 *
 * Layout comes from detail.css, chart-only styles from amr_viz.css.
 * This module only draws what the endpoints return.
 * ============================================================ */

/* SVG cannot read CSS variables, so these mirror tokens.css */
const INK = "#1a2332";
const INK2 = "#4a5568";
const MUTED = "#718096";
const RULE = "#d9dee5";
const ACCENT = "#8b2e2e";
const ACCENT_SOFT = "#f4e9e9";

/* Drug-class palette: stable hash so one class keeps its color in strip, donut and legend */
const PALETTE = [ACCENT, INK, INK2, MUTED, "#9a6b3f", "#4d6f86", "#6f5f92", "#7c8a52", "#a14f6f", "#3f7d6f"];

const STRIP_W = 1000;
const ZOOM_W = 1000;
const ZOOM_H = 168;
const TOP_DRUGS = 5;
const TOP_CLASSES = 6;
const TOP_HOSTS = 5;

const $ = (id) => document.getElementById(id);
const fmt = (n) => (n == null || Number.isNaN(Number(n)) ? "—" : Number(n).toLocaleString("en-US"));
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* drug_class is multi-valued in aro (semicolon separated); charts use the first value */
const firstClass = (s) => (s || "Unclassified").split(";")[0].trim();

const shortName = (t, n = 46) => {
    const str = String(t == null ? "" : t);
    if (str.length <= n) return str;
    const cut = str.slice(0, n);
    const sp = cut.lastIndexOf(" ");
    return (sp > n - 14 ? cut.slice(0, sp) : cut).replace(/[\s,;]+$/, "") + "…";
};

function classColor(name) {
    const s = String(name || "");
    let h = 0;
    for (let i = 0; i < s.length; i += 1) h = (h * 31 + s.charCodeAt(i)) % 100000;
    return PALETTE[h % PALETTE.length];
}

/* ---------- tooltip ---------- */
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

function niceStep(span, target) {
    const raw = span / target;
    const p = 10 ** Math.floor(Math.log10(raw));
    const m = raw / p;
    return (m >= 5 ? 5 : m >= 2 ? 2 : 1) * p;
}

const state = {
    focusIdx: -1,
    windowCenter: null,
    prevScale: "log",
};

let record = null;
let genome = null;
let resistome = [];
let dti = [];

async function loadJSON(url) {
    const resp = await fetch(url, { headers: { Accept: "application/json" } });
    if (!resp.ok) {
        const payload = await resp.json().catch(() => null);
        throw new Error((payload && payload.error) || `HTTP ${resp.status}`);
    }
    return resp.json();
}

function showError(target, message) {
    if (target) target.innerHTML = `<div class="viz-empty">${esc(message)}</div>`;
}

/* Renumber the "§ NN" labels so removing a block never leaves a gap */
function renumberSections() {
    const root = $("amrViz");
    if (!root) return;
    root.querySelectorAll(".block .section-header .count").forEach((el, i) => {
        el.textContent = el.textContent.replace(/^§\s*\d+/, `§ ${String(i + 1).padStart(2, "0")}`);
    });
}

/* ---------- § 01 genome context ---------- */
function renderGenome() {
    const stripEl = $("gcStrip");
    const zoomEl = $("gcZoom");
    if (!stripEl || !zoomEl) return;

    if (!record || !genome || !genome.span) {
        showError(stripEl, "No predicted coordinates for this record, so it cannot be placed on the genome.");
        zoomEl.innerHTML = "";
        return;
    }

    const feats = (genome.features || []).slice().sort((a, b) => a.s - b.s);
    const span = genome.span;

    /* Focus = gene closest to the record's own coordinates unless the user clicked one */
    let focus = feats[state.focusIdx];
    if (!focus) {
        let best = -1;
        let bestD = Infinity;
        feats.forEach((f, i) => {
            const d = Math.abs(f.s - record.start) + Math.abs(f.e - record.end);
            if (d < bestD) {
                bestD = d;
                best = i;
            }
        });
        state.focusIdx = best;
        focus = feats[best];
    }

    const metaEl = $("gcMeta");
    if (metaEl) metaEl.textContent = `§ 01 · ${fmt(span)} bp · ${fmt(genome.featureNum)} genes`;

    /* Legend: the six most frequent classes */
    const counts = {};
    feats.forEach((f) => {
        const c = firstClass(f.c);
        counts[c] = (counts[c] || 0) + 1;
    });
    const legend = Object.keys(counts)
        .sort((a, b) => counts[b] - counts[a])
        .slice(0, 6);
    const legendEl = $("gcLegend");
    if (legendEl) {
        legendEl.innerHTML = legend
            .map((c) => `<span><i style="background:${classColor(c)}"></i>${esc(c)} (${counts[c]})</span>`)
            .join("");
    }

    /* Zoom window: 80 kb by default, follows the focused gene */
    const win = Math.min(span, 80000);
    if (state.windowCenter == null) state.windowCenter = (focus.s + focus.e) / 2;
    let wStart = Math.max(0, state.windowCenter - win / 2);
    const wEnd = Math.min(span, wStart + win);
    if (wEnd - wStart < win) wStart = Math.max(0, wEnd - win);

    const xOf = (bp) => (bp / span) * STRIP_W;

    const parts = [];
    parts.push(
        `<rect x="${xOf(wStart).toFixed(1)}" y="6" width="${Math.max(2, xOf(wEnd) - xOf(wStart)).toFixed(1)}" height="40" fill="${ACCENT_SOFT}"/>`
    );
    parts.push(`<line x1="0" y1="52" x2="${STRIP_W}" y2="52" stroke="${RULE}" stroke-width="1"/>`);

    feats.forEach((f, i) => {
        const x = xOf(f.s);
        const w = Math.max(1.6, xOf(f.e) - xOf(f.s));
        const isFocus = i === state.focusIdx;
        parts.push(
            `<rect class="gene-rect" data-i="${i}" x="${x.toFixed(1)}" y="${isFocus ? 38 : 46}" width="${w.toFixed(1)}" height="${
                isFocus ? 22 : 12
            }" fill="${isFocus ? ACCENT : classColor(firstClass(f.c))}" opacity="${isFocus ? 1 : 0.72}" rx="0.5"/>`
        );
    });

    const step = niceStep(span, 8);
    const axisUnit = span >= 2e6 ? "Mb" : "kb";
    const axisDiv = axisUnit === "Mb" ? 1e6 : 1e3;
    const axisDec = axisUnit === "Mb" ? 1 : 0;
    for (let bp = 0; bp <= span; bp += step) {
        const x = xOf(bp);
        const anchor = bp === 0 ? "start" : x > STRIP_W - 40 ? "end" : "middle";
        parts.push(`<line x1="${x.toFixed(1)}" y1="60" x2="${x.toFixed(1)}" y2="66" stroke="${RULE}"/>`);
        parts.push(
            `<text class="tick-label" x="${x.toFixed(1)}" y="82" text-anchor="${anchor}">${(bp / axisDiv).toFixed(axisDec)} ${axisUnit}</text>`
        );
    }

    const fx = xOf((focus.s + focus.e) / 2);
    parts.push(`<line x1="${fx.toFixed(1)}" y1="16" x2="${fx.toFixed(1)}" y2="38" stroke="${ACCENT}" stroke-width="1"/>`);
    parts.push(`<circle cx="${fx.toFixed(1)}" cy="14" r="2.6" fill="${ACCENT}"/>`);

    stripEl.innerHTML = parts.join("");

    stripEl.querySelectorAll(".gene-rect").forEach((el) => {
        el.addEventListener("mousemove", (ev) => {
            const f = feats[Number(el.dataset.i)];
            showTip(
                `<b>${esc(f.g)}</b><br><span class="muted">${fmt(f.s)}–${fmt(f.e)} bp · ${esc(f.st)} strand</span><br>${esc(
                    firstClass(f.c)
                )}`,
                ev
            );
        });
        el.addEventListener("mouseleave", hideTip);
        el.addEventListener("click", (ev) => {
            ev.stopPropagation();
            state.focusIdx = Number(el.dataset.i);
            const f = feats[state.focusIdx];
            state.windowCenter = (f.s + f.e) / 2;
            renderGenome();
        });
    });

    /* Clicking anywhere on the strip recenters the zoom window */
    stripEl.onclick = (ev) => {
        const box = stripEl.getBoundingClientRect();
        const ratio = (ev.clientX - box.left) / Math.max(1, box.width);
        state.windowCenter = Math.max(0, Math.min(span, ratio * span));
        renderGenome();
    };

    /* ---------- zoom window ---------- */
    const z0 = wStart;
    const z1 = wEnd;
    const zSpan = Math.max(1, z1 - z0);
    const zx = (bp) => ((bp - z0) / zSpan) * ZOOM_W;

    const zoom = [];
    zoom.push(`<rect x="0" y="36" width="${ZOOM_W}" height="34" fill="#fbfbfa"/>`);
    zoom.push(`<line x1="0" y1="92" x2="${ZOOM_W}" y2="92" stroke="${INK}" stroke-width="1"/>`);

    const zstep = niceStep(zSpan, 6);
    const zstart = Math.floor(z0 / zstep) * zstep;
    for (let b = zstart; b <= z1; b += zstep) {
        if (b < z0) continue;
        const xz = zx(b);
        const anchor = xz < 26 ? "start" : xz > ZOOM_W - 26 ? "end" : "middle";
        zoom.push(`<line x1="${xz.toFixed(1)}" y1="92" x2="${xz.toFixed(1)}" y2="100" stroke="${RULE}"/>`);
        zoom.push(`<text class="tick-label" x="${xz.toFixed(1)}" y="115" text-anchor="${anchor}">${(b / 1000).toFixed(1)} kb</text>`);
    }

    feats.forEach((f, i) => {
        if (f.e < z0 || f.s > z1) return;
        const x1 = Math.max(-40, zx(f.s));
        const x2 = Math.min(ZOOM_W + 40, zx(f.e));
        const wpx = Math.max(3, x2 - x1);
        const isFocus = i === state.focusIdx;
        const y = isFocus ? 40 : 52;
        const h = isFocus ? 20 : 12;
        const col = isFocus ? ACCENT : classColor(firstClass(f.c));
        zoom.push(
            `<rect class="gene-rect" data-i="${i}" x="${x1.toFixed(1)}" y="${y}" width="${wpx.toFixed(1)}" height="${h}" fill="${col}" opacity="${
                isFocus ? 1 : 0.8
            }" rx="0.5"/>`
        );
        const ax = f.st === "-" ? x1 : x2;
        const dir = f.st === "-" ? -1 : 1;
        zoom.push(
            `<path d="M${ax.toFixed(1)},${y} l${dir * -6},0 l${dir * 6},${h / 2} l${dir * -6},${h / 2} z" fill="${col}"/>`
        );
        if (wpx > 46) {
            zoom.push(
                `<text class="gene-label" x="${(x1 + 4).toFixed(1)}" y="${y - 4}">${esc(
                    f.g.length > 24 ? `${f.g.slice(0, 23)}…` : f.g
                )}</text>`
            );
        }
    });

    zoom.push(
        `<text class="tick-label" x="0" y="150" text-anchor="start">window ${fmt(Math.round(z0))} – ${fmt(Math.round(z1))} bp</text>`
    );
    zoomEl.innerHTML = zoom.join("");

    zoomEl.querySelectorAll(".gene-rect").forEach((el) => {
        el.addEventListener("mousemove", (ev) => {
            const f = feats[Number(el.dataset.i)];
            showTip(
                `<b>${esc(f.g)}</b><br><span class="muted">${fmt(f.s)}–${fmt(f.e)} bp · ${esc(f.st)} strand</span><br>${esc(
                    firstClass(f.c)
                )}<br><span class="muted">AMR ID ${fmt(f.i)}</span>`,
                ev
            );
        });
        el.addEventListener("mouseleave", hideTip);
        el.addEventListener("click", () => {
            state.focusIdx = Number(el.dataset.i);
            const f = feats[state.focusIdx];
            state.windowCenter = (f.s + f.e) / 2;
            renderGenome();
        });
    });

    /* Readout: focused gene + its AMR ID as a link to that record's page */
    const readoutEl = $("gcReadout");
    if (!readoutEl) return;
    const focusId = focus.i == null ? "" : String(focus.i);
    readoutEl.innerHTML =
        `<span class="g" title="${esc(focus.g)}">${esc(shortName(focus.g, 56))}</span>` +
        (focusId
            ? `<span class="kv">AMR ID <a class="viz-id" href="/amr/detail/${encodeURIComponent(focusId)}" title="Open AMR record ${esc(
                  focusId
              )}">${esc(focusId)}</a></span>`
            : "") +
        `<span class="kv">POS <b>${fmt(focus.s)} – ${fmt(focus.e)}</b></span>` +
        `<span class="kv">STRAND <b>${esc(focus.st)}</b></span>` +
        `<span class="kv">CLASS <b>${esc(firstClass(focus.c))}</b></span>` +
        `<span class="kv">FEATURE <b>${state.focusIdx + 1} / ${feats.length}</b></span>`;
}

/* ---------- § 04 drug–target interactions ---------- */
function renderDti() {
    const block = $("dtiBlock");
    const bodyEl = $("dtiBars");

    /* No predictions: drop the whole section instead of leaving an empty shell */
    if (!dti || !dti.length) {
        if (block) {
            block.remove();
            renumberSections();
        }
        return;
    }
    if (!bodyEl) return;

    const all = dti;
    const list = all.slice(0, TOP_DRUGS);

    const metaEl = $("dtiMeta");
    if (metaEl) {
        metaEl.textContent = `§ 04 · ${
            all.length > list.length ? `top ${list.length} of ${all.length}` : `${all.length} drugs`
        }`;
    }

    const max = Math.max(...list.map((d) => d.score));

    let html =
        '<div class="viz-legend">' +
        `<span><i style="background:${ACCENT}"></i>INHIBITOR</span>` +
        `<span><i style="background:${INK2}"></i>Other action types (ANTAGONIST / AGONIST / …)</span></div>`;

    html += `<div class="viz-bars">${list
        .map((d, i) => {
            const pct = Math.max(2, (d.score / max) * 100);
            const isInh = (d.action || "").toUpperCase() === "INHIBITOR";
            return (
                `<div class="viz-bar" data-i="${i}">` +
                `<span class="viz-name" title="${esc(d.drug)}">${esc(d.drug)}</span>` +
                `<div class="viz-track-bar"><div class="viz-fill${isInh ? " acc" : ""}" style="width:${pct.toFixed(
                    1
                )}%"></div></div>` +
                `<span class="viz-val">${d.score.toFixed(1)}</span></div>`
            );
        })
        .join("")}</div>`;

    if (all.length > list.length) {
        html += `<div class="viz-foot">${all.length} predictions in total; showing the top ${list.length} by score.</div>`;
    }

    bodyEl.innerHTML = html;

    bodyEl.querySelectorAll(".viz-bar").forEach((row) => {
        const d = list[Number(row.dataset.i)];
        row.addEventListener("mousemove", (ev) => {
            showTip(
                `<b>${esc(d.drug)}</b><br><span class="muted">score</span> ${d.score}<br><span class="muted">action</span> ${esc(
                    d.action || "—"
                )}`,
                ev
            );
        });
        row.addEventListener("mouseleave", hideTip);
    });
}

/* ---------- § 05 prevalence ---------- */
function renderPrevalence(p) {
    const kpisEl = $("prevKpis");
    const barsEl = $("hostBars");
    const footEl = $("prevFoot");
    if (!barsEl) return;

    if (!p || !p.rows) {
        if (kpisEl) kpisEl.innerHTML = "";
        barsEl.innerHTML = '<div class="viz-empty">No other records for this ARO in the database.</div>';
        if (footEl) footEl.textContent = "";
        return;
    }

    const total = p.strains || 1;
    const share = (p.strains / (p.strainTotal || total)) * 100;

    if (kpisEl) {
        kpisEl.innerHTML = [
            ["Predictions", p.rows],
            ["Strains", p.strains],
            ["Genera", p.genera],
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
            /* Log scale keeps the top hosts from all hitting 100% when counts span orders of magnitude */
            const pct = useLog
                ? Math.max(3, (Math.log10(Math.max(h.n, 1)) / lmax) * 100)
                : Math.max(1.5, (h.n / max) * 100);
            const isCur = h.h === record.host;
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
        footEl.textContent = `This ARO covers ${share.toFixed(2)}% of all strains (${fmt(
            p.strainTotal
        )}) · host of this strain (${record.host || "—"}) highlighted in red`;
    }
}

/* ---------- § 06 strain resistome ---------- */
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

function renderResistome() {
    const donutEl = $("resDonut");
    const legendEl = $("resLegend");
    const footEl = $("resFoot");
    if (!donutEl || !record) return;

    const items = (resistome || []).slice();
    if (!items.length) {
        donutEl.innerHTML = "";
        if (legendEl) legendEl.innerHTML = '<div class="viz-empty">No other predicted resistance genes in this strain.</div>';
        if (footEl) footEl.textContent = "";
        return;
    }

    const total = items.reduce((a, b) => a + b.n, 0) || 1;
    const top = items.slice(0, TOP_CLASSES);
    const rest = items.slice(TOP_CLASSES).reduce((a, b) => a + b.n, 0);
    if (rest > 0) top.push({ c: "Other classes", n: rest });

    const curClass = firstClass(record.drug_class);
    const cx = 66;
    const cy = 66;
    const rOut = 62;
    const rIn = 40;
    let a = 0;
    const parts = [];

    top.forEach((it) => {
        const ang = (it.n / total) * 360;
        const isCur = it.c === curClass;
        parts.push(
            `<path d="${arcPath(cx, cy, isCur ? rOut : rOut - 2, rIn, a, a + ang - 0.6)}" fill="${classColor(it.c)}" opacity="${
                isCur ? 1 : 0.78
            }" stroke="${isCur ? ACCENT : "none"}" stroke-width="${isCur ? 2 : 0}"/>`
        );
        a += ang;
    });

    parts.push(
        `<text x="${cx}" y="${cy - 1}" text-anchor="middle" style="font:700 20px 'Source Serif 4', Georgia, serif;fill:${INK}">${total}</text>`
    );
    parts.push(
        `<text x="${cx}" y="${cy + 14}" text-anchor="middle" style="font:8.5px 'JetBrains Mono', monospace;fill:${MUTED};letter-spacing:.1em">GENES</text>`
    );
    donutEl.innerHTML = parts.join("");

    if (legendEl) {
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
            `${fmt(total)} predicted resistance genes in this strain · current gene belongs to ${curClass}` +
            (inTop ? "" : " (not in the top 6 classes; counted in Other classes)");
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
    const root = document.getElementById("amrViz");
    if (!root) return;
    const amrId = root.dataset.amrId;
    if (!amrId) return;

    bindScale();

    try {
        const payload = await loadJSON(`/amr/${encodeURIComponent(amrId)}/viz`);
        record = payload.record;
        genome = payload.genome;
        resistome = payload.resistome || [];
        dti = payload.dti || [];
        renderGenome();
        renderDti();
        renderResistome();
    } catch (err) {
        showError($("gcStrip"), `Failed to load genome context: ${err.message}`);
        showError($("dtiBars"), `Failed to load drug–target interactions: ${err.message}`);
        showError($("resDonut"), "");
        showError($("resLegend"), `Failed to load resistome: ${err.message}`);
        return;
    }

    try {
        const prevalence = await loadJSON(`/amr/${encodeURIComponent(amrId)}/prevalence`);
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
