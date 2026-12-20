/*
  static/js/tree.js —— EvoTree 建树页逻辑（无框架，ES2017）

  页面：/tools/evotree/tree?job=<job_id>（templates/tree.html，Jinja 注入 window.EVOTREE）

  职责
    1) 从 ?job= 取任务号；没有就回上传页 /tools/evotree/
    2) GET /tools/evotree/jobs/<id>/result 拿 species / ani / warning / newick / metadata
    3) 用 phylotree 0.1.10（d3 v3）渲染交互树；树画出来之后才展开右侧栏
    4) 节点颜色 = 宿主、形状 = 采集地；用户样本砖红色加粗
    5) 侧栏：Summary、按宿主/采集地筛选（裁剪 newick 后重绘）、节点详情、
       导出 Newick / SVG、点击内部节点折叠/展开分支、布局切换
*/
(function () {
  "use strict";

  // 同源部署：模板注入 apiBase（/tools/evotree/）；单独调试时也能回退到默认前缀
  const API = (window.EVOTREE && window.EVOTREE.apiBase) || "/tools/evotree/";
  const UPLOAD_PAGE = (window.EVOTREE && window.EVOTREE.uploadUrl) || "/tools/evotree/";
  const REPORT_PAGE = (window.EVOTREE && window.EVOTREE.reportUrl) || "/tools/evotree/report";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const USER_SAMPLE_FALLBACK = "USER_SAMPLE";
  const DEFAULT_SAMPLE_NAME = "Your sample";   // 用户样本没有标签时的兜底显示名

  // 参考基因组 accession 的外链
  const NCBI_GENOME_URL = "https://www.ncbi.nlm.nih.gov/datasets/genome/";
  const LSMICRO_ACCESSION_URL = "/pathogens/accession/";   // 主站：accession -> 微生物详情页

  // ----------------------------- 元素 -----------------------------
  const sidebar = document.getElementById("sidebar");
  const summaryPanel = document.getElementById("summary-panel");
  const resSpecies = document.getElementById("res-species");
  const resReference = document.getElementById("res-reference");
  const resAni = document.getElementById("res-ani");
  const resModel = document.getElementById("res-model");
  const resWarning = document.getElementById("res-warning");
  const resSnpsRow = document.getElementById("res-snps-row");
  const resSnps = document.getElementById("res-snps");
  const sampleTable = document.getElementById("sample-table");
  const sampleTableBody = sampleTable ? sampleTable.querySelector("tbody") : null;
  const aniBlock = document.getElementById("ani-block");
  const aniChart = document.getElementById("ani-chart");

  const detailPanel = document.getElementById("detail-panel");
  const nodeDetail = document.getElementById("node-detail");
  const speciesTabs = document.getElementById("species-tabs");
  const treeContainer = document.getElementById("tree-container");
  const legendBox = document.getElementById("tree-legend");
  const treeError = document.getElementById("tree-error");

  const filterPanel = document.getElementById("filter-panel");
  const filterHostsBlock = document.getElementById("filter-hosts-block");
  const filterCountriesBlock = document.getElementById("filter-countries-block");
  const filterHostsItems = document.getElementById("filter-hosts");
  const filterCountriesItems = document.getElementById("filter-countries");
  const filterAllBtn = document.getElementById("filter-all-btn");

  const annotationPanel = document.getElementById("annotation-panel");
  const annotationList = document.getElementById("annotation-list");
  const annotationApply = document.getElementById("annotation-apply");
  const annotationReset = document.getElementById("annotation-reset");
  const annotationStatus = document.getElementById("annotation-status");

  const labelSizeInput = document.getElementById("label-size");
  const labelSizeValue = document.getElementById("label-size-value");
  const nodeSizeInput = document.getElementById("node-size");
  const nodeSizeValue = document.getElementById("node-size-value");
  const branchSizeInput = document.getElementById("branch-size");
  const branchSizeValue = document.getElementById("branch-size-value");
  const spreadInput = document.getElementById("spread-size");
  const spreadValue = document.getElementById("spread-size-value");
  const layoutBtn = document.getElementById("layout-btn");
  const resetBtn = document.getElementById("reset-btn");
  const svgBtn = document.getElementById("svg-btn");
  const nwkBtn = document.getElementById("nwk-btn");
  const reportBtn = document.getElementById("report-btn");

  // ----------------------------- 状态 -----------------------------
  const state = {
    jobId: new URLSearchParams(window.location.search).get("job") || "",
    newick: null,          // 后端返回的完整 newick（导出/筛选的原始数据）
    viewNewick: null,      // 当前实际渲染的 newick（按宿主/采集地筛选后的结果）
    metadata: {},
    userSample: USER_SAMPLE_FALLBACK,
    selectedHosts: {},     // 已勾选的宿主（默认全选）
    selectedCountries: {}, // 已勾选的采集地（默认全选）
    radial: false,
    tree: null,            // d3.layout.phylotree 实例
    svgEl: null,           // 当前树的 svg，导出时使用
    result: null,
    trees: [],             // 多物种时每棵树一份（单物种就一项）
    activeIndex: -1,        // 当前页签
    activeTree: null,       // 当前展示的树数据
    hostColor: {},          // 宿主 -> 颜色
    countryShape: {},       // 采集地 -> d3 图形类型
    labelFont: 15,          // 叶标签字号（工具栏 Text 滑杆）
    nodeScale: 1,           // 节点标记缩放（工具栏 Node 滑杆，1 = 100%）
    branchWidth: 2,         // 树枝粗细（工具栏 Branch 滑杆，单位 px）
    spread: 1,              // 画布放大倍数（工具栏 Spread 滑杆，1 = 100%）
    refAccession: "",       // 本次任务的参考基因组 accession（后端 result.ref_accession）
    styleTimer: null,       // 滑杆拖动的重绘节流
    savedAnnotations: {},   // 注释面板里"已保存"的值（key = 叶名），用于判断脏行与 Reset
    overrideCounts: {},     // 后端已保存的覆盖条数（species -> count），来自 result.annotation_overrides
    selectedDatum: null     // 当前在 Node details 里展示的节点（改注释后用它刷新详情）
  };

  // 宿主用颜色区分（避开用户样本的强调色），采集地用形状区分
  // 库里已知的宿主只有 5 种（pathogen.host_common_name：Pig / Cow / Chicken / Sheep / Goat），
  // 颜色按「名字 → 固定颜色」绑定，增删宿主时不会让已有颜色整体挪位；
  // 数组顺序按字母序，与历史「按名称排序取色」的结果完全一致。
  const KNOWN_HOSTS = ["Chicken", "Cow", "Goat", "Pig", "Sheep"];
  const HOST_COLORS = ["#b8761a", "#2f5f9e", "#2e7d4f", "#9a4a7d", "#3c9aa8"];
  // 用户上传的宿主可能不在这 5 种里（Human、Duck、Cattle 的其它写法……），
  // 这些宿主从扩展色板取色，绝不复用上面 5 个颜色；
  // 扩展色板用完时用黄金角色相继续生成，保证同一棵树里每个宿主仍然可区分。
  const EXTRA_HOST_COLORS = [
    "#7b3fd4", "#cf3b4c", "#7fa62b", "#7d4a1c", "#c34a9a", "#263b6b"
  ];
  // 常见同义写法并到已知宿主，避免 "Cattle" 被当成新宿主抢一个扩展色
  const HOST_ALIASES = {
    cattle: "Cow", bovine: "Cow", cow: "Cow",
    pig: "Pig", swine: "Pig", hog: "Pig",
    chicken: "Chicken", poultry: "Chicken", hen: "Chicken",
    sheep: "Sheep", ovine: "Sheep",
    goat: "Goat", caprine: "Goat"
  };
  // 最多给 8 个国家分配独立形状；d3 v3 只有前 6 种内置符号，
  // 星形 / 六边形 / 空心圆用自定义 path 补足（见 CUSTOM_SHAPES）
  const COUNTRY_SHAPES = [
    "square", "triangle-up", "diamond", "cross",
    "triangle-down", "circle", "star", "hexagon"
  ];
  const SHAPE_LIMIT = COUNTRY_SHAPES.length;
  const OTHER_SHAPE = "other";
  const USER_COLOR = "#8b2e2e";      // 与 CSS 的 --accent 一致

  // 树上的文字：phylotree 默认 font_size = 12px（叶多时还会按行距自动缩小），
  // 这里通过 tree.font_size() 传入工具栏可调的字号，并用 TREE_LABEL_GAP 把叶标签和节点标记拉开
  const TREE_LABEL_GAP = 8;      // 节点标记与文字之间的水平间距（px）

  // ----------------------------- 小工具 -----------------------------
  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  /** 扩展宿主色板用完后的兜底：按色相生成颜色（SVG fill 支持 hsl() 写法）。 */
  function hslColor(hue, saturation, lightness) {
    return "hsl(" + Math.round(hue) + ", " + saturation + "%, " + lightness + "%)";
  }

  /** 稳定的字符串哈希：只用来给未知宿主挑扩展颜色，不需要跨语言一致。 */
  function hashText(text) {
    let hash = 0;
    const value = String(text || "");
    for (let index = 0; index < value.length; index += 1) {
      hash = (hash * 31 + value.charCodeAt(index)) % 1000003;
    }
    return hash;
  }

  function showError(element, message) {
    if (!message) {
      element.hidden = true;
      element.textContent = "";
      return;
    }
    element.hidden = false;
    element.textContent = message;
  }

  async function safeJson(response) {
    try {
      return await response.json();
    } catch (error) {
      return {};
    }
  }

  // ----------------------------- 读取任务结果 -----------------------------
  /**
   * 建树页只负责展示：job_id 由上传页通过 ?job=<id> 传进来。
   * 进入本页时任务已经完成（上传页收到 done 事件才跳转），所以这里只请求一次结果；
   * 侧栏在树渲染成功之后才展开，见 revealSidebar()。
   */
  async function loadJob() {
    if (!state.jobId) {
      window.location.replace(UPLOAD_PAGE);   // 没有 job_id：回上传页
      return;
    }

    let data;
    try {
      const response = await fetch(API + "jobs/" + encodeURIComponent(state.jobId) + "/result");
      data = await safeJson(response);
      if (!response.ok) {
        throw new Error(data.error || data.detail || ("HTTP " + response.status));
      }
    } catch (error) {
      showError(treeError, "Failed to load the result: " + (error.message || error));
      return;
    }

    if (data.error) {
      showError(
        treeError,
        data.error === "pending"
          ? "This analysis is still running; progress is shown on the upload page"
          : String(data.error)
      );
      return;
    }

    renderResult(data);
    // 树画出来之后才显示侧栏（Summary / Filter nodes / Node details）。
    // 侧栏会改变画布的可视区域，若尺寸因此变化就重绘一次，让树按新区域排版。
    if (state.svgEl) {
      const widthBefore = treeContainer.clientWidth;
      const heightBefore = treeContainer.clientHeight;
      revealSidebar();
      if (treeContainer.clientWidth !== widthBefore || treeContainer.clientHeight !== heightBefore) {
        renderTree();
      }
    }
  }

  /** 树渲染成功后一次性展开侧栏；渲染失败则保持隐藏，只在画布上显示错误。 */
  function revealSidebar() {
    if (sidebar) sidebar.hidden = false;
    summaryPanel.hidden = false;
    detailPanel.hidden = false;
    if (filterPanel && (Object.keys(state.hostColor).length || Object.keys(state.countryShape).length)) {
      filterPanel.hidden = false;
    }
  }

  function renderResult(result) {
    if (state.result) return;  // 已渲染过：避免重复渲染
    state.result = result;
    state.trees = normaliseTrees(result);
    state.overrideCounts = (result && result.annotation_overrides) || {};
    buildSpeciesTabs();
    activateTree(0);
  }

  /**
   * 多物种结果带 trees: [{species, newick, metadata, user_samples, ...}, ...]；
   * 旧任务（或单物种）没有 trees，就把整份结果当成唯一一棵树，行为与之前一致。
   */
  function normaliseTrees(result) {
    const trees = Array.isArray(result.trees)
      ? result.trees
          .filter(function (tree) { return tree && tree.newick; })
          .map(function (tree) {
            // 旧任务的 trees[] 可能没有模型字段，回退到顶层字段
            return Object.assign(
              {
                iqtree_model: result.iqtree_model,
                iqtree_model_requested: result.iqtree_model_requested
              },
              tree
            );
          })
      : [];
    if (trees.length) return trees;
    return [{
      species: result.species,
      ani: result.ani,
      warning: result.warning,
      newick: result.newick,
      metadata: result.metadata || {},
      annotation: result.annotation || {},
      ref_accession: result.ref_accession || "",
      iqtree_model: result.iqtree_model,
      iqtree_model_requested: result.iqtree_model_requested,
      user_sample: result.user_sample,
      user_samples: result.user_samples || []
    }];
  }

  /** 页签只在多物种时出现；每个页签带该树的样本数。 */
  function buildSpeciesTabs() {
    if (!speciesTabs) return;
    if (state.trees.length <= 1) {
      speciesTabs.hidden = true;
      speciesTabs.innerHTML = "";
      return;
    }
    speciesTabs.innerHTML = state.trees.map(function (tree, index) {
      const count = Array.isArray(tree.user_samples) ? tree.user_samples.length : 0;
      return '<button type="button" class="species-tab" data-tree-index="' + index + '">' +
        escapeHtml(prettySpecies(tree.species)) +
        (count ? '<span class="tab-count">' + count + "</span>" : "") +
        "</button>";
    }).join("");
    speciesTabs.hidden = false;
    updateSpeciesTabs();
  }

  function updateSpeciesTabs() {
    if (!speciesTabs) return;
    Array.prototype.forEach.call(
      speciesTabs.querySelectorAll(".species-tab"),
      function (button, index) {
        button.classList.toggle("active", index === state.activeIndex);
      }
    );
  }

  /** 物种名展示用：下划线换成空格（Escherichia_coli -> Escherichia coli）。 */
  function prettySpecies(name) {
    return String(name || "-").replace(/_/g, " ");
  }

  /**
   * 切到某一棵树：Summary / 样本概览 / 配色形状 / 图例 / 筛选 / 画布全部换成这棵树的数据。
   * 筛选状态按树独立，切换时回到“全部勾选”。
   */
  function activateTree(index) {
    const tree = state.trees[index];
    if (!tree) return;

    state.activeIndex = index;
    state.activeTree = tree;
    state.newick = String(tree.newick || "").trim();
    state.metadata = tree.metadata || {};
    state.userSample = tree.user_sample || USER_SAMPLE_FALLBACK;
    state.selectedHosts = {};
    state.selectedCountries = {};
    updateSpeciesTabs();

    renderSummary(tree);

    // 宿主 -> 颜色、采集地 -> 形状；筛选默认全选
    buildSymbolMaps();
    buildFilterPanel();
    buildLegend();
    // 建树后的注释修正面板（Host / Country），保存后重绘图例与筛选
    buildAnnotationPanel();

    // 诊断日志：F12 Console 里能直接确认后端是否带回了注释
    const annotated = Object.keys(state.metadata).filter(function (key) {
      const entry = state.metadata[key];
      return metaHost(entry) || metaCountry(entry);
    }).length;
    const info = tree.annotation || {};
    console.info(
      "[evotree] tree " + (index + 1) + "/" + state.trees.length +
      " (" + prettySpecies(tree.species) + "): " +
      Object.keys(state.metadata).length + " nodes, " +
      annotated + " annotated, " +
      Object.keys(state.hostColor).length + " hosts, " +
      Object.keys(state.countryShape).length + " countries; " +
      "annotation " + (info.matched || 0) + "/" + (info.leaf_total || 0) +
      " matched from " + (info.source || "-") + " (" + (info.rows || 0) + " rows)"
    );

    renderSampleSummary(tree);

    nodeDetail.className = "muted";
    nodeDetail.textContent = "";
    showError(treeError, "");
    if (!state.newick) {
      state.svgEl = null;
      showError(treeError, "The result contains no Newick string; the tree cannot be rendered");
      treeContainer.innerHTML = '<div class="tree-placeholder">No tree to display.</div>';
      return;
    }

    renderTree();
  }

  /** Summary 的三行 kv 随当前树更新。 */
  function renderSummary(tree) {
    resSpecies.textContent = prettySpecies(tree.species);

    const refAccession = String(tree.ref_accession || "").trim();
    state.refAccession = refAccession;
    // Summary 里只用 NCBI 一个入口
    resReference.innerHTML = refAccession
      ? '<a class="meta-link" href="' + NCBI_GENOME_URL + encodeURIComponent(refAccession) +
        '/" target="_blank" rel="noopener">' + escapeHtml(refAccession) + "</a>"
      : "-";

    const aniNumber = Number(tree.ani);
    resAni.textContent = isFinite(aniNumber) ? aniNumber.toFixed(2) + "%" : "-";

    if (resModel) {
      const model = String(tree.iqtree_model || "").trim();
      const requested = String(tree.iqtree_model_requested || "").trim();
      if (!model) {
        resModel.textContent = "-";
        resModel.removeAttribute("title");
      } else if (requested.toUpperCase() === "MFP" && model.toUpperCase() !== "MFP") {
        // 自动选模型时展示 ModelFinder 实际选中的模型
        resModel.textContent = model + " (auto)";
        resModel.title = "ModelFinder Plus selected " + model;
      } else {
        resModel.textContent = model;
        resModel.title = requested && requested !== model ? "Requested: " + requested : "";
      }
    }

    if (tree.warning) {
      resWarning.hidden = false;
      resWarning.textContent = "⚠ " + tree.warning;
    } else {
      resWarning.hidden = true;
      resWarning.textContent = "";
    }
  }

  // ----------------------------- 样本概览（表格 / ANI 归属图） -----------------------------
  /**
   * 单样本：在 Summary 的 kv 里补一行 SNP 数，并在下方画 ANI 归属图；
   * 多样本：用表格逐行列 sample / species / ANI / SNP，ANI 图只对单样本有意义，直接隐藏。
   * 旧任务没有这些字段时整体隐藏，不影响原有 Summary。
   */
  function renderSampleSummary(result) {
    const samples = Array.isArray(result.user_samples) ? result.user_samples : [];
    const single = samples.length === 1 ? samples[0] : null;

    if (single) {
      const snps = Number(single.snps);
      if (resSnpsRow) resSnpsRow.hidden = !isFinite(snps);
      if (resSnps) resSnps.textContent = isFinite(snps) ? String(snps) : "-";
      if (sampleTable) sampleTable.hidden = true;
      renderAniChart(single);
      return;
    }

    if (resSnpsRow) resSnpsRow.hidden = true;
    if (aniBlock) aniBlock.hidden = true;

    if (sampleTable && sampleTableBody) {
      if (samples.length) {
        sampleTableBody.innerHTML = samples.map(function (item) {
          const ani = Number(item.ani);
          const snps = Number(item.snps);
          return "<tr><td>" + escapeHtml(item.label || item.id || "-") + "</td>" +
            "<td>" + escapeHtml(item.species || "-") + "</td>" +
            "<td>" + (isFinite(ani) ? ani.toFixed(2) : "-") + "</td>" +
            "<td>" + (isFinite(snps) ? String(snps) : "-") + "</td></tr>";
        }).join("");
        sampleTable.hidden = false;
      } else {
        sampleTable.hidden = true;
      }
    }
  }

  /**
   * 物种名缩写：Escherichia coli / Escherichia_coli -> E. coli
   * 数据库里的物种名常带下划线，空格和下划线都当分隔符；完整名放在 title 里。
   */
  function abbreviateSpecies(name) {
    const parts = String(name || "").trim().split(/[\s_]+/).filter(Boolean);
    if (parts.length < 2) return parts[0] || "";
    return parts[0].charAt(0).toUpperCase() + ". " + parts.slice(1).join(" ");
  }

  /**
   * ANI 归属图：候选物种按 ANI 从高到低画横向条。
   * 起点取 min(90, 最低 ANI - 1)，让 9 个物种之间的差距看得见；
   * 低于 95% 种阈值的条用强调色标出，解释“为什么定成这个种、离第二名差多少”。
   */
  function renderAniChart(sample) {
    if (!aniBlock || !aniChart) return;
    const rows = (Array.isArray(sample.ani_all) ? sample.ani_all : [])
      .map(function (row) {
        return { species: String(row.species || "-"), ani: Number(row.ani) };
      })
      .filter(function (row) { return isFinite(row.ani); });

    if (!rows.length) {
      aniBlock.hidden = true;
      aniChart.innerHTML = "";
      return;
    }

    rows.sort(function (left, right) { return right.ani - left.ani; });
    const min = rows[rows.length - 1].ani;
    const baseline = Math.min(90, Math.floor(min) - 1);
    const span = Math.max(1, 100 - baseline);

    aniChart.innerHTML = rows.map(function (row) {
      const width = Math.max(0, Math.min(100, ((row.ani - baseline) / span) * 100));
      const low = row.ani < 95;
      return '<div class="ani-row">' +
        '<span class="ani-name" title="' + escapeHtml(row.species) + '">' +
        escapeHtml(abbreviateSpecies(row.species)) + "</span>" +
        '<span class="ani-track"><span class="ani-bar' + (low ? " low" : "") +
        '" style="width:' + width.toFixed(1) + '%"></span></span>' +
        '<span class="ani-value">' + row.ani.toFixed(2) + "</span>" +
        "</div>";
    }).join("");
    aniBlock.hidden = false;
  }

  // ----------------------------- 树渲染（phylotree 0.1.x 经典 API） -----------------------------
  function depsReady() {
    return typeof d3 !== "undefined" &&
      typeof d3.layout !== "undefined" &&
      typeof d3.layout.phylotree === "function";
  }

  function nodeName(node) {
    if (!node) return "";
    if (typeof node.name === "string" && node.name) return node.name;
    if (node.data && typeof node.data.name === "string" && node.data.name) return node.data.name;
    return "";
  }

  function nodeMeta(node) {
    const name = nodeName(node);
    if (node && node.meta) return node.meta;
    return (name && state.metadata[name]) || null;
  }

  /**
   * 注释字段兼容层：
   *   新后端返回 Country / Host，旧后端可能返回中文键「采集地」「宿主」，
   *   这里统一读取，前端样式不再依赖某一种字段名。
   */
  function metaCountry(meta) {
    if (!meta) return "";
    return meta["Country"] || meta["采集地"] || "";
  }

  /** 宿主名归一化：与后端 normalize_host 一致，合并 "cow" / "Cow" 这类大小写写法。 */
  function normalizeHostLabel(value) {
    const text = String(value || "").trim().replace(/\s+/g, " ");
    if (!text) return "";
    if (text === text.toLowerCase() || text === text.toUpperCase()) {
      return text.charAt(0).toUpperCase() + text.slice(1).toLowerCase();
    }
    return text;
  }

  /** 宿主 → 已知 5 个宿主之一（同义写法 / 大小写），否则返回归一化后的原值。 */
  function canonicalHost(value) {
    const label = normalizeHostLabel(value);
    if (!label) return "";
    return HOST_ALIASES[label.toLowerCase()] || label;
  }

  function metaHost(meta) {
    if (!meta) return "";
    return canonicalHost(meta["Host"] || meta["宿主"] || "");
  }

  /** 用户样本的显示名：优先用用户填写的名称，兜底默认名。 */
  function metaLabel(meta) {
    if (!meta) return "";
    const raw = meta["label"] || meta["Name"];
    if (!raw) return "";
    // 旧后端会返回中文占位名，这里统一换成英文默认名
    return raw === "你的样本" ? DEFAULT_SAMPLE_NAME : String(raw);
  }

  /** 是否代表参考基因组本身（后端在 metadata 里打了 isReference）。 */
  function isReferenceMeta(meta) {
    return Boolean(meta && meta.isReference);
  }

  /** 参考基因组叶的显示名：Reference (GCF_…)，没有 accession 时只显示 Reference。 */
  function referenceLabel(meta) {
    const accession = meta && meta.accession ? String(meta.accession).trim() : "";
    return accession ? "Reference (" + accession + ")" : "Reference";
  }

  /**
   * 叶标签排版：字号由 phylotree 的 font_size 统一控制（它会据此预留标签宽度、按行距自适应），
   * 这里只给叶标签加一个水平偏移 dx，让文字和节点标记之间留出空隙。
   * 该函数在每轮绘制时都会被调用，重复设置同一个 dx 是幂等的。
   */
  function styleTreeLabel(text, node) {
    if (!text || text.empty()) return;

    if (nodeName(node)) {
      // 叶标签：径向布局里 text 已按角度旋转，dx 正好沿半径向外
      const anchor = text.attr("text-anchor") || "start";
      text.attr("dx", anchor === "end" ? -TREE_LABEL_GAP : TREE_LABEL_GAP);
    } else {
      text.attr("dx", null);   // 内部节点（bootstrap 等）不加偏移
    }
  }

  /**
   * phylotree 0.1.x 没有 traverse_and_update / node.click 事件 / search_nodes，
   * 这里用 style_nodes（节点绘制时回调）统一控制颜色，保证布局切换 / 重绘后样式仍生效。
   */
  function styleTreeNodes(selection, node) {
    // 单个节点的样式出错不应该让整棵树渲染失败（phylotree 会把异常抛回 layout()）
    try {
      const text = selection.select("text");
      const name = nodeName(node);

      text.style("fill", null).style("font-weight", null).style("cursor", "pointer");
      styleTreeLabel(text, node);

      const meta = nodeMeta(node);
      const isUser = Boolean(meta && meta.isUser) || name === state.userSample;

      // 节点本身：颜色 = 宿主，形状 = 采集地
      applyMarker(selection, meta, isUser);

      if (isUser) {
        // 与参考节点一致加粗，但不染红：颜色跟随图例（宿主色由节点标记表达）
        text.text(metaLabel(meta) || DEFAULT_SAMPLE_NAME);
        text.style("fill", null).style("font-weight", "bold");
        return;
      }

      if (isReferenceMeta(meta)) {
        // 参考基因组叶：Reference (GCF_…) —— accession 来自 db/species/<sp>/ref/ 的文件名
        text.text(referenceLabel(meta)).style("font-weight", "bold");
        return;
      }
    } catch (error) {
      console.warn("[evotree] node styling failed:", error);
    }
  }

  /**
   * 从 metadata 里收集宿主 / 采集地，生成颜色与形状映射。
   * 宿主按名称排序取色（稳定）；采集地按「节点数从高到低」排序，
   * 前 SHAPE_LIMIT 个国家各用一种形状，其余统一为 other（空心圆），
   * 这样形状不再循环复用，图例里一个符号只对应一个国家。
   */
  function buildSymbolMaps() {
    const hosts = [];
    const counts = {};
    const meta = state.metadata || {};
    Object.keys(meta).sort().forEach(function (name) {
      const entry = meta[name] || {};
      const host = metaHost(entry);
      const country = metaCountry(entry);
      if (host && hosts.indexOf(host) === -1) hosts.push(host);
      if (country) counts[country] = (counts[country] || 0) + 1;
    });

    state.hostColor = {};
    state.countryShape = {};

    // 已知宿主固定用 HOST_COLORS，未知宿主从扩展色板另取一套颜色
    const known = [];
    const extra = [];
    hosts.forEach(function (host) {
      (KNOWN_HOSTS.indexOf(host) === -1 ? extra : known).push(host);
    });
    known.forEach(function (host) {
      state.hostColor[host] = HOST_COLORS[KNOWN_HOSTS.indexOf(host)];
    });
    // 未知宿主按「名字哈希」取扩展色：同一个宿主在不同任务里颜色一致，
    // 撞色时按固定顺序往后找空位，保证同一棵树里仍然两两不同
    const usedColors = new Set(known.map(function (host) {
      return state.hostColor[host];
    }));
    extra.sort().forEach(function (host, index) {
      let color = "";
      const start = hashText(host) % EXTRA_HOST_COLORS.length;
      for (let step = 0; step < EXTRA_HOST_COLORS.length; step += 1) {
        const candidate = EXTRA_HOST_COLORS[(start + step) % EXTRA_HOST_COLORS.length];
        if (!usedColors.has(candidate)) {
          color = candidate;
          break;
        }
      }
      if (!color) {
        color = hslColor((hashText(host) + index * 137.508 + 25) % 360, 52, 42);
      }
      usedColors.add(color);
      state.hostColor[host] = color;
    });

    const ranked = Object.keys(counts).sort(function (left, right) {
      return counts[right] - counts[left] || left.localeCompare(right);
    });
    ranked.forEach(function (country) {
      state.countryShape[country] = OTHER_SHAPE;
    });
    ranked.slice(0, SHAPE_LIMIT).forEach(function (country, index) {
      state.countryShape[country] = COUNTRY_SHAPES[index];
    });
  }

  // d3 v3 只内置 6 种符号，这里补 3 个自定义 path（半径 r 由字号换算）
  const CUSTOM_SHAPES = {
    star: function (r) {
      const points = [];
      for (let i = 0; i < 10; i += 1) {
        const angle = (Math.PI / 5) * i - Math.PI / 2;
        const length = i % 2 === 0 ? r : r * 0.45;
        points.push(
          (Math.cos(angle) * length).toFixed(2) + "," +
          (Math.sin(angle) * length).toFixed(2)
        );
      }
      return "M" + points.join("L") + "Z";
    },
    hexagon: function (r) {
      const points = [];
      for (let i = 0; i < 6; i += 1) {
        const angle = (Math.PI / 3) * i - Math.PI / 2;
        points.push(
          (Math.cos(angle) * r).toFixed(2) + "," +
          (Math.sin(angle) * r).toFixed(2)
        );
      }
      return "M" + points.join("L") + "Z";
    },
    other: function (r) {
      const inner = r * 0.45;
      return "M0," + (-r) + "A" + r + "," + r + " 0 1,0 0," + r +
        "A" + r + "," + r + " 0 1,0 0," + (-r) + "Z" +
        "M0," + (-inner) + "A" + inner + "," + inner + " 0 1,0 0," + inner +
        "A" + inner + "," + inner + " 0 1,0 0," + (-inner) + "Z";
    }
  };

  function symbolPath(type, size) {
    if (CUSTOM_SHAPES[type]) {
      return CUSTOM_SHAPES[type](Math.sqrt(Math.max(1, size) / Math.PI));
    }
    if (typeof d3 === "undefined" || !d3.svg || typeof d3.svg.symbol !== "function") return null;
    return d3.svg.symbol().type(type).size(size)();
  }

  /**
   * 给节点画“宿主=颜色、采集地=形状”的标记。
   *
   * 注意：phylotree 0.1.10 只给「内部节点」画 circle（叶节点默认没有圆点，
   * 除非打开 draw-size-bubbles），而且 circle 不带 cx/cy —— 位置来自父级 <g> 的
   * translate。所以这里不再依赖 circle 是否存在，直接在节点 <g> 的原点（0,0）
   * 追加一个 path，天然落在节点位置上；有原始 circle 时把它隐藏，避免叠加。
   */
  function applyMarker(group, meta, isUser) {
    if (!group || group.empty()) return;
    group.selectAll(".node-marker").remove();

    const circle = group.select("circle");
    const host = metaHost(meta);
    const country = metaCountry(meta);
    // 有宿主注释时与其他节点同一套图例配色；没有注释的用户样本才用强调色兜底
    const fill = host ? state.hostColor[host] : (isUser ? USER_COLOR : null);
    const shapeType = country ? state.countryShape[country] : null;

    if (fill === null && shapeType === null) {
      // 没有注释：恢复 phylotree 默认表现
      circle.style("opacity", null).style("fill", null);
      return;
    }

    // 注意：circle 不存在时（叶节点）selection.node() 是 null，
    // d3 v3 的 .attr() 读取会直接 null.getAttribute(...) 抛错，必须先 empty() 再读
    // 半径由 state.nodeScale（工具栏 Node 滑杆，1 = 100%）缩放；
    // 每次都从 circle 的原始 r 重新算，重复调用不会累乘
    const scale = state.nodeScale > 0 ? state.nodeScale : 1;
    let radius = 4 * scale;
    if (!circle.empty()) {
      const circleRadius = Number(circle.attr("r"));
      if (isFinite(circleRadius) && circleRadius > 0) radius = circleRadius * scale;
    }
    const type = shapeType || "circle";
    const d = symbolPath(type, Math.max(36, Math.pow(radius * 2.4, 2)));
    if (!d) {
      // d3 symbol 不可用时退化为只改颜色
      circle.style("fill", fill || null);
      return;
    }

    // 插到节点 <g> 的第一个子元素：标记在下、标签在上，避免压住叶名首字符
    group.insert("path", ":first-child")
      .attr("class", "node-marker")
      .attr("d", d)
      .attr("fill-rule", "evenodd")
      .style("fill", fill || "#9e9e9e")
      .style("stroke", "none")
      .style("pointer-events", "all")
      .style("cursor", "pointer")
      .on("click", function (datum) { showNodeDetail(datum); });

    if (!circle.empty()) circle.style("opacity", 0);   // 隐藏原圆点，避免与新形状叠加
  }

  /** 布局完成后按叶名再刷一遍样式：布局切换 / 重绘后依然保持颜色和形状。 */
  function restyleAllNodes() {
    if (!state.svgEl || typeof d3 === "undefined") return;
    d3.select(state.svgEl).selectAll("text").each(function (datum) {
      const name = nodeName(datum) || (this.textContent || "").trim();
      if (!name || !this.parentNode) return;
      const meta = state.metadata[name] || null;
      const isUser = Boolean(meta && meta.isUser) || name === state.userSample;
      if (isUser) {
        d3.select(this).text(metaLabel(meta) || DEFAULT_SAMPLE_NAME);
      } else if (isReferenceMeta(meta)) {
        d3.select(this).text(referenceLabel(meta));
      }
      applyMarker(d3.select(this.parentNode), meta, isUser);
    });
  }

  function shapeGlyph(type) {
    const glyphs = {
      "square": "■", "triangle-up": "▲", "diamond": "◆",
      "cross": "✚", "triangle-down": "▼", "circle": "●",
      "star": "★", "hexagon": "⬢", "other": "○"
    };
    return glyphs[type] || "●";
  }

  function shapeIcon(type, color) {
    const d = symbolPath(type, 90);
    if (d) {
      return '<svg class="lg-shape" viewBox="-7 -7 14 14"><path d="' + d +
        '" fill="' + color + '" fill-rule="evenodd"/></svg>';
    }
    return '<span class="lg-glyph">' + shapeGlyph(type) + "</span>";
  }

  /**
   * 画布右上角的图例：按宿主分组，组内列出该宿主实际出现的采集地。
   *
   * 逻辑：
   *   - 只看当前树上可见的叶节点（筛选后的结果），因此图例永远和画面一致；
   *   - 宿主决定颜色，采集地决定形状；同一宿主下可能有多个采集地；
   *   - 每行后面的数字是该宿主 / 该「宿主 + 采集地」组合的叶节点数量。
   * 勾选变化后由 onFilterChange / showAllNodes 重新调用。
   */
  function buildLegend() {
    if (!legendBox) return;

    const groups = new Map(); // 宿主 -> { host, count, countries: Map<country, count> }
    Object.keys(state.metadata).forEach(function (name) {
      if (!leafVisible(name)) return;
      const entry = state.metadata[name] || {};
      const host = metaHost(entry);
      const country = metaCountry(entry);
      // 完全没有注释的节点（例如参考基因组）不进入图例
      if (!host && !country) return;

      const hostKey = host || "\u0000";
      let group = groups.get(hostKey);
      if (!group) {
        group = { host: host, count: 0, countries: new Map() };
        groups.set(hostKey, group);
      }
      group.count += 1;
      const countryKey = country || "\u0000";
      group.countries.set(countryKey, (group.countries.get(countryKey) || 0) + 1);
    });

    if (!groups.size) {
      legendBox.hidden = true;
      legendBox.innerHTML = "";
      return;
    }

    const orderedHosts = Array.from(groups.values()).sort(function (left, right) {
      return right.count - left.count || left.host.localeCompare(right.host);
    });

    let html = '<div class="lg-title">Legend · host → country</div>';

    orderedHosts.forEach(function (group) {
      const hostName = group.host || "No host";
      const dot = group.host
        ? '<span class="lg-dot" style="background:' + (state.hostColor[group.host] || "#999999") + '"></span>'
        : '<span class="lg-dot lg-dot-empty"></span>';
      html += '<div class="lg-group"><div class="lg-item lg-host">' + dot +
        '<span class="lg-label">' + escapeHtml(hostName) + '</span><span class="lg-count">' +
        group.count + "</span></div>";

      const orderedCountries = Array.from(group.countries.entries()).sort(function (left, right) {
        return right[1] - left[1] || left[0].localeCompare(right[0]);
      });
      // 只给前 SHAPE_LIMIT 个国家单独一行；其余国家合并成一行 Other，
      // 避免同一个形状在同一个宿主下反复出现（悬停可看具体国家名）
      const otherNames = [];
      let otherCount = 0;
      orderedCountries.forEach(function (pair) {
        const country = pair[0] === "\u0000" ? "" : pair[0];
        const count = pair[1];
        if (country && state.countryShape[country] === OTHER_SHAPE) {
          otherNames.push(country);
          otherCount += count;
          return;
        }
        const icon = country
          ? shapeIcon(state.countryShape[country], "#666666")
          : '<span class="lg-glyph lg-glyph-empty">–</span>';
        const label = country || "No country";
        html += '<div class="lg-item lg-country">' + icon +
          '<span class="lg-label' + (country ? "" : " lg-none") + '">' +
          escapeHtml(label) + '</span><span class="lg-count">' + count + "</span></div>";
      });
      if (otherCount) {
        html += '<div class="lg-item lg-country" title="' +
          escapeHtml(otherNames.join(", ")) + '">' +
          shapeIcon(OTHER_SHAPE, "#666666") +
          '<span class="lg-label">Other countries (' + otherNames.length + ')</span>' +
          '<span class="lg-count">' + otherCount + "</span></div>";
      }
      html += "</div>";
    });

    legendBox.innerHTML = html;
    legendBox.hidden = false;
  }

  // ----------------------------- 节点筛选（宿主 / 采集地） -----------------------------

  function isUserNode(name, meta) {
    return name === state.userSample || Boolean(meta && meta.isUser);
  }

  /**
   * 宿主是第一层筛选：宿主未被勾选的叶节点直接排除；
   * 没有宿主注释的节点（含参考基因组）不参与宿主筛选。
   */
  function hostPasses(name) {
    const meta = state.metadata[name] || null;
    if (isUserNode(name, meta)) return true;
    const host = metaHost(meta);
    return !host || Boolean(state.selectedHosts[host]);
  }

  /**
   * 当前筛选条件下某个叶节点是否保留：
   *   - 用户上传的样本始终保留；
   *   - 先过宿主（第一层）：宿主未勾选就隐藏；
   *   - 再过采集地：宿主范围内、采集地未勾选也隐藏；
   *   - 没有注释的节点（含参考基因组）不参与筛选。
   */
  function leafVisible(name) {
    const meta = state.metadata[name] || null;
    if (isUserNode(name, meta)) return true;
    if (!hostPasses(name)) return false;
    const country = metaCountry(meta);
    return !country || Boolean(state.selectedCountries[country]);
  }

  /**
   * 国家选项只列「当前宿主选择下实际会出现」的国家：
   * 宿主调整后，国家列表和勾选状态一起跟着重置。
   */
  function availableCountries() {
    const seen = {};
    Object.keys(state.metadata).forEach(function (name) {
      if (!hostPasses(name)) return;
      const country = metaCountry(state.metadata[name] || {});
      if (country) seen[country] = true;
    });
    return Object.keys(seen).sort();
  }

  /**
   * 默认勾选：全部宿主 / 全部采集地，进入页面先展示完整树。
   * 用户取消勾选即可缩小范围；用户样本始终保留（见 leafVisible）。
   */
  function defaultSelection() {
    const hosts = {};
    const countries = {};
    Object.keys(state.hostColor).forEach(function (host) { hosts[host] = true; });
    Object.keys(state.countryShape).forEach(function (country) { countries[country] = true; });
    return { hosts: hosts, countries: countries };
  }

  /**
   * 极简 Newick 解析：只保留 name / length / children，忽略方括号注释。
   * 目的只是「按叶名删节点」，不做拓扑校验，也不还原时保留原始引号写法
   * （序列化时由 escapeNewickLabel 统一补引号）。
   */
  function parseNewick(text) {
    const src = String(text || "");
    let index = 0;

    function skipIgnored() {
      while (index < src.length) {
        const char = src[index];
        if (char === "[") {
          const close = src.indexOf("]", index);
          index = close === -1 ? src.length : close + 1;
        } else if (/\s/.test(char)) {
          index += 1;
        } else {
          return;
        }
      }
    }

    function readName() {
      skipIgnored();
      if (index >= src.length) return "";
      const quote = src[index];
      if (quote === "'" || quote === '"') {
        index += 1;
        let out = "";
        while (index < src.length) {
          if (src[index] === quote) {
            if (src[index + 1] === quote) {   // '' / "" 表示转义的引号
              out += quote;
              index += 2;
              continue;
            }
            index += 1;
            return out;
          }
          out += src[index];
          index += 1;
        }
        return out;
      }
      let out = "";
      while (index < src.length && !/[\s(),:;\[]/.test(src[index])) {
        out += src[index];
        index += 1;
      }
      return out;
    }

    function readLength() {
      skipIgnored();
      if (src[index] !== ":") return "";
      index += 1;
      let out = "";
      while (index < src.length && !/[\s(),;\[\]]/.test(src[index])) {
        out += src[index];
        index += 1;
      }
      return out;
    }

    function readNode() {
      skipIgnored();
      const node = { name: "", length: "", children: [] };
      if (src[index] === "(") {
        index += 1;
        node.children.push(readNode());
        skipIgnored();
        while (src[index] === ",") {
          index += 1;
          node.children.push(readNode());
          skipIgnored();
        }
        if (src[index] === ")") index += 1;
        node.name = readName();
      } else {
        node.name = readName();
      }
      node.length = readLength();
      return node;
    }

    const root = readNode();
    return root && (root.name || root.children.length) ? root : null;
  }

  function serializeNode(node) {
    let out;
    if (node.children.length) {
      out = "(" + node.children.map(serializeNode).join(",") + ")";
      if (node.name) out += escapeNewickLabel(node.name);
    } else {
      out = escapeNewickLabel(node.name);
    }
    if (node.length) out += ":" + node.length;
    return out;
  }

  /**
   * 按 keep(name) 递归裁剪树：
   *   - 叶节点不保留则删除
   *   - 子树全被删掉则删除该内部节点
   *   - 只剩一个子节点时折叠当前节点，把分支长度累加到子节点，避免出现退化的单子节点
   */
  function pruneNode(node, keep) {
    if (!node.children.length) return keep(node.name) ? node : null;

    const children = [];
    node.children.forEach(function (child) {
      const pruned = pruneNode(child, keep);
      if (pruned) children.push(pruned);
    });

    if (!children.length) return null;
    if (children.length === 1) {
      const child = children[0];
      const parentLength = Number(node.length);
      const childLength = Number(child.length);
      if (isFinite(parentLength) && parentLength > 0) {
        child.length = String((isFinite(childLength) ? childLength : 0) + parentLength);
      }
      return child;
    }

    node.children = children;
    return node;
  }

  /** 完整 newick（state.newick）经过筛选后的结果；没有筛选时直接返回原串。 */
  function filteredNewick() {
    const newick = String(state.newick || "").trim();
    if (!newick) return "";

    const allHosts = Object.keys(state.hostColor).every(function (host) {
      return state.selectedHosts[host];
    });
    const allCountries = Object.keys(state.countryShape).every(function (country) {
      return state.selectedCountries[country];
    });
    if (allHosts && allCountries) return newick;

    try {
      const root = parseNewick(newick);
      if (!root) return newick;
      const pruned = pruneNode(root, leafVisible);
      return pruned ? serializeNode(pruned) + ";" : newick;
    } catch (error) {
      // 解析失败时退回完整树，筛选不应该让整棵树消失
      console.warn("[evotree] node filter failed:", error);
      return newick;
    }
  }

  /**
   * 按结果里的宿主/采集地生成筛选勾选项。
   * 宿主是第一层：Host 组顶部有 All（全选 / 取消全选）；
   * 国家列表只列当前宿主范围内的国家，宿主一变就整体重置。
   */
  /**
   * 重建筛选面板。
   * preserve = true：保留用户当前的勾选（改注释后调用），新出现的宿主/采集地默认勾上；
   * 默认情况（初次渲染、切页签）仍然是全部勾选。
   */
  function buildFilterPanel(preserve) {
    if (!filterPanel) return;

    const previousHosts = preserve ? state.selectedHosts : null;
    const previousCountries = preserve ? state.selectedCountries : null;

    if (preserve) {
      state.selectedHosts = keepSelection(previousHosts, Object.keys(state.hostColor));
    } else {
      state.selectedHosts = defaultSelection().hosts;
    }

    const hosts = Object.keys(state.hostColor).sort();
    if (!hosts.length && !Object.keys(state.countryShape).length) {
      filterPanel.hidden = true;
      state.viewNewick = state.newick;
      return;
    }

    filterHostsBlock.hidden = !hosts.length;
    filterHostsItems.innerHTML =
      '<label class="filter-item filter-all"><input type="checkbox" data-kind="host-all">' +
      "<span>All hosts</span></label>" +
      hosts.map(function (host) {
        return '<label class="filter-item"><input type="checkbox"' +
          (state.selectedHosts[host] ? " checked" : "") +
          ' data-kind="host" value="' +
          escapeHtml(host) + '"><span class="lg-dot" style="background:' + state.hostColor[host] +
          '"></span>' + escapeHtml(host) + "</label>";
      }).join("");

    rebuildCountryItems(!preserve, previousCountries);
    syncHostAllState();

    filterPanel.hidden = false;
    state.viewNewick = filteredNewick();
  }

  /**
   * 勾选继承：删掉的键丢弃，保留下来的沿用原勾选状态；
   * 新出现的键默认勾上（除非用户此前把所有项都取消勾选了）。
   */
  function keepSelection(previous, keys) {
    const next = {};
    if (!previous) {
      keys.forEach(function (key) { next[key] = true; });
      return next;
    }
    const anySelected = Object.keys(previous).some(function (key) { return Boolean(previous[key]); });
    keys.forEach(function (key) {
      next[key] = Object.prototype.hasOwnProperty.call(previous, key) ? Boolean(previous[key]) : anySelected;
    });
    return next;
  }

  /**
   * 重建国家勾选项。
   * reset = true：勾选状态重置为「全部勾选」（宿主调整后固定走这条）；
   * reset = false：保留仍在列表里的勾选状态（previous 为改注释前的快照）。
   */
  function rebuildCountryItems(reset, previous) {
    const countries = availableCountries();

    if (reset) {
      state.selectedCountries = {};
      countries.forEach(function (country) { state.selectedCountries[country] = true; });
    } else {
      state.selectedCountries = keepSelection(previous || state.selectedCountries, countries);
    }

    filterCountriesBlock.hidden = !countries.length;
    filterCountriesItems.innerHTML = countries.map(function (country) {
      return '<label class="filter-item"><input type="checkbox"' +
        (state.selectedCountries[country] ? " checked" : "") +
        ' data-kind="country" value="' +
        escapeHtml(country) + '"><span class="lg-glyph">' +
        shapeGlyph(state.countryShape[country]) + "</span>" + escapeHtml(country) + "</label>";
    }).join("");
  }

  /** Host 组的 All 与具体宿主保持同步：全选 = 勾上，选了一部分 = 半选，全不选 = 空。 */
  function syncHostAllState() {
    const allBox = filterHostsItems
      ? filterHostsItems.querySelector('input[data-kind="host-all"]')
      : null;
    if (!allBox) return;
    const hosts = Object.keys(state.hostColor);
    const chosen = hosts.filter(function (host) {
      return Boolean(state.selectedHosts[host]);
    }).length;
    allBox.checked = hosts.length > 0 && chosen === hosts.length;
    allBox.indeterminate = chosen > 0 && chosen < hosts.length;
  }

  // ----------------------------- 注释编辑 -----------------------------
  // 建树完成后允许修正 upload 时的 Host / Country；保存到后端后重绘图例、筛选与样本表。

  function activeSpeciesName() {
    return String((state.activeTree && state.activeTree.species) || "");
  }

  /** 面板里"已保存"的快照，用于判断脏行（key = 叶名）。 */
  function snapshotAnnotations() {
    const snapshot = {};
    Object.keys(state.metadata || {}).forEach(function (leaf) {
      const meta = state.metadata[leaf];
      if (!meta || isReferenceMeta(meta)) return;
      snapshot[leaf] = { host: metaHost(meta), country: metaCountry(meta) };
    });
    return snapshot;
  }

  /** 可编辑的叶：排除参考基因组本身。 */
  /**
   * 可编辑的叶：只有用户自己上传的样本。
   * 库里的参考/背景基因组（isUser=false）与参考序列叶一律只读，避免改到数据库里的注释。
   */
  function editableLeaves() {
    return Object.keys(state.metadata || {})
      .filter(function (leaf) {
        const meta = state.metadata[leaf];
        if (!meta || isReferenceMeta(meta)) return false;
        return isUserNode(leaf, meta);
      })
      .sort(function (a, b) {
        return String(metaLabel(state.metadata[a]) || a)
          .localeCompare(String(metaLabel(state.metadata[b]) || b), undefined, { sensitivity: "base" });
      });
  }

  function buildAnnotationPanel() {
    if (!annotationPanel) return;

    const leaves = editableLeaves();
    if (!leaves.length) {
      annotationPanel.hidden = true;
      return;
    }

    // 全部用普通文本框：宿主与采集地都可以自由输入，不做下拉（下拉会漏掉用户自己的写法）
    annotationList.innerHTML = leaves.map(function (leaf) {
      const meta = state.metadata[leaf] || {};
      const name = metaLabel(meta) || leaf;
      return '<div class="anno-row" data-leaf="' + escapeHtml(leaf) + '">' +
        '<div class="anno-head"><span class="anno-name">' + escapeHtml(name) +
        '</span><span class="anno-flag" hidden>edited</span></div>' +
        '<div class="anno-fields">' +
        '<label class="anno-field"><span>Host</span>' +
        '<input type="text" data-field="host" maxlength="64" placeholder="e.g. Human" autocomplete="off" spellcheck="false" value="' +
        escapeHtml(metaHost(meta)) + '"></label>' +
        '<label class="anno-field"><span>Country</span>' +
        '<input type="text" data-field="country" maxlength="80" placeholder="e.g. China" autocomplete="off" spellcheck="false" value="' +
        escapeHtml(metaCountry(meta)) + '"></label>' +
        "</div></div>";
    }).join("");

    state.savedAnnotations = snapshotAnnotations();
    annotationPanel.hidden = false;
    // 重新打开页面时，提示这个物种有几条注释是保存过的覆盖（否则用户只会看到值变了）
    const savedCount = state.overrideCounts[activeSpeciesName()] || 0;
    setAnnotationStatus(
      savedCount
        ? savedCount + " sample" + (savedCount === 1 ? "" : "s") + " changed after upload."
        : "",
      ""
    );
    syncAnnotationUI();
  }

  function setAnnotationStatus(message, kind) {
    if (!annotationStatus) return;
    annotationStatus.textContent = message || "";
    annotationStatus.className = "anno-status" + (kind ? " is-" + kind : "");
    annotationStatus.hidden = !message;
  }

  /** 收集改动行：返回 {leaf: {host, country}}，空对象表示没有改动。 */
  function collectAnnotationChanges() {
    const changes = {};
    if (!annotationList) return changes;
    Array.prototype.forEach.call(annotationList.querySelectorAll(".anno-row"), function (row) {
      const leaf = row.getAttribute("data-leaf");
      if (!leaf) return;
      const saved = state.savedAnnotations[leaf] || { host: "", country: "" };
      const hostInput = row.querySelector('[data-field="host"]');
      const countryInput = row.querySelector('[data-field="country"]');
      const host = hostInput ? hostInput.value.trim() : "";
      const country = countryInput ? countryInput.value.trim() : "";
      if (host !== saved.host || country !== saved.country) {
        changes[leaf] = { host: host, country: country };
      }
    });
    return changes;
  }

  /** 根据脏行 / 已保存覆盖，刷新行高亮与按钮状态。 */
  function syncAnnotationUI() {
    const changes = collectAnnotationChanges();
    const dirty = Object.keys(changes).length > 0;
    const overridden = (state.overrideCounts[activeSpeciesName()] || 0) > 0;

    if (annotationList) {
      Array.prototype.forEach.call(annotationList.querySelectorAll(".anno-row"), function (row) {
        const leaf = row.getAttribute("data-leaf");
        const changed = Boolean(changes[leaf]);
        row.classList.toggle("anno-row--changed", changed);
        const flag = row.querySelector(".anno-flag");
        if (flag) flag.hidden = !changed;
      });
    }
    if (annotationApply) annotationApply.disabled = !dirty;
    if (annotationReset) annotationReset.disabled = !(dirty || overridden);
  }

  /**
   * 保存成功后的重绘链：换掉 metadata → 重算颜色/形状 → 重建筛选（保留勾选）→ 图例
   * → 节点样式 → 重绘树（保留缩放平移）→ 面板/样本表/详情。
   */
  function applyAnnotationMetadata(metadata, overrides) {
    if (!metadata || typeof metadata !== "object") return;
    state.metadata = metadata;
    if (state.activeTree) state.activeTree.metadata = metadata;
    if (overrides && typeof overrides === "object") state.overrideCounts = overrides;

    buildSymbolMaps();
    buildFilterPanel(true);
    buildLegend();
    buildAnnotationPanel();
    attachMetadata();
    renderTree({ keepView: true });
    renderSampleSummary(state.activeTree);
    refreshNodeDetail();
  }

  function submitAnnotations() {
    const changes = collectAnnotationChanges();
    if (!Object.keys(changes).length) return;
    const species = activeSpeciesName();
    if (!species || !state.jobId) return;

    if (annotationApply) annotationApply.disabled = true;
    setAnnotationStatus("Saving…", "");

    fetch(API + "jobs/" + encodeURIComponent(state.jobId) + "/annotations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ species: species, updates: changes })
    })
      .then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (body) {
          if (!response.ok) {
            throw new Error(body && body.error ? body.error : "HTTP " + response.status);
          }
          return body;
        });
      })
      .then(function (body) {
        applyAnnotationMetadata(body.metadata || {}, body.overrides);
        setAnnotationStatus("Saved. Legend, filters and exports updated.", "ok");
        syncAnnotationUI();
      })
      .catch(function (error) {
        setAnnotationStatus("Could not save: " + (error && error.message ? error.message : error), "error");
        syncAnnotationUI();
      });
  }

  function resetAnnotations() {
    const species = activeSpeciesName();
    if (!species || !state.jobId) return;

    if (annotationReset) annotationReset.disabled = true;
    setAnnotationStatus("Restoring…", "");

    fetch(API + "jobs/" + encodeURIComponent(state.jobId) + "/annotations?species=" + encodeURIComponent(species), {
      method: "DELETE"
    })
      .then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (body) {
          if (!response.ok) {
            throw new Error(body && body.error ? body.error : "HTTP " + response.status);
          }
          return body;
        });
      })
      .then(function (body) {
        applyAnnotationMetadata(body.metadata || {}, body.overrides);
        setAnnotationStatus("Restored the annotations from the upload.", "ok");
        syncAnnotationUI();
      })
      .catch(function (error) {
        setAnnotationStatus("Could not restore: " + (error && error.message ? error.message : error), "error");
        syncAnnotationUI();
      });
  }

  /** Node details 的 Edit：滚到对应行并聚焦 Host 输入框。 */
  function focusAnnotationRow(leaf) {
    if (!annotationList || !leaf) return;
    const row = annotationList.querySelector('.anno-row[data-leaf="' + String(leaf).replace(/"/g, '\\"') + '"]');
    if (!row) return;
    if (annotationPanel) annotationPanel.hidden = false;
    row.classList.add("anno-row--focus");
    if (row.scrollIntoView) row.scrollIntoView({ block: "nearest" });
    const input = row.querySelector('[data-field="host"]');
    if (input) input.focus();
    window.setTimeout(function () { row.classList.remove("anno-row--focus"); }, 1600);
  }

  /** 注释变了以后，Node details 里的 Host/Country 也要刷新（节点对象已重建）。 */
  function refreshNodeDetail() {
    const datum = state.selectedDatum;
    const leaf = datum ? nodeName(datum) : "";
    if (!leaf || !state.metadata[leaf]) {
      nodeDetail.className = "muted";
      nodeDetail.textContent = "";
      return;
    }
    // 传一个只带叶名与分支长度的替身节点：meta 由 showNodeDetail 从 state.metadata 重新读
    showNodeDetail({ name: leaf, attribute: datum.attribute });
  }

  function refreshTree() {
    state.viewNewick = filteredNewick();
    buildLegend();
    renderTree();
  }

  function onFilterChange(event) {
    const input = event.target;
    if (!input || input.tagName !== "INPUT" || !state.newick) return;

    const kind = input.getAttribute("data-kind");

    if (kind === "host-all") {
      // All：一次勾选全部宿主；已经全选时再点一次 = 全部取消
      const hosts = Object.keys(state.hostColor);
      const allChosen = hosts.every(function (host) {
        return Boolean(state.selectedHosts[host]);
      });
      state.selectedHosts = {};
      if (!allChosen) hosts.forEach(function (host) { state.selectedHosts[host] = true; });
      Array.prototype.forEach.call(
        filterHostsItems.querySelectorAll('input[data-kind="host"]'),
        function (box) { box.checked = !allChosen; }
      );
      syncHostAllState();
      rebuildCountryItems(true);   // 宿主变了：国家全部重置
      refreshTree();
      return;
    }

    if (kind === "host") {
      if (input.checked) state.selectedHosts[input.value] = true;
      else delete state.selectedHosts[input.value];
      syncHostAllState();
      rebuildCountryItems(true);   // 宿主变了：国家全部重置
      refreshTree();
      return;
    }

    if (kind === "country") {
      if (input.checked) state.selectedCountries[input.value] = true;
      else delete state.selectedCountries[input.value];
      refreshTree();
    }
  }

  function showAllNodes() {
    if (!state.newick) return;
    state.selectedHosts = {};
    Object.keys(state.hostColor).forEach(function (host) { state.selectedHosts[host] = true; });
    if (filterPanel) {
      Array.prototype.forEach.call(
        filterPanel.querySelectorAll('input[data-kind="host"]'),
        function (input) { input.checked = true; }
      );
    }
    syncHostAllState();
    rebuildCountryItems(true);
    state.viewNewick = state.newick;
    buildLegend();
    renderTree();
  }

  if (filterPanel) filterPanel.addEventListener("change", onFilterChange);
  if (filterAllBtn) filterAllBtn.addEventListener("click", showAllNodes);

  function attachMetadata(tree) {
    const apply = function (node) {
      const name = nodeName(node);
      if (name && state.metadata[name]) node.meta = state.metadata[name];
    };
    try {
      if (tree && typeof tree.traverse_and_compute === "function") {
        tree.traverse_and_compute(apply);
      } else if (tree && typeof tree.get_nodes === "function") {
        tree.get_nodes().forEach(apply);
      }
    } catch (error) {
      // 挂 metadata 失败不影响树本身展示
      console.warn("Failed to attach metadata", error);
    }
  }

  /**
   * phylotree 的滚轮缩放/拖拽平移写在 g.phylotree-container 的 transform 上
   *（类名来自 phylotree 内部的 css_classes，不是 tree-container）。
   * 重排前记下来，重排后原样写回，工具栏调参时视角就不会跳回初始位置。
   */
  function captureViewTransform() {
    if (!state.svgEl) return "";
    const group = state.svgEl.querySelector("g.phylotree-container");
    return group ? (group.getAttribute("transform") || "") : "";
  }

  function applyViewTransform(transform) {
    if (!state.svgEl || !transform) return;
    const group = state.svgEl.querySelector("g.phylotree-container");
    if (group) group.setAttribute("transform", transform);
  }

  function renderTree(options) {
    if (!state.newick) return;

    // 工具栏上的操作（字号 / 间距 / 布局）保留当前缩放与平移；筛选、切物种、Reset 仍从初始视角开始
    const viewTransform = options && options.keepView ? captureViewTransform() : "";

    // 按筛选条件裁剪后的 newick；没有筛选时就是完整树
    const newick = state.viewNewick || state.newick;

    if (!depsReady()) {
      treeContainer.innerHTML = '<div class="tree-placeholder">Tree component failed to load (d3 v3 / phylotree CDN unavailable).</div>';
      showError(treeError, "Dependencies failed to load: check that the d3 v3, underscore and phylotree 0.1.10 CDNs are reachable");
      return;
    }

    const boxStyle = window.getComputedStyle(treeContainer);
    const padX = (parseFloat(boxStyle.paddingLeft) || 0) + (parseFloat(boxStyle.paddingRight) || 0);
    const padTop = parseFloat(boxStyle.paddingTop) || 0;
    const padBottom = parseFloat(boxStyle.paddingBottom) || 0;
    const padY = padTop + padBottom;

    const width = Math.max(treeContainer.clientWidth - padX, 400);
    const height = Math.max(treeContainer.clientHeight - padY, 300);

    // 给右侧叶标签留出空间：phylotree 的 fit-to-size 会把树画满整个宽度，
    // 长标签（如 Reference (GCF_...)）会超出 SVG 被裁掉。
    let longestLabel = 20;
    Object.keys(state.metadata || {}).forEach(function (name) {
      const entry = state.metadata[name] || {};
      const label = entry.label || name;
      longestLabel = Math.max(longestLabel, String(label).length);
    });
    const labelReserve = Math.min(
      420,
      Math.max(90, Math.round(longestLabel * state.labelFont * 0.58))
    );

    // Spread：整体放大画布。环形图靠增大半径拉开叶间距，矩形图靠增大高度拉开行距；
    // 超出容器时容器本身是 overflow:auto，会出现滚动条。
    const spread = state.spread > 0 ? state.spread : 1;
    const svgWidth = Math.round(width * spread);
    const svgHeight = Math.round(height * spread);

    // 缓存 newick 重绘，必须清空容器，否则会叠加多个 svg
    treeContainer.innerHTML = "";
    state.tree = null;
    state.svgEl = null;

    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("id", "tree-svg");
    svg.setAttribute("width", String(svgWidth));
    svg.setAttribute("height", String(svgHeight));
    svg.setAttribute("xmlns", SVG_NS);
    treeContainer.appendChild(svg);

    let tree;
    try {
      // 注意：把容器传给布局对象，phylotree 会在容器上注册“点击空白处”的处理
      tree = d3.layout.phylotree(treeContainer);
      tree.svg(d3.select(svg));
      tree.options({
        "left-right-spacing": "fit-to-size",
        "top-bottom-spacing": "fit-to-size",
        "show-scale": false,
        "internal-names": false,
        "selectable": false,     // 关闭内置选中/右键菜单，点击行为由我们接管
        "collapsible": false,
        "show-menu": false,
        "is-radial": state.radial,
        "zoom": true,            // 允许滚轮缩放 / 拖拽平移
        "brush": false,          // 关掉框选，避免与 zoom / 点击冲突
        "transitions": false     // 立即渲染，便于导出与截图
      });
      tree.size([svgHeight, Math.max(svgWidth - TREE_LABEL_GAP - labelReserve, 300)]);
      // 字号：phylotree 会按这个值算标签预留宽度，并留出 TREE_LABEL_GAP 的间距余量
      tree.font_size(state.labelFont);
      tree.style_nodes(styleTreeNodes);
      tree(newick);
    } catch (error) {
      console.error(error);
      treeContainer.innerHTML = '<div class="tree-placeholder">Tree rendering failed: ' +
        escapeHtml(error && error.message ? error.message : String(error)) + "</div>";
      showError(treeError, "Tree rendering failed: " + (error && error.message ? error.message : error));
      return;
    }

    attachMetadata(tree);

    try {
      tree.radial(state.radial);
      tree.layout();
    } catch (error) {
      console.error(error);
      treeContainer.innerHTML = '<div class="tree-placeholder">Tree layout failed: ' +
        escapeHtml(error && error.message ? error.message : String(error)) + "</div>";
      showError(treeError, "Tree layout failed: " + (error && error.message ? error.message : error));
      return;
    }

    state.tree = tree;
    state.svgEl = svg;

    // phylotree 的 fit-to-size 会把 SVG 宽度改成 tree.size() 的布局宽度；
    // 这里恢复成完整画布宽度，让右侧 labelReserve 预留的空间真正可用，
    // 否则 Reference (GCF_...) 之类的长标签会被 SVG 视口裁掉。
    svg.setAttribute("width", String(svgWidth));
    svg.setAttribute("height", String(svgHeight));
    svg.style.overflow = "visible";

    applyViewTransform(viewTransform);   // 保留用户刚才的缩放/平移

    applyBranchWidth();     // 树枝粗细：每次重绘后按滑杆值重新应用

    // 放大后内容超出容器：把滚动位置居中，避免一上来看到大片空白
    if (spread > 1) {
      treeContainer.scrollLeft = Math.max(0, Math.round((svgWidth - treeContainer.clientWidth) / 2));
      treeContainer.scrollTop = Math.max(0, Math.round((svgHeight - treeContainer.clientHeight) / 2));
    }

    bindTreeEvents();
    highlightUserSample();
    restyleAllNodes();   // 布局定型后再刷一遍：颜色=宿主，形状=采集地

    const nodeCount = svg.querySelectorAll("text").length;
    console.info("[evotree] tree rendered: newick length=" + newick.length + ", node labels=" + nodeCount);

    if (!svg.querySelector("text") && !svg.querySelector("circle")) {
      showError(
        treeError,
        "No nodes after rendering (newick length " + newick.length +
        "); check the newick returned by /jobs/<job_id>/result"
      );
    }
  }

  function bindTreeEvents() {
    if (!state.svgEl || typeof d3 === "undefined") return;

    // phylotree 0.1.x 没有节点点击回调，直接绑到节点组：
    // 叶节点是 g.node，内部节点是 g.internal-node，折叠后变成 g.collapsed-node。
    // 内部节点 = 折叠 / 展开该分支，叶节点 = 显示 Node details。
    const svg = d3.select(state.svgEl);
    const nodes = svg.selectAll("g.node, g.internal-node, g.collapsed-node");
    nodes.each(function (datum) {
      if (!datum || !datum.children || !datum.children.length) return;
      const group = d3.select(this);
      // 内部节点本身的圆点很小，补一个透明命中圈，方便点到“分支点”
      if (!group.select("circle.node-hit").size()) {
        group.append("circle")
          .attr("class", "node-hit")
          .attr("r", 7)
          .style("fill", "transparent")
          .style("cursor", "pointer");
      }
    });
    nodes.on("click", function (datum) {
      if (d3.event) d3.event.stopPropagation();
      state.selectedDatum = datum;
      if (datum && datum.children && datum.children.length) toggleCollapse(datum);
      else showNodeDetail(datum);
    });
  }

  function highlightUserSample() {
    if (!state.svgEl || typeof d3 === "undefined") return;

    // 兜底：即使 style_nodes 没被调用到，也把用户样本改写成样本名并加粗
    // （批量上传时会有多个 isUser 节点，这里逐个处理）
    const svg = d3.select(state.svgEl);
    svg.selectAll("text").each(function (datum) {
      const name = nodeName(datum) || (this.textContent || "").trim();
      if (!name) return;
      const meta = state.metadata[name] || null;
      const isUser = Boolean(meta && meta.isUser) || name === state.userSample;
      if (!isUser) return;
      const label = metaLabel(meta) || DEFAULT_SAMPLE_NAME;
      d3.select(this).text(label).style("fill", null).style("font-weight", "bold");
    });
  }

  /** 从叶名里提取组装号（GCA_000167415.1 / GCF_...），用于 Node details 的跳转按钮。 */
  function accessionFromName(name) {
    const match = String(name || "").trim().match(/^(GC[AF]_\d+(?:\.\d+)?)/i);
    return match ? match[1] : "";
  }

  /** 当前这棵树里的第一个用户样本；没有上传样本时返回 null（不显示比较按钮）。 */
  function firstUserSample(tree) {
    const items = Array.isArray(tree && tree.user_samples) ? tree.user_samples : [];
    for (let index = 0; index < items.length; index += 1) {
      const item = items[index];
      if (item && item.id) return item;
    }
    if (tree && tree.user_sample) return { id: tree.user_sample, label: tree.user_sample };
    return null;
  }

  function showNodeDetail(node) {
    const name = nodeName(node);
    const meta = nodeMeta(node);
    const isUser = Boolean(meta && meta.isUser) || name === state.userSample;
    const isLeaf = !node || !node.children || node.children.length === 0;
    // 参考叶的判定加一层兜底：后端没打 isReference 时，按叶名 / accession 识别
    const isRefNode = isReferenceMeta(meta) ||
      /^(reference|ref|reference_genome)$/i.test(String(name || "")) ||
      Boolean(state.refAccession && String(name || "").toLowerCase() === state.refAccession.toLowerCase());

    // 用户样本展示自定义样本名，参考基因组叶展示 "Reference"，其余参考样本展示 accession（叶名）
    let displayName;
    if (isUser) {
      displayName = metaLabel(meta) || DEFAULT_SAMPLE_NAME;
    } else if (isRefNode) {
      displayName = "Reference";
    } else {
      displayName = name;
    }

    // 组装号：优先用注释里的 accession；历史样本的叶名本身就是 GCA/GCF 号，
    // 参考叶则退回本次任务的 ref_accession。三种来源都拿不到时不显示按钮。
    const accession = (meta && meta.accession)
      ? String(meta.accession).trim()
      : (accessionFromName(name) || (isRefNode ? String(state.refAccession || "").trim() : ""));

    const rows = [];
    const nameIsAccession = Boolean(accession) &&
      String(displayName || "").trim().toLowerCase() === accession.toLowerCase();
    // 叶名就是组装号时，按钮直接跟在 Name 后面，避免再重复一行 Accession
    rows.push([
      "Name",
      displayName || "(unnamed node)",
      nameIsAccession ? accessionLinks(accession) : "",
    ]);
    if (accession && !nameIsAccession) {
      rows.push(["Accession", accession, accessionLinks(accession)]);
    }

    // 只展示注释字段：采集地 / 宿主
    const country = metaCountry(meta);
    const host = metaHost(meta);
    if (country) rows.push(["Country", country]);
    if (host) rows.push(["Host", host]);

    if (node && node.attribute !== undefined && node.attribute !== null && String(node.attribute) !== "") {
      rows.push(["Branch length", String(node.attribute)]);
    }

    if (!isLeaf) {
      rows.push(["Node type", "internal node"]);
      if (name && name !== "root") rows.push(["Internal label", name]);
      rows.push(["Children", String(node.children.length)]);
    } else if (!country && !host) {
      rows.push(["Annotation", "no annotation for this leaf"]);
    }

    nodeDetail.className = "";
    nodeDetail.innerHTML = "<table>" + rows.map(function (row) {
      // 第三项是可选的 HTML 片段（如 accession 的外链），第一二项始终转义
      const value = row[2] ? escapeHtml(row[1]) + " " + row[2] : escapeHtml(row[1]);
      return "<tr><td>" + escapeHtml(row[0]) + "</td><td>" + value + "</td></tr>";
    }).join("") + "</table>";

    // 叶节点、用户上传样本且带注释：从这里可以直接跳到侧栏的注释行修改
    // 库内参考/背景基因组（isUser = false）不提供入口，与侧栏 §04 只列用户样本保持一致
    if (isLeaf && isUser && name && state.metadata[name]) {
      const editActions = document.createElement("p");
      editActions.className = "detail-actions";
      const editButton = document.createElement("button");
      editButton.type = "button";
      editButton.textContent = "Edit annotation";
      editButton.addEventListener("click", function () { focusAnnotationRow(name); });
      editActions.appendChild(editButton);
      nodeDetail.appendChild(editActions);
    }

    // 历史叶：可以拿它和用户样本做同参考的变异比较（报告页里的 IGV 对照）
    const compareSample = (isLeaf && !isUser && !isRefNode && accession)
      ? firstUserSample(state.activeTree)
      : null;
    if (compareSample) {
      const actions = document.createElement("p");
      actions.className = "detail-actions";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "compare-btn";
      button.textContent = "Compare variants";
      button.addEventListener("click", function () {
        const params = new URLSearchParams({
          job: state.jobId,
          species: String(state.activeTree && state.activeTree.species || ""),
          sample: String(compareSample.id || ""),
          compare: accession
        });
        window.open(REPORT_PAGE + "?" + params.toString(), "_blank", "noopener");
      });
      actions.appendChild(button);
      nodeDetail.appendChild(actions);
    }
  }

  /** Node details 里的 accession：本库详情页 + NCBI Genomes 两个按钮。 */
  function accessionLinks(accession) {
    const encoded = encodeURIComponent(accession);
    return '<span class="meta-actions">' +
      '<a class="meta-btn" href="' + LSMICRO_ACCESSION_URL + encoded + '" target="_blank" rel="noopener">LSmicro</a>' +
      '<a class="meta-btn" href="' + NCBI_GENOME_URL + encoded + '/" target="_blank" rel="noopener">NCBI</a>' +
      "</span>";
  }

  // ----------------------------- 折叠 / 布局 / 重置 -----------------------------
  /** 内部节点点击：折叠或展开该分支；phylotree 0.1.x 自带 toggle_collapse。 */
  function toggleCollapse(node) {
    if (!state.tree || !node || !node.children || !node.children.length) return;
    try {
      state.tree.toggle_collapse(node);
      state.tree.update();
      restyleAllNodes();
      bindTreeEvents();
    } catch (error) {
      console.warn("[evotree] collapse failed:", error);
    }
  }

  function toggleLayout() {
    if (!state.newick) return;
    state.radial = !state.radial;
    layoutBtn.textContent = "Layout (current: " + (state.radial ? "radial" : "rectangular") + ")";
    renderTree({ keepView: true });
  }

  function resetView() {
    if (!state.newick) return;
    // 旧版 phylotree 的容器 g 自带 padding/布局所需的 transform，
    // 直接清空 transform 会破坏节点定位；用缓存 newick 重绘等价且更稳。
    renderTree();
    treeContainer.scrollLeft = 0;
    treeContainer.scrollTop = 0;
  }

  if (speciesTabs) {
    speciesTabs.addEventListener("click", function (event) {
      const button = event.target.closest
        ? event.target.closest("button[data-tree-index]")
        : null;
      if (!button) return;
      const index = Number(button.getAttribute("data-tree-index"));
      if (!isNaN(index) && index !== state.activeIndex) activateTree(index);
    });
  }

  layoutBtn.addEventListener("click", toggleLayout);
  resetBtn.addEventListener("click", resetView);

  // ----------------------------- 显示大小（文字 / 节点 / 树枝） -----------------------------
  /** 节点标记大小只影响标记本身，直接重刷样式即可，不必重排整棵树。 */
  function applyNodeScale() {
    if (!state.svgEl) return;
    restyleAllNodes();
  }

  /**
   * 树枝粗细：phylotree 没暴露 API，直接改写 .branch 的 stroke-width。
   * 设成内联样式，导出 SVG 时会一起带走。
   */
  function applyBranchWidth() {
    if (!state.svgEl || typeof d3 === "undefined") return;
    const width = state.branchWidth > 0 ? state.branchWidth : 1;
    const svg = d3.select(state.svgEl);
    let branches = svg.selectAll("path.branch");
    if (branches.empty()) {
      // 兜底：不同版本的 phylotree 不一定给树枝加 .branch 类
      branches = svg.selectAll("path").filter(function () {
        return !d3.select(this).classed("node-marker");
      });
    }
    branches.style("stroke-width", width);
  }

  /** 字号会改变 phylotree 的标签预留宽度，必须重排；拖动滑杆时做节流避免反复重绘。 */
  function scheduleRender() {
    if (state.styleTimer) window.clearTimeout(state.styleTimer);
    state.styleTimer = window.setTimeout(function () {
      state.styleTimer = null;
      renderTree({ keepView: true });
    }, 150);
  }

  function onLabelSizeChange() {
    const value = Number(labelSizeInput.value);
    state.labelFont = isFinite(value) && value > 0 ? value : 15;
    labelSizeValue.textContent = String(state.labelFont);
    scheduleRender();
  }

  function onNodeSizeChange() {
    const value = Number(nodeSizeInput.value);
    const percent = isFinite(value) && value > 0 ? value : 100;
    state.nodeScale = percent / 100;
    nodeSizeValue.textContent = percent + "%";
    applyNodeScale();
  }

  function onBranchSizeChange() {
    const value = Number(branchSizeInput.value);
    state.branchWidth = isFinite(value) && value > 0 ? value : 2;
    branchSizeValue.textContent = String(state.branchWidth);
    applyBranchWidth();
  }

  /** Spread 改的是布局尺寸，必须整棵重排；与字号共用同一套节流。 */
  function onSpreadChange() {
    const value = Number(spreadInput.value);
    const percent = isFinite(value) && value > 0 ? value : 100;
    state.spread = percent / 100;
    spreadValue.textContent = percent + "%";
    scheduleRender();
  }

  if (labelSizeInput) {
    labelSizeInput.value = String(state.labelFont);
    if (labelSizeValue) labelSizeValue.textContent = String(state.labelFont);
    labelSizeInput.addEventListener("input", onLabelSizeChange);
  }
  if (nodeSizeInput) {
    nodeSizeInput.value = String(Math.round(state.nodeScale * 100));
    if (nodeSizeValue) nodeSizeValue.textContent = Math.round(state.nodeScale * 100) + "%";
    nodeSizeInput.addEventListener("input", onNodeSizeChange);
  }
  if (branchSizeInput) {
    branchSizeInput.value = String(state.branchWidth);
    if (branchSizeValue) branchSizeValue.textContent = String(state.branchWidth);
    branchSizeInput.addEventListener("input", onBranchSizeChange);
  }
  if (spreadInput) {
    spreadInput.value = String(Math.round(state.spread * 100));
    if (spreadValue) spreadValue.textContent = Math.round(state.spread * 100) + "%";
    spreadInput.addEventListener("input", onSpreadChange);
  }

  // ----------------------------- 导出 -----------------------------
  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
  }

  function downloadSvg() {
    const svgElement = state.svgEl || document.querySelector("#tree-container svg");
    if (!svgElement) return;   // 还没有树：直接忽略

    try {
      const clone = svgElement.cloneNode(true);
      clone.setAttribute("xmlns", SVG_NS);

      // 内联基础样式，保证导出的 svg 单独打开也清晰
      const styleElement = document.createElementNS(SVG_NS, "style");
      styleElement.textContent =
        "text{font-family:Arial,Helvetica,sans-serif;font-size:12px;fill:#333;} " +
        ".branch{fill:none;stroke:#999;stroke-width:2;} " +
        ".node circle,.internal-node circle{fill:#ccc;stroke:#333;stroke-width:.5;}";
      clone.insertBefore(styleElement, clone.firstChild);

      const xml = new XMLSerializer().serializeToString(clone);
      const blob = new Blob(
        ['<?xml version="1.0" encoding="UTF-8"?>\n' + xml],
        { type: "image/svg+xml;charset=utf-8" }
      );
      downloadBlob(blob, "tree.svg");
    } catch (error) {
      console.warn("[evotree] SVG export failed:", error);
    }
  }

  /** Newick 叶标签含特殊字符时要用单引号包裹，并把单引号写成两个单引号。 */
  function escapeNewickLabel(label) {
    const text = String(label || "").replace(/\s+/g, " ").trim();
    if (!text) return "";
    if (/^[A-Za-z0-9_.\-]+$/.test(text)) return text;
    return "'" + text.replace(/'/g, "''") + "'";
  }

  /**
   * 导出时把用户样本的叶名（USER_SAMPLE）换成用户填写的样本名。
   * 只改导出用的字符串：state.newick / state.viewNewick 与 state.metadata
   * 都仍按原始叶名匹配，树上显示不受影响。
   */
  function renameNewickLeaf(newick, oldName, newLabel) {
    const text = String(newick || "");
    const old = String(oldName || "").trim();
    const label = escapeNewickLabel(newLabel);
    if (!text || !old || !label) return text;

    const escaped = old.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    // 叶名只出现在 "("、"," 之后，且后面紧跟 ":"、")"、"," 或 ";"
    const pattern = new RegExp(
      "(^|[\\s,(])('" + escaped + "'|\"" + escaped + "\"|" + escaped + ")\\s*(?=[:),;])",
      "g"
    );
    return text.replace(pattern, function (match, prefix) { return prefix + label; });
  }

  function downloadNewick() {
    if (!state.newick) return;   // 还没有树：直接忽略
    try {
      // 导出当前视图（筛选后的树）；完全删除筛选后就是完整树
      const source = state.viewNewick || state.newick;
      // 批量上传可能有多个用户样本：逐个把 USER_01/USER_02… 换成各自的展示名
      let newick = source;
      Object.keys(state.metadata).forEach(function (name) {
        const meta = state.metadata[name];
        if (!meta || !meta.isUser) return;
        const label = metaLabel(meta) || name;
        newick = renameNewickLeaf(newick, name, label);
      });
      const blob = new Blob([newick], { type: "text/plain;charset=utf-8" });
      downloadBlob(blob, "tree.nwk");
    } catch (error) {
      console.warn("[evotree] Newick export failed:", error);
    }
  }

  // 注释面板：输入即刷新按钮状态，Apply 提交改动，Reset 恢复上传时的值
  if (annotationList) {
    annotationList.addEventListener("input", function (event) {
      if (!event.target || event.target.tagName !== "INPUT") return;
      setAnnotationStatus("", "");
      syncAnnotationUI();
    });
    annotationList.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && event.target && event.target.tagName === "INPUT") {
        event.preventDefault();
        submitAnnotations();
      }
    });
  }
  if (annotationApply) annotationApply.addEventListener("click", submitAnnotations);
  if (annotationReset) annotationReset.addEventListener("click", resetAnnotations);

  svgBtn.addEventListener("click", downloadSvg);
  nwkBtn.addEventListener("click", downloadNewick);

  // 可视化报告：同一任务号的变异浏览页（新标签打开，方便和树对照）
  if (reportBtn) {
    reportBtn.addEventListener("click", function () {
      if (!state.jobId) return;
      const url = REPORT_PAGE + "?job=" + encodeURIComponent(state.jobId);
      window.open(url, "_blank", "noopener");
    });
  }

  // ----------------------------- resize（防抖 300ms） -----------------------------
  let resizeTimer = null;
  window.addEventListener("resize", function () {
    if (!state.newick) return;
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(function () {
      // 使用缓存的 newick 重绘，不依赖 get_newick
      renderTree();
    }, 300);
  });

  // 启动时检查依赖：d3 v3 / phylotree 没加载成功时只在控制台记一条
  if (!depsReady()) {
    console.warn("[evotree] tree component (d3 v3 + phylotree) did not load; check network / CDN");
  }

  // 用 URL 上的 ?job=<id> 拉取结果；没有 job_id 时自动回到上传页
  loadJob();
})();
