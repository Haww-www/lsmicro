// ========================= 静态数据配置 =========================

// 统计卡片静态数据
const STATIC_STATISTICS = {
  kpis: {
    totalGenomesKPI: 84607,
    totalAMRKPI: 1165347,
    totalVFKPI: 1786731,
    totalZoonosisKPI: 6085,
  },
  details: [
    { name: "Bacterial Genomes", value: 69896 },
    { name: "Viral Genomes", value: 14711 },
    { name: "Epitope", value: 4832 },
    { name: "Protein-Protein Interactions", value: 69896 },
    { name: "Drug-Target Interactions", value: 1518669 },
    { name: "Antimicrobial Peptides", value: 24678 },
    { name: "Antimicrobial Susceptibility Testing", value: 951582 },
  ],
};

// 人畜共患病静态数据（按菌株数降序）
const STATIC_ZOONOSES = [
    { pathogen: "Streptococcus suis",         disease: "Streptococcal infection", count: 2691 },
    { pathogen: "Campylobacter jejuni",       disease: "Campylobacteriosis",      count: 972  },
    { pathogen: "Campylobacter coli",         disease: "Campylobacteriosis",      count: 535  },
    { pathogen: "Brucella abortus",           disease: "Brucellosis",             count: 335  },
    { pathogen: "Mycobacterium tuberculosis", disease: "Tuberculosis",            count: 304  },
    { pathogen: "Listeria monocytogenes",     disease: "Listeriosis",             count: 241  },
    { pathogen: "Brucella melitensis",        disease: "Brucellosis",             count: 184  },
    { pathogen: "Bacillus anthracis",         disease: "Anthrax",                 count: 143  },
];

// ========================= 统计卡片模块 =========================

/**
 * 显示静态统计数据
 */
function showDefaultStatistics() {
  // KPI 静态值
  for (const [id, value] of Object.entries(STATIC_STATISTICS.kpis)) {
    const el = document.getElementById(id);
    if (el) el.innerText = Number(value).toLocaleString();
  }

  // 详情表格静态值
  const tbody = document.querySelector("#stats-detail-table tbody");
  if (!tbody) {
    console.error("Missing #stats-detail-table tbody");
    return;
  }

  tbody.innerHTML = "";
  STATIC_STATISTICS.details.forEach((item) => {
    const row = tbody.insertRow();
    row.insertCell(0).textContent = item.name;
    row.insertCell(1).textContent = Number(item.value).toLocaleString();
  });
}

// ========================= 菌株检索跳转 =========================

// 列表页读取的状态缓存键（与 /pathogens 页面共用）
const PATHOGEN_CACHE_KEY = "pathogen_cache";

/**
 * 跳转到 /pathogens 列表页，并把检索条件写入 sessionStorage
 * （条件由列表页以 POST /search 执行，URL 不再携带 taxon_id；
 *  taxon_id 精确匹配会漏掉同物种下的其他 taxon，如亚种与重命名条目）
 * @param {Array<object>} searchConditions 检索条件，空数组表示不带条件
 */
function goToPathogenList(searchConditions) {
  try {
    sessionStorage.setItem(
      PATHOGEN_CACHE_KEY,
      JSON.stringify({ searchConditions, filterConditions: [], page: 1 }),
    );
  } catch (e) {
    console.warn(e);
  }
  window.location.href = "/pathogens";
}

/**
 * 按 genome_name LIKE 检索菌株
 * @param {string} genomeName genome_name 模糊匹配关键词
 */
function searchPathogenByGenomeName(genomeName) {
  goToPathogenList([
    { field: "genome_name", op: "like", value: `%${genomeName}%` },
  ]);
}

/**
 * 为表格容器绑定行点击：命中 [data-search-genome] 时按 genome_name LIKE 检索
 * @param {string} containerId 容器 ID
 */
function bindGenomeNameSearch(containerId) {
  const container = document.getElementById(containerId);
  if (!container || container.dataset.searchBound === "1") return;

  container.dataset.searchBound = "1";
  container.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-search-genome]");
    if (!trigger) return;
    event.preventDefault();
    searchPathogenByGenomeName(trigger.dataset.searchGenome);
  });
}

// ========================= 人畜共患病模块 =========================

function loadZoonoses() {
    renderZoonoses("zoonoses-grid", STATIC_ZOONOSES);
}

/**
 * 渲染人畜共患病表格
 * @param {string} containerId 容器 ID
 * @param {Array<{pathogen:string, disease:string, count:number}>} list
 */
function renderZoonoses(containerId, list) {
    const container = document.getElementById(containerId);
    if (!container) return;

    if (!list || list.length === 0) {
        container.innerHTML =
            '<p class="zoonoses-loading">No zoonoses data available</p>';
        return;
    }

    const rows = list.map((item) => `
        <tr>
            <td class="col-pathogen">
                <a href="/pathogens" data-search-genome="${escapeHtml(item.pathogen)}"><em>${escapeHtml(item.pathogen)}</em></a>
            </td>
            <td class="col-disease hide-md">${escapeHtml(item.disease)}</td>
            <td class="col-count">${Number(item.count).toLocaleString()}</td>
            <td class="col-link">
                <a href="/pathogens" data-search-genome="${escapeHtml(item.pathogen)}" class="row-link" aria-label="View strains">→</a>
            </td>
        </tr>
    `).join("");

    container.innerHTML = `
        <table class="zoonoses-table">
            <thead>
                <tr>
                    <th>Pathogen</th>
                    <th class="hide-md">Disease</th>
                    <th class="col-count">Strains</th>
                    <th></th>
                </tr>
            </thead>
            <tbody>${rows}</tbody>
        </table>
        <div class="zoonoses-footer">
            <span class="zoonoses-footer-note">Top 8 by strain count</span>
            <a href="/pathogens?zoonosis=1" class="zoonoses-viewall">View all →</a>
        </div>
    `;
}

// ========================= ESKAPE 耐药菌模块 =========================

/**
 * ESKAPE 六种重点耐药菌
 * match 为 genome_name LIKE 的匹配关键词（Enterobacter 在 ESKAPE 中以属计）
 */
const ESKAPE_SPECIES = [
  { name: "Enterococcus faecium",    match: "Enterococcus faecium",    gram: "Gram-positive" },
  { name: "Staphylococcus aureus",   match: "Staphylococcus aureus",   gram: "Gram-positive" },
  { name: "Klebsiella pneumoniae",   match: "Klebsiella pneumoniae",   gram: "Gram-negative" },
  { name: "Acinetobacter baumannii", match: "Acinetobacter baumannii", gram: "Gram-negative" },
  { name: "Pseudomonas aeruginosa",  match: "Pseudomonas aeruginosa",  gram: "Gram-negative" },
  { name: "Enterobacter spp.",       match: "Enterobacter",            gram: "Gram-negative" },
];

const STATS_ENDPOINT = "/stats";

/**
 * 调用 /stats 统计接口
 * @param {object} body 请求体（main_table / group_field / conditions）
 * @returns {Promise<Array<{name:string, value:number}>>}
 */
function fetchStats(body) {
  return fetch(STATS_ENDPOINT, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
    .then((res) => res.json())
    .then((res) => {
      if (!res || res.code !== 200) {
        throw new Error(res && res.error ? res.error : "Statistics endpoint returned an error");
      }
      return res.data || [];
    });
}

/**
 * 加载并渲染 ESKAPE 统计信息
 * 每种菌各发一次 /stats：条件为 genome_name LIKE '%菌名%'、按 strain_taxon_id 分组
 * （该列无空值，分组求和即等价于 COUNT(*) 的模糊匹配总数）。
 * 这样避免 taxon_id 精确匹配漏掉同物种下的其他 taxon（如亚种、重命名条目）。
 */
function loadEskape() {
  const container = document.getElementById("eskape-grid");
  if (!container) return;

  Promise.all(
    ESKAPE_SPECIES.map((species) =>
      fetchStats({
        main_table: "pathogen",
        group_field: "strain_taxon_id",
        conditions: [
          { field: "genome_name", op: "like", value: `%${species.match}%` },
        ],
      })
        .then((rows) =>
          rows.reduce((sum, row) => sum + (Number(row.value) || 0), 0),
        )
        .catch((err) => {
          console.error(`Failed to load statistics for ${species.name}:`, err);
          return 0;
        }),
    ),
  ).then((counts) => {
    // 六种重点耐药菌全部为 0，说明统计接口不可用而非真实为空
    if (counts.every((count) => count === 0)) {
      container.innerHTML =
        '<p class="zoonoses-loading">ESKAPE statistics unavailable</p>';
      return;
    }

    const list = ESKAPE_SPECIES.map((species, index) => ({
      ...species,
      count: counts[index],
    })).sort((a, b) => b.count - a.count);

    renderEskape("eskape-grid", list);
  });
}

/**
 * 渲染 ESKAPE 表格（版式与人畜共患病表格一致）
 * @param {string} containerId 容器 ID
 * @param {Array<{name:string, match:string, gram:string, count:number}>} list
 */
function renderEskape(containerId, list) {
    const container = document.getElementById(containerId);
    if (!container) return;

    if (!list || list.length === 0) {
        container.innerHTML =
            '<p class="zoonoses-loading">No ESKAPE data available</p>';
        return;
    }

    const rows = list.map((item) => {
        const key = escapeHtml(item.match);
        return `
        <tr>
            <td class="col-pathogen">
                <a href="/pathogens" data-search-genome="${key}"><em>${escapeHtml(item.name)}</em></a>
            </td>
            <td class="col-disease hide-md">${escapeHtml(item.gram)}</td>
            <td class="col-count">${Number(item.count).toLocaleString()}</td>
            <td class="col-link">
                <a href="/pathogens" data-search-genome="${key}" class="row-link" aria-label="View strains">→</a>
            </td>
        </tr>
    `;
    }).join("");

    container.innerHTML = `
        <table class="zoonoses-table">
            <thead>
                <tr>
                    <th>Pathogen</th>
                    <th class="hide-md">Gram</th>
                    <th class="col-count">Strains</th>
                    <th></th>
                </tr>
            </thead>
            <tbody>${rows}</tbody>
        </table>
        <div class="zoonoses-footer">
            <span class="zoonoses-footer-note">Six priority antimicrobial-resistant bacteria, ranked by strain count</span>
            <a href="/pathogens?reset=1" class="zoonoses-viewall">View all pathogens →</a>
        </div>
    `;
}

// ========================= 工具函数 =========================

/**
 * 简单的 HTML 转义
 * @param {string} str
 * @returns {string}
 */
function escapeHtml(str) {
  return String(str).replace(/[&<>]/g, function (m) {
    if (m === "&") return "&amp;";
    if (m === "<") return "&lt;";
    if (m === ">") return "&gt;";
    return m;
  });
}

// ========================= 页面入口 =========================

document.addEventListener("DOMContentLoaded", () => {
    showDefaultStatistics();
    loadZoonoses();
    loadEskape();
    bindGenomeNameSearch("zoonoses-grid");
    bindGenomeNameSearch("eskape-grid");
});