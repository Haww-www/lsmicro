/**
 * search.js —— 全站模糊搜索结果页
 *
 * 每次只检索下拉选中的那一个类别（categories），每个类别由一个或多个
 * 「来源」(source) 组成，例如 Gene 类别同时检索 amr.best_hit_aro 与
 * vf_view.gene 两张表。每个来源并行调用现有 POST /search，各取前 5 条预览；
 * "View all N →" 与预览行的箭头会把同一组条件写入该来源对应模块的缓存
 * （sessionStorage），再跳到对应列表页，复用各页既有的条件恢复逻辑。
 *
 * 不新增/不修改任何后端接口，全部条件使用 /search 已支持的 OR group。
 */

const SEARCH_ENDPOINT = "/search";

// 关键词最短长度（LIKE '%kw%' 无法走索引，单字符查询会拖慢大表）
const MIN_KEYWORD_LENGTH = 2;

// 每个来源的预览行数
const PREVIEW_ROWS = 5;

// 单次请求超时（毫秒），超时只影响该来源，不影响其它来源
const REQUEST_TIMEOUT_MS = 8000;

// ========================= 工具函数 =========================

/**
 * HTML 转义
 * @param {*} str
 * @returns {string}
 */
function escapeHtml(str) {
    return String(str ?? "").replace(/[&<>"]/g, (m) => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;",
    }[m]));
}

/**
 * 转义 LIKE 通配符，避免用户输入的 % 或 _ 被当成通配符
 * @param {string} str
 * @returns {string}
 */
function escapeLike(str) {
    return String(str ?? "").replace(/[\\%_]/g, "\\$&");
}

/**
 * Category 徽章：与 /pathogens 列表页一致，取 id 形如 bacteria_xxx 的类群前缀
 * @param {*} value
 * @returns {string} 已转义的 HTML
 */
function categoryBadge(value) {
    const group = String(value ?? "").split("_")[0];
    return group ? `<span class="badge">${escapeHtml(group)}</span>` : "";
}

// ========================= 预览列 =========================
// render 返回**已转义**的 HTML 片段；italic 仅作用于纯文本列
// （首列会用 page.css 的 .org-name，本身即衬线斜体）

// 与 /pathogens 列表页保持一致的菌株行
const PATHOGEN_COLUMNS = [
    { key: "genome_name",      label: "Genome Name" },
    { key: "id",               label: "Category", render: categoryBadge },
    { key: "strain_taxon_id",  label: "Taxon ID" },
    { key: "host_common_name", label: "Host" },
    { key: "genus",            label: "Genus" },
    { key: "species",          label: "Species" },
];

const AMR_COLUMNS = [
    { key: "best_hit_aro",  label: "Best hit ARO" },
    { key: "aro",           label: "ARO" },
    { key: "source_strain", label: "Source" },
];

// 与 /vf 列表页的列顺序一致（gene / vf / vfc / source_strain）
const VF_COLUMNS = [
    { key: "gene",          label: "Gene" },
    { key: "vf",            label: "Virulence factor" },
    { key: "vfc",           label: "Category" },
    { key: "source_strain", label: "Source" },
];

const EPITOPE_COLUMNS = [
    { key: "protein_name", label: "Protein" },
    { key: "species",      label: "Source species", italic: true },
    { key: "total_assay",  label: "Assays" },
];

// ========================= 检索来源 =========================
// table        —— /search 的 main_table
// fields       —— 模糊匹配字段（LIKE，用 OR group 组合）；group[0] 决定列表页搜索框回填
// taxonFields  —— 关键词为纯数字时额外精确匹配的字段
// columns      —— 预览列
// href/cacheKey—— "View all" 跳转的列表页与它读取的缓存键

const SOURCES = {
    // 微生物身份字段；宿主相关字段归到 host 来源，两者不重叠
    pathogen: {
        label: "Strains",
        table: "pathogen",
        fields: ["species", "genus", "genome_name"],
        taxonFields: ["strain_taxon_id"],
        columns: PATHOGEN_COLUMNS,
        href: "/pathogens/",
        cacheKey: "pathogen_cache",
    },
    host: {
        label: "Strains",
        table: "pathogen",
        // group[0] 为 host_common_name：/pathogens 的回填逻辑正好按该字段反查
        fields: ["host_common_name", "host_scientific_name"],
        taxonFields: ["host_taxon_id"],
        columns: PATHOGEN_COLUMNS,
        href: "/pathogens/",
        cacheKey: "pathogen_cache",
    },
    amr: {
        label: "AMR genes",
        table: "amr",
        fields: ["best_hit_aro"],
        columns: AMR_COLUMNS,
        href: "/amr/",
        cacheKey: "amr_cache",
    },
    vf: {
        label: "VF genes",
        table: "vf_view",
        // 基因名走 vf_view.gene，毒力因子名称走 vf_view.vf
        fields: ["gene", "vf"],
        columns: VF_COLUMNS,
        href: "/vf/",
        cacheKey: "vf_cache",
    },
    epitope: {
        label: "Epitopes",
        table: "epitope",
        fields: ["protein_name"],
        columns: EPITOPE_COLUMNS,
        href: "/epitope/",
        cacheKey: "epitope_cache",
    },
};

// ========================= 检索类别（下拉选项，无 all） =========================

const CATEGORIES = {
    pathogen: { label: "Pathogens",           sources: ["pathogen"] },
    gene:     { label: "Genes",               sources: ["amr", "vf"] },
    host:     { label: "Hosts",               sources: ["host"] },
    amr:      { label: "AMR genes",           sources: ["amr"] },
    vf:       { label: "Virulence factors",   sources: ["vf"] },
    epitope:  { label: "Epitopes & proteins", sources: ["epitope"] },
};

// 类别 → 输入提示（主页与结果页共用同一套文案）
const SCOPE_PLACEHOLDER = {
    pathogen: "Search species, genus or strain name…",
    gene: "Enter a gene name (e.g. blaCTX-M, ompA)…",
    host: "Search a host name (e.g. pig, chicken, cattle)…",
    amr: "Enter a resistance gene name (e.g. blaCTX-M)…",
    vf: "Enter a virulence gene or factor name…",
    epitope: "Enter a protein name (e.g. OmpA)…",
};

// ========================= 检索 =========================

/**
 * 构造某个来源的检索条件（OR group；纯数字关键词额外精确匹配 taxon id）
 * @param {object} source
 * @param {string} keyword
 * @returns {Array<object>}
 */
function buildConditions(source, keyword) {
    const group = source.fields.map((field) => ({
        field,
        op: "like",
        value: `%${escapeLike(keyword)}%`,
    }));

    if (source.taxonFields && /^\d+$/.test(keyword)) {
        source.taxonFields.forEach((field) => {
            group.push({ field, op: "=", value: Number(keyword) });
        });
    }

    return [{ connector: "OR", group }];
}

/**
 * 调用现有 /search 接口
 * @param {object} source
 * @param {string} keyword
 * @param {AbortSignal} signal
 * @returns {Promise<{rows: Array<object>, total: number}>}
 */
async function postSearch(source, keyword, signal) {
    const res = await fetch(SEARCH_ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal,
        body: JSON.stringify({
            main_table: source.table,
            conditions: buildConditions(source, keyword),
            page: 1,
            per_page: PREVIEW_ROWS,
        }),
    });

    const json = await res.json();
    if (!json || json.code !== 200) {
        throw new Error((json && json.error) || "search failed");
    }
    return { rows: json.data || [], total: json.total || 0 };
}

/**
 * 把条件写入来源对应模块的缓存并跳到该列表页
 * @param {string} sourceKey
 * @param {string} keyword
 */
function goToSource(sourceKey, keyword) {
    const source = SOURCES[sourceKey];
    if (!source) return;

    try {
        sessionStorage.setItem(source.cacheKey, JSON.stringify({
            searchConditions: buildConditions(source, keyword),
            filterConditions: [],
            page: 1,
        }));
    } catch (e) {
        console.warn(e);
    }
    window.location.href = source.href;
}

// ========================= 渲染 =========================

/**
 * 来源子标题（仅在类别含多个来源时展示）
 * @param {object} source
 * @param {{rows: Array<object>, total: number}|null} result
 * @returns {string} HTML
 */
function renderSourceTitle(source, result) {
    const note = result
        ? `${result.total.toLocaleString()} ${result.total === 1 ? "result" : "results"}`
        : "search failed";
    return `
        <h3 class="search-source-title">${escapeHtml(source.label)}
            <span class="search-count">${note}</span>
        </h3>`;
}

/**
 * 单个来源的预览表 + 脚注（无命中返回空字符串）
 * @param {object} source
 * @param {{rows: Array<object>, total: number}|null} result
 * @returns {string} HTML
 */
function renderSourceTable(source, result) {
    if (!result || result.total === 0) return "";

    const head = source.columns
        .map((col) => `<th>${escapeHtml(col.label)}</th>`)
        .join("");

    const rows = result.rows.map((row) => {
        const cells = source.columns.map((col, index) => {
            const raw = row[col.key];
            const html = col.render
                ? col.render(raw, row)
                : (raw === null || raw === undefined || raw === ""
                    ? "—"
                    : escapeHtml(raw));
            const inner = col.italic && !col.render ? `<em>${html}</em>` : html;

            // 首列沿用 page.css 的 .col-org / .org-name（衬线、加粗、不含链接）
            const tdClass = index === 0 ? ` class="col-org"` : "";
            const spanClass = index === 0 ? ` class="org-name"` : "";
            return `<td${tdClass}><span${spanClass}>${inner}</span></td>`;
        }).join("");

        return `
            <tr>
                ${cells}
                <td class="col-link">
                    <a href="#" class="row-link"
                       data-source="${escapeHtml(sourceKeyOf(source))}"
                       aria-label="View all results">→</a>
                </td>
            </tr>`;
    }).join("");

    const shown = result.rows.length;
    const more = result.total > shown
        ? `Showing ${shown} of ${result.total.toLocaleString()}`
        : `${shown} shown`;

    return `
        <div class="table-wrap">
            <table class="catalog-table">
                <thead>
                    <tr>${head}<th></th></tr>
                </thead>
                <tbody>${rows}</tbody>
            </table>
        </div>
        <div class="search-footer">
            <span class="search-footer-note">${more}</span>
            <a href="${source.href}" class="search-viewall"
               data-source="${escapeHtml(sourceKeyOf(source))}">
                View all ${result.total.toLocaleString()} →
            </a>
        </div>`;
}

/**
 * 由来源对象反查它在 SOURCES 中的键（渲染时需要挂到 DOM 上的跳转标识）
 * @param {object} source
 * @returns {string}
 */
function sourceKeyOf(source) {
    return Object.keys(SOURCES).find((key) => SOURCES[key] === source) || "";
}

/**
 * 渲染当前类别的结果
 * @param {object} category
 * @param {Map<string, object|null>} results 来源 key → 结果（null 表示失败）
 * @param {string} keyword
 */
function renderCategory(category, results, keyword) {
    const container = document.getElementById("search-results");
    if (!container) return;

    const blocks = category.sources.map((key) => ({
        source: SOURCES[key],
        result: results.get(key) ?? null,
    }));

    const total = blocks.reduce(
        (sum, block) => sum + (block.result ? block.result.total : 0), 0);
    const anyHit = blocks.some((block) => block.result && block.result.total > 0);

    // 类别含多个来源（Gene）时才显示各来源子标题
    const multi = blocks.length > 1;

    const sourceBlocks = blocks.map(({ source, result }) => {
        const title = multi ? renderSourceTitle(source, result) : "";
        const table = renderSourceTable(source, result);

        if (!result) {
            return `<div class="search-source">${title}
                <p class="search-source-note">Could not load results for this source.</p>
            </div>`;
        }
        if (result.total === 0) {
            return `<div class="search-source">${title}
                <p class="search-source-note">No records matched.</p>
            </div>`;
        }
        return `<div class="search-source">${title}${table}</div>`;
    }).join("");

    const summary = `
        <p class="search-summary">
            <strong>${total.toLocaleString()}</strong> ${total === 1 ? "match" : "matches"} for
            <strong>“${escapeHtml(keyword)}”</strong> in
            <strong>${escapeHtml(category.label)}</strong>.
        </p>`;

    const section = `
        <section class="search-section${anyHit ? "" : " is-empty"}">
            <h2 class="search-section-title">${escapeHtml(category.label)}
                <span class="search-count">${total.toLocaleString()}
                    ${total === 1 ? "result" : "results"}</span>
            </h2>
            ${sourceBlocks}
        </section>`;

    const emptyNote = anyHit ? "" : `
        <p class="search-empty-note">
            No records matched this keyword. Try a shorter term, a species name
            (e.g. <em>Escherichia coli</em>), a host (e.g. pig), or a gene symbol.
        </p>`;

    container.innerHTML = summary + section + emptyNote;
}

// ========================= 页面入口 =========================

/**
 * 从容器 data-* 读取查询参数
 * @returns {{q: string, scope: string}}
 */
function readQuery() {
    const container = document.getElementById("search-results");
    const scope = (container?.dataset.scope || "").toLowerCase();
    return {
        q: (container?.dataset.q || "").trim(),
        // URL 上的 scope 缺失或非法时回落到第一个类别
        scope: CATEGORIES[scope] ? scope : "pathogen",
    };
}

async function runSearch() {
    const container = document.getElementById("search-results");
    if (!container) return;

    const { q, scope } = readQuery();

    if (q.length < MIN_KEYWORD_LENGTH) {
        container.innerHTML = `
            <p class="search-empty-note">
                Please enter at least ${MIN_KEYWORD_LENGTH} characters to search.
            </p>`;
        return;
    }

    const category = CATEGORIES[scope];
    const results = new Map();

    // 同一类别的多个来源并行请求；单个失败/超时只影响它自己
    await Promise.all(category.sources.map(async (key) => {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
        try {
            results.set(key, await postSearch(SOURCES[key], q, controller.signal));
        } catch (e) {
            console.error(`Search failed for "${key}":`, e);
            results.set(key, null);
        } finally {
            clearTimeout(timer);
        }
    }));

    renderCategory(category, results, q);
}

document.addEventListener("DOMContentLoaded", () => {
    const container = document.getElementById("search-results");
    const select = document.getElementById("search-select");
    const input = document.getElementById("search-input");

    // 输入提示随类别变化（例如选 AMR 后提示输入基因名）
    function syncPlaceholder() {
        const scope = select ? select.value : "pathogen";
        if (input) {
            input.placeholder = SCOPE_PLACEHOLDER[scope] || SCOPE_PLACEHOLDER.pathogen;
        }
    }

    function goSearch() {
        const q = input ? input.value.trim() : "";
        if (!q) { if (input) input.focus(); return; }
        const scope = select ? select.value : "pathogen";
        window.location.href =
            `/results?q=${encodeURIComponent(q)}&scope=${encodeURIComponent(scope)}`;
    }

    if (select) {
        // 用 URL 上的 scope 回填下拉，再同步输入提示
        const { scope } = readQuery();
        if (CATEGORIES[scope]) select.value = scope;
        select.addEventListener("change", syncPlaceholder);
        syncPlaceholder();
    }

    const searchBox = document.getElementById("search");
    if (searchBox) {
        searchBox.addEventListener("click", (e) => {
            if (!e.target.closest("button")) return;
            goSearch();
        });
        searchBox.addEventListener("keydown", (e) => {
            if (e.key !== "Enter") return;
            e.preventDefault();
            goSearch();
        });
    }

    // 结果页搜索框默认回填当前关键词
    if (input && !input.value) {
        input.value = readQuery().q;
    }

    // 预览行箭头 / View all → 跳对应列表页（带上同一组条件）
    if (container) {
        const { q } = readQuery();
        container.addEventListener("click", (event) => {
            const trigger = event.target.closest("a[data-source]");
            if (!trigger) return;
            event.preventDefault();
            goToSource(trigger.dataset.source, q);
        });
    }

    runSearch();
});
