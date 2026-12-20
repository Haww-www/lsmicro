/**
 * Figures for the DTI detail page.
 *
 * Three client-side blocks sit under the server-rendered interaction table:
 *
 *   § 02 Score context       – global score distribution + this hit's position
 *   § 03 Predicted drugs     – the target's full drug panel (up to 20 rows)
 *   § 04 Molecule            – PubChem structure and descriptors (live)
 *
 * Data comes from `/dti/<id>/context`; the PubChem call is the only external
 * request and degrades to links when the compound name cannot be resolved.
 */

const INK2 = "#4a5568";
const MUTED = "#718096";
const RULE = "#d9dee5";
const ACCENT = "#8b2e2e";

function $(id) {
    return document.getElementById(id);
}

function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
}

function fmt(value) {
    if (value == null || value === "") return "—";
    return Number(value).toLocaleString("en-US");
}

function shortName(text, limit) {
    const str = String(text == null ? "" : text);
    if (str.length <= limit) return str;
    let cut = str.slice(0, limit);
    const space = cut.lastIndexOf(" ");
    if (space > limit * 0.55) cut = cut.slice(0, space);
    return cut.replace(/[,;:\s]+$/, "") + "…";
}

async function loadJSON(url) {
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    let payload = null;
    try {
        payload = await response.json();
    } catch (err) {
        payload = null;
    }
    if (!response.ok) {
        throw new Error((payload && payload.error) || `HTTP ${response.status}`);
    }
    return payload;
}

function showError(element, message) {
    if (element) element.innerHTML = `<div class="viz-empty">${esc(message)}</div>`;
}

/* ------------------------------------------------------------------ § 02 */

function renderScore(payload) {
    const record = payload.record;
    const panel = payload.panel || [];
    const rank = panel.findIndex((row) => row.current) + 1;

    $("kpiScore").textContent = record.score.toFixed(2);
    $("kpiNorm").textContent = Math.round((record.score_norm || 0) * 100) + "%";
    $("kpiRank").innerHTML = rank + ' <small style="font:500 13px/1 var(--font-serif);color:var(--color-muted)">of ' +
        panel.length + "</small>";

    const stats = payload.global;
    if (!stats) {
        $("kpiPct").textContent = "…";
        $("histChart").innerHTML = '<div class="viz-loading">Computing the global score distribution…</div>';
        $("histFoot").textContent = "The distribution is scanned once per hour, so the first visit after a restart is slower.";
        return false;
    }

    $("kpiPct").textContent = stats.percentile <= 0.05 ? "lowest" : stats.percentile.toFixed(1) + "%";

    const edges = stats.edges;
    const counts = stats.counts;
    const W = 1000;
    const H = 250;
    const padL = 54;
    const padR = 16;
    const padT = 14;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const topN = Math.max.apply(null, counts) || 1;
    const yOf = (n) => padT + plotH - (n / topN) * plotH;
    const lo = Math.log10(edges[0]);
    const hi = Math.log10(edges[edges.length - 1]);
    const xOf = (v) => padL + (Math.log10(v) - lo) / (hi - lo) * plotW;

    const svg = [`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Global distribution of DTI scores">`];
    [0.33, 0.66, 1].forEach((fraction) => {
        const value = Math.round(topN * fraction);
        const y = yOf(value);
        svg.push(`<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="${RULE}" stroke-dasharray="2 3"/>`);
        svg.push(`<text class="tick-label" x="${padL - 8}" y="${y + 3.5}" text-anchor="end">${fmt(value)}</text>`);
    });

    const colW = plotW / counts.length;
    counts.forEach((count, i) => {
        if (!count) return;
        const x = padL + i * colW;
        const y = yOf(count);
        svg.push(`<rect x="${(x + 0.8).toFixed(2)}" y="${y.toFixed(2)}" width="${Math.max(1, colW - 1.6).toFixed(2)}" ` +
            `height="${(padT + plotH - y).toFixed(2)}" fill="${INK2}" opacity=".82"/>`);
    });

    [edges[0], 1, 10, 100, 1000, edges[edges.length - 1]].forEach((value) => {
        if (value < edges[0] || value > edges[edges.length - 1]) return;
        const label = value >= 1 ? fmt(Math.round(value)) : value.toFixed(1);
        svg.push(`<text class="tick-label" x="${xOf(value).toFixed(1)}" y="${H - 12}" text-anchor="middle">${label}</text>`);
    });

    const markerX = xOf(record.score);
    svg.push(`<line x1="${markerX.toFixed(1)}" y1="${padT - 4}" x2="${markerX.toFixed(1)}" y2="${padT + plotH}" ` +
        `stroke="${ACCENT}" stroke-width="1.6"/>`);
    const anchor = markerX > W - 190 ? "end" : "start";
    const labelX = markerX + (anchor === "end" ? -8 : 8);
    svg.push(`<text class="mark-label" x="${labelX.toFixed(1)}" y="${padT + 4}" text-anchor="${anchor}" ` +
        `style="font:500 10px var(--font-mono);fill:${ACCENT}">this score ${record.score.toFixed(2)}</text>`);
    svg.push("</svg>");
    $("histChart").innerHTML = svg.join("");

    const beat = stats.percentile <= 0.05
        ? "this is the lowest score in the database."
        : `this score beats ${stats.percentile.toFixed(1)}% of them.`;
    const drug = payload.drug;
    const scope = drug.n === drug.proteins
        ? `${fmt(drug.n)} protein records`
        : `${fmt(drug.n)} predictions across ${fmt(drug.proteins)} protein records`;
    $("histFoot").textContent =
        `Global distribution of ${fmt(stats.total)} interactions (log score axis; bar height = number of interactions) · ` +
        `${beat} Drug ${record.drug}: ${scope}, scores ${drug.mn.toFixed(1)}–${drug.mx.toFixed(1)} ` +
        `(mean ${drug.av.toFixed(1)}).`;
    return true;
}

/* ------------------------------------------------------------------ § 03 */

function renderPanel(payload) {
    const record = payload.record;
    const panel = payload.panel || [];
    if (!panel.length) {
        $("panelMeta").textContent = "§ 03 · no panel";
        showError($("panelBars"), "No predicted drugs for this target.");
        $("panelReadout").innerHTML = "";
        return;
    }

    const maxNorm = panel.reduce((acc, row) => Math.max(acc, row.norm), 0.0001);
    $("panelBars").innerHTML = panel.map((row) => {
        const width = Math.max(1.5, (row.norm / maxNorm) * 100);
        const cls = "viz-bar" + (row.current ? " current sel" : "");
        return `<div class="${cls}" title="${esc(row.drug)} · score ${row.score} · ${esc(row.action || "action type n/a")}">
            <span class="viz-name">${esc(shortName(row.drug, 30))}</span>
            <div class="viz-track-bar"><div class="viz-fill${row.current ? " acc" : ""}" style="width:${width.toFixed(1)}%"></div></div>
            <span class="viz-val">${row.score.toFixed(1)}</span>
        </div>`;
    }).join("");

    const rank = panel.findIndex((row) => row.current) + 1;
    $("panelMeta").textContent = `§ 03 · ${panel.length} drugs`;
    $("panelReadout").innerHTML =
        `<span class="kv">TARGET</span> <b>${esc(shortName(record.gene, 46))}</b>` +
        `<span class="kv">ARO</span> <b>${esc(record.aro)}</b>` +
        `<span class="kv">CLASS</span> <b>${esc(record.drug_class || "Unclassified")}</b>` +
        `<span class="kv">RANK</span> <b>${rank} / ${panel.length}</b>`;
}

/* ------------------------------------------------------------------ § 04 */

const SALT_SUFFIXES = [
    "TROMETHAMINE", "DISODIUM", "DIPOTASSIUM", "MONOSODIUM", "DISODIUM SALT",
    "SODIUM", "POTASSIUM", "CALCIUM", "MAGNESIUM", "ZINC",
    "HYDROCHLORIDE", "DIHYDROCHLORIDE", "MESYLATE", "BESYLATE", "TOSYLATE",
    "SULFATE", "BISULFATE", "NITRATE", "PHOSPHATE", "CITRATE", "TARTRATE",
    "MALEATE", "FUMARATE", "OXALATE", "ACETATE", "SUCCINATE", "LACTATE",
    "BROMIDE", "CHLORIDE", "IODIDE", "HYDRATE", "DIHYDRATE", "TRIHYDRATE",
    "MONOHYDRATE", "ANHYDROUS",
];

/** Drop trailing salt/hydrate words so "PEMETREXED TROMETHAMINE" resolves to the
 *  parent compound instead of whatever PubChem returns for the full string. */
function parentName(name) {
    let tokens = String(name || "").trim().split(/\s+/);
    let changed = true;
    while (changed && tokens.length > 1) {
        changed = false;
        const last = tokens[tokens.length - 1].toUpperCase();
        if (SALT_SUFFIXES.includes(last) && tokens.length > 1) {
            tokens = tokens.slice(0, -1);
            changed = true;
        }
    }
    return tokens.join(" ");
}

async function pubchemProperties(name) {
    // PubChem spells the acceptor count "HBondAcceptorCount".
    const url = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/" +
        encodeURIComponent(name) +
        "/property/MolecularFormula,MolecularWeight,XLogP,HBondDonorCount,HBondAcceptorCount,TPSA,ConnectivitySMILES/JSON";
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    const props = data && data.PropertyTable && data.PropertyTable.Properties && data.PropertyTable.Properties[0];
    if (!props) throw new Error("no compound");
    return props;
}

async function renderMolecule(payload) {
    const record = payload.record;

    $("chemblLink").href = "https://www.ebi.ac.uk/chembl/compound_report_card/" +
        encodeURIComponent(record.chembl) + "/";
    $("drugbankLink").href = "https://go.drugbank.com/unearth/q?searcher=drugs&query=" +
        encodeURIComponent(record.drug);

    const parent = parentName(record.drug);
    let props = null;
    let matchedName = record.drug;
    try {
        if (parent && parent.toUpperCase() !== String(record.drug).toUpperCase()) {
            props = await pubchemProperties(parent);
            matchedName = parent;
        } else {
            props = await pubchemProperties(record.drug);
        }
    } catch (parentError) {
        // Fall back to the name exactly as stored when the parent fails.
        if (matchedName !== record.drug) {
            try {
                props = await pubchemProperties(record.drug);
                matchedName = record.drug;
            } catch (err) {
                props = null;
            }
        }
    }

    if (!props) {
        $("molMeta").textContent = "§ 04 · no PubChem match";
        $("molCap").textContent = "no PubChem entry for this name";
        $("molImg").style.display = "none";
        $("molProps").innerHTML =
            `<div class="viz-prop" style="grid-column:1/-1"><div class="v viz-empty" style="padding:0">` +
            `PubChem has no compound for “${esc(record.drug)}”. The ChEMBL and DrugBank links still work.</div></div>`;
        $("molSmiles").textContent = "";
        return;
    }

    const cid = props.CID;
    const saltNote = matchedName !== record.drug ? ` · matched as ${esc(matchedName)}` : "";
    $("molMeta").textContent = `§ 04 · CID ${cid}`;
    $("molImg").style.display = "";
    $("molImg").src = `https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/${cid}/PNG?record_type=2d&image_size=320x320`;
    $("molImg").alt = `2D structure of ${matchedName}`;
    $("molCap").textContent = `PubChem CID ${cid} · 2D structure${saltNote}`;
    $("pubchemLink").href = `https://pubchem.ncbi.nlm.nih.gov/compound/${cid}`;

    $("molProps").innerHTML = [
        ["Molecular formula", props.MolecularFormula],
        ["Molecular weight", props.MolecularWeight],
        ["XLogP3", props.XLogP == null ? "—" : props.XLogP],
        ["H-bond donors", props.HBondDonorCount == null ? "—" : props.HBondDonorCount],
        ["H-bond acceptors", props.HBondAcceptorCount == null ? "—" : props.HBondAcceptorCount],
        ["TPSA (Å²)", props.TPSA == null ? "—" : props.TPSA],
    ].map(([label, value]) =>
        `<div class="viz-prop"><div class="l">${esc(label)}</div><div class="v">${esc(value)}</div></div>`
    ).join("");

    const smiles = props.ConnectivitySMILES || "";
    $("molSmiles").textContent = smiles ? "SMILES " + smiles : "";
    $("copySmiles").onclick = () => {
        if (!smiles) return;
        if (navigator.clipboard) navigator.clipboard.writeText(smiles);
        $("copySmiles").textContent = "Copied";
        setTimeout(() => { $("copySmiles").textContent = "Copy SMILES"; }, 1400);
    };
}

/* ------------------------------------------------------------------ boot */

function init() {
    const root = $("dtiViz");
    if (!root) return;
    const dtiId = root.dataset.dtiId;
    if (!dtiId) {
        showError($("histChart"), "No DTI id on this page.");
        return;
    }

    let retried = false;

    loadJSON(`/dti/${encodeURIComponent(dtiId)}/context`)
        .then((payload) => {
            const ready = renderScore(payload);
            renderPanel(payload);
            renderMolecule(payload);
            if (!ready && !retried) {
                // The histogram is built in a background thread; try once more.
                retried = true;
                setTimeout(() => {
                    loadJSON(`/dti/${encodeURIComponent(dtiId)}/context`)
                        .then((again) => {
                            const later = { ...again };
                            if (again.global) later.global = again.global;
                            renderScore(later);
                        })
                        .catch(() => {});
                }, 5000);
            }
        })
        .catch((err) => {
            showError($("histChart"), `Could not load the interaction context: ${err.message}`);
            showError($("panelBars"), `Could not load the predicted drug panel: ${err.message}`);
        });
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
