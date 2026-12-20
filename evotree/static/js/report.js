/*
  static/js/report.js —— EvoTree 可视化报告页逻辑（无框架，ES2017）

  页面：/tools/evotree/report?job=<job_id>（templates/report.html，Jinja 注入 window.EVOTREE）

  职责
    1) 从 ?job= 取任务号；没有就回上传页
    2) GET /tools/evotree/jobs/<id>/report-data 拿样本清单、参考序列地址、VCF / BAM 轨道地址
    3) 用 IGV.js 3.0.2 依次挂三条轨道：参考序列、用户样本 BAM（有索引才挂）、VCF 变异
    4) ?compare=<accession> 时再取 /jobs/<id>/compare，叠加历史样本 VCF 和仅差异位点轨道
    5) 切换样本时销毁旧浏览器再建新的，避免轨道叠在一起
    6) 工具栏提供 Open tree / Download VCF / Download BAM 三个出口

  注意
    - 本页不渲染树，树的入口只有工具栏按钮
    - BAM 是否可用由后端判断（has_bam_index），前端不猜文件是否存在
*/
(function () {
  "use strict";

  const API = (window.EVOTREE && window.EVOTREE.apiBase) || "/tools/evotree/";
  const TREE_PAGE = (window.EVOTREE && window.EVOTREE.treeUrl) || "/tools/evotree/tree";
  const UPLOAD_PAGE = (window.EVOTREE && window.EVOTREE.uploadUrl) || "/tools/evotree/";

  // ----------------------------- 元素 -----------------------------
  const repJob = document.getElementById("rep-job");
  const repSpecies = document.getElementById("rep-species");
  const repSamples = document.getElementById("rep-samples");
  const repSnps = document.getElementById("rep-snps");
  const repRef = document.getElementById("rep-ref");
  const repRefNote = document.getElementById("rep-ref-note");
  const comparePanel = document.getElementById("rep-compare-panel");
  const compareAcc = document.getElementById("rep-compare-acc");
  const compareDiff = document.getElementById("rep-compare-diff");
  const compareShared = document.getElementById("rep-compare-shared");
  const compareNote = document.getElementById("rep-compare-note");
  const compareList = document.getElementById("rep-compare-list");
  const compareDownload = document.getElementById("rep-compare-download");

  const sampleList = document.getElementById("rep-sample-list");
  const currentSample = document.getElementById("rep-current-sample");
  const treeBtn = document.getElementById("rep-tree-btn");
  const vcfLink = document.getElementById("rep-vcf-link");
  const bamLink = document.getElementById("rep-bam-link");

  const statusEl = document.getElementById("rep-status");
  const container = document.getElementById("igv-container");
  const errorEl = document.getElementById("rep-error");

  // ----------------------------- 状态 -----------------------------
  const params = new URLSearchParams(window.location.search);
  const state = {
    jobId: params.get("job") || "",
    // 可分享的初始位点：?locus=NC_000913.3:1100-1500，只作用于首次加载的样本
    locus: params.get("locus") || "",
    locusUsed: false,
    data: null,
    browser: null,      // 当前 IGV 实例
    renderToken: 0,     // 渲染序号：快速切换样本时用来丢弃迟到的结果
    sampleId: "",
    loading: false,
    // 从 /tree 的 Node details 进入时：?species=&sample=&compare=<accession>
    compareSpecies: params.get("species") || "",
    compareSample: params.get("sample") || "",
    compare: params.get("compare") || "",
    compareData: null,
    compareError: ""
  };

  // ----------------------------- 小工具 -----------------------------
  function showError(message) {
    if (!message) {
      errorEl.hidden = true;
      errorEl.textContent = "";
      return;
    }
    errorEl.hidden = false;
    errorEl.textContent = message;
  }

  function setStatus(message) {
    if (!message) {
      statusEl.hidden = true;
      statusEl.textContent = "";
      return;
    }
    statusEl.hidden = false;
    statusEl.textContent = message;
  }

  async function safeJson(response) {
    try {
      return await response.json();
    } catch (error) {
      return {};
    }
  }

  function speciesLabel(raw) {
    return String(raw || "-").replace(/_/g, " ");
  }

  // ----------------------------- 概览 -----------------------------
  function renderSummary(data, sample) {
    repJob.textContent = data.job_id || "-";
    repSpecies.textContent = sample ? speciesLabel(sample.species) : "-";
    repSamples.textContent = String((data.samples || []).length);
    const snps = sample && sample.snps !== null && sample.snps !== undefined
      ? String(sample.snps)
      : "-";
    repSnps.textContent = snps;

    const accession = sample && sample.reference ? sample.reference.accession : "";
    repRef.textContent = accession || "-";
    repRefNote.textContent = accession
      ? "Reference " + accession + "; gene annotation from NCBI."
      : "Track 1 is the reference sequence; gene annotation from NCBI.";
  }

  // ----------------------------- 同物种比较 -----------------------------
  /** ?compare=<accession>：用户样本 vs 树里选中的历史样本（同一个参考）。 */
  function formatCount(value) {
    const number = Number(value);
    return Number.isFinite(number) ? number.toLocaleString() : String(value);
  }

  function comparisonForSample(sample) {
    return Boolean(
      state.compare &&
      state.compareData &&
      sample &&
      sample.species === state.compareSpecies
    );
  }

  // “仅差异位点”轨道的颜色：与左栏图例一致（IGV variant 轨道支持 color 函数）
  const DIFFERENCE_COLORS = {
    user_only: "rgb(214, 69, 65)",
    neighbor_only: "rgb(38, 139, 210)",
    different: "rgb(130, 90, 190)"
  };

  function differenceColor(variant) {
    let kind = "";
    try {
      // IGV 有时传入带 _f 的包装对象，真正带 INFO 的是里面的 feature
      const feature = (variant && variant._f) || variant;
      if (feature && typeof feature.getAttributeValue === "function") {
        kind = String(feature.getAttributeValue("KIND") || "");
      }
      const info = feature && feature.info;
      if (!kind && info && info.KIND) {
        kind = String(Array.isArray(info.KIND) ? info.KIND[0] : info.KIND);
      }
    } catch (error) {
      kind = "";
    }
    return DIFFERENCE_COLORS[kind] || "rgb(120, 120, 120)";
  }

  function renderComparison(sample) {
    if (!state.compare) {
      comparePanel.hidden = true;
      compareList.innerHTML = "";
      compareDownload.hidden = true;
      return;
    }
    if (sample && sample.species !== state.compareSpecies) {
      comparePanel.hidden = true;
      compareList.innerHTML = "";
      compareDownload.hidden = true;
      return;
    }

    comparePanel.hidden = false;
    compareAcc.textContent = state.compare;

    if (state.compareError) {
      compareDiff.textContent = "-";
      compareShared.textContent = "-";
      compareNote.textContent = "Could not compare: " + state.compareError;
      compareList.innerHTML = "";
      compareDownload.hidden = true;
      return;
    }

    const data = state.compareData;
    if (!data) {
      compareDiff.textContent = "-";
      compareShared.textContent = "-";
      compareNote.textContent = "Loading comparison…";
      compareList.innerHTML = "";
      compareDownload.hidden = true;
      return;
    }

    compareDownload.hidden = !data.differences_tsv_url;
    if (data.differences_tsv_url) {
      compareDownload.href = data.differences_tsv_url;
      compareDownload.setAttribute("download", "evotree-differences.tsv");
    } else {
      compareDownload.removeAttribute("href");
    }

    compareDiff.textContent = formatCount(data.differing_sites);
    compareShared.textContent = formatCount(data.shared_sites);
    const differences = data.differences || [];
    const shown = Math.min(20, differences.length);
    compareNote.textContent =
      formatCount(data.user_only) + " only in your sample · " +
      formatCount(data.neighbor_only) + " only in this genome · " +
      formatCount(data.different_alt) + " different alleles" +
      " · showing " + shown + " of " + formatCount(data.differing_sites);

    compareList.innerHTML = "";
    differences.slice(0, 20).forEach(function (item) {
      const row = document.createElement("li");
      row.textContent =
        item.chrom + ":" + item.pos + "  " +
        item.ref + " → you " + item.user + " / genome " + item.neighbor;
      compareList.appendChild(row);
    });
  }

  async function loadComparison(sample, token) {
    if (token !== undefined && token !== state.renderToken) return;

    state.compareData = null;
    state.compareError = "";

    if (!state.compare) {
      renderComparison(sample);
      return;
    }
    if (!sample || sample.species !== state.compareSpecies) {
      renderComparison(sample);
      return;
    }

    setStatus("Comparing variants…");
    try {
      const query = new URLSearchParams({
        species: state.compareSpecies,
        sample: sample.id,
        accession: state.compare
      });
      const response = await fetch(
        API + "jobs/" + encodeURIComponent(state.jobId) + "/compare?" + query.toString(),
        { headers: { Accept: "application/json" } }
      );
      const data = await safeJson(response);
      if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
      if (token !== undefined && token !== state.renderToken) return;
      state.compareData = data;
    } catch (error) {
      state.compareError = error.message || String(error);
    }
    renderComparison(sample);
  }

  // ----------------------------- 样本列表 -----------------------------
  function renderSampleList(data, activeId) {
    sampleList.innerHTML = "";

    const groups = [];
    (data.samples || []).forEach(function (sample) {
      let group = groups.find(function (item) { return item.species === sample.species; });
      if (!group) {
        group = { species: sample.species, items: [] };
        groups.push(group);
      }
      group.items.push(sample);
    });

    groups.forEach(function (group) {
      const heading = document.createElement("div");
      heading.className = "rep-group-title";
      heading.textContent = speciesLabel(group.species);
      sampleList.appendChild(heading);

      group.items.forEach(function (sample) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "rep-sample-item" + (sample.id === activeId ? " is-active" : "");
        button.setAttribute("data-sample", sample.id);

        const name = document.createElement("span");
        name.className = "rep-sample-name";
        name.textContent = sample.label || sample.id;

        const meta = document.createElement("span");
        meta.className = "rep-sample-meta";
        meta.textContent = "SNPs " + (sample.snps === null || sample.snps === undefined ? "-" : sample.snps);

        button.appendChild(name);
        button.appendChild(meta);
        button.addEventListener("click", function () {
          selectSample(sample.id);
        });
        sampleList.appendChild(button);
      });
    });
  }

  function highlightSample(sampleId) {
    Array.prototype.forEach.call(
      sampleList.querySelectorAll(".rep-sample-item"),
      function (el) {
        el.classList.toggle("is-active", el.getAttribute("data-sample") === sampleId);
      }
    );
  }

  // ----------------------------- IGV -----------------------------
  // NCBI 注释完全在客户端获取：
  //   1) datasets API 取 assembly name（URL 里要用）
  //   2) 拼出 ftp.ncbi.nlm.nih.gov 上的 *_genomic.gff.gz
  //   3) 浏览器解压成文本，做成 Blob URL 交给 IGV（无需后端代理）
  // 结果按 accession 缓存，切换样本不重复下载；失败只打日志，不影响其它轨道。
  const annotationCache = new Map();

  /** 带超时的 fetch：NCBI 偶发慢或跨域被拦截时，不能让整个浏览器一直空着。 */
  async function fetchWithTimeout(url, ms) {
    const controller = new AbortController();
    const timer = window.setTimeout(function () { controller.abort(); }, ms);
    try {
      return await fetch(url, { signal: controller.signal });
    } finally {
      window.clearTimeout(timer);
    }
  }

  /** 同一 accession 连点两次时复用同一个在途请求，避免重复下载 20 MB 的 GFF。 */
  const annotationInflight = new Map();

  function resolveAnnotationUrl(accession) {
    if (!accession) return Promise.resolve("");
    if (annotationCache.has(accession)) return Promise.resolve(annotationCache.get(accession));
    if (annotationInflight.has(accession)) return annotationInflight.get(accession);

    const pending = loadAnnotation(accession).finally(function () {
      annotationInflight.delete(accession);
    });
    annotationInflight.set(accession, pending);
    return pending;
  }

  async function loadAnnotation(accession) {
    if (!accession) return "";
    if (annotationCache.has(accession)) return annotationCache.get(accession);

    const match = /^(GC[AF])_(\d{3})(\d{3})(\d{3})\.\d+$/.exec(accession);
    if (!match) {
      annotationCache.set(accession, "");
      return "";
    }

    let assemblyName = "";
    try {
      const response = await fetchWithTimeout(
        "https://api.ncbi.nlm.nih.gov/datasets/v2/genome/accession/" +
          encodeURIComponent(accession) + "/dataset_report",
        6000
      );
      if (response.ok) {
        const payload = await response.json();
        const report = (payload.reports || [])[0] || {};
        assemblyName = String((report.assembly_info || {}).assembly_name || "");
      }
    } catch (error) {
      console.info("[evotree] NCBI dataset_report unavailable", error);
    }

    if (!assemblyName || typeof DecompressionStream !== "function") {
      annotationCache.set(accession, "");
      return "";
    }

    const folder = match[1] + "/" + match[2] + "/" + match[3] + "/" + match[4];
    const base = accession + "_" + assemblyName;
    const url = "https://ftp.ncbi.nlm.nih.gov/genomes/all/" + folder + "/" + base +
      "/" + base + "_genomic.gff.gz";

    try {
      const response = await fetchWithTimeout(url, 20000);
      if (!response.ok) throw new Error("HTTP " + response.status);
      const stream = response.body.pipeThrough(new DecompressionStream("gzip"));
      const text = await new Response(stream).text();
      const blobUrl = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
      annotationCache.set(accession, blobUrl);
      return blobUrl;
    } catch (error) {
      console.info("[evotree] NCBI annotation could not be loaded", error);
      annotationCache.set(accession, "");
      return "";
    }
  }

  /** IGV 3.x 把界面挂在容器的 Shadow DOM 里，这里取真正承载实例的根节点。 */
  function browserRootScope() {
    return container.shadowRoot || container;
  }

  /**
   * 销毁一个 IGV 实例。
   * 3.0.2 的官方入口是 igv.removeBrowser(browser)（内部执行 dispose() + root.remove()）；
   * 实例方法与命名空间方法在不同小版本里出现过，所以逐个探测。
   */
  function detachBrowser(browser) {
    if (!browser) return;

    try {
      if (typeof igv !== "undefined" && typeof igv.removeBrowser === "function") {
        igv.removeBrowser(browser);
        return;
      }
    } catch (error) {
      console.warn("[evotree] igv.removeBrowser failed", error);
    }

    try {
      if (typeof browser.removeBrowser === "function") {
        browser.removeBrowser();
        return;
      }
    } catch (error) {
      console.warn("[evotree] browser.removeBrowser failed", error);
    }

    try {
      if (typeof browser.dispose === "function") browser.dispose();
    } catch (error) {
      console.warn("[evotree] browser.dispose failed", error);
    }
    try {
      if (browser.root && typeof browser.root.remove === "function") browser.root.remove();
    } catch (error) {
      console.warn("[evotree] failed to remove the IGV root node", error);
    }
  }

  /** 兜底：只保留指定实例的根节点，其余 IGV 根节点一律摘掉。 */
  function keepOnlyBrowser(browser) {
    const keep = browser && browser.root ? browser.root : null;
    try {
      Array.prototype.forEach.call(
        browserRootScope().querySelectorAll(".igv-container"),
        function (node) {
          if (node !== keep) node.remove();
        }
      );
    } catch (error) {
      console.warn("[evotree] failed to prune stale IGV nodes", error);
    }
  }

  function disposeBrowser() {
    detachBrowser(state.browser);
    state.browser = null;
    keepOnlyBrowser(null);
  }

  function buildTracks(sample, annotationUrl) {
    const files = sample.files || {};
    const tracks = [];

    // 基因注释来自 NCBI（客户端下载 + 解压），放在第二条，方便和变异对照
    if (annotationUrl) {
      tracks.push({
        name: "NCBI annotation (GFF3)",
        url: annotationUrl,
        type: "feature",
        format: "gff3",
        // EXPANDED 才能在全基因组视图直接看到基因块与名称
        displayMode: "EXPANDED",
        height: 100,
        color: "#6d5a44"
      });
    }

    // 仅差异位点：后端把两边不一致的位点合成一份 VCF，按 kind 着色（红/蓝/紫）
    if (comparisonForSample(sample) && state.compareData.difference_vcf_url) {
      tracks.push({
        name: "Differences only (you vs this genome)",
        url: state.compareData.difference_vcf_url,
        type: "variant",
        displayMode: "EXPANDED",
        height: 90,
        color: differenceColor
      });
    }

    // 覆盖度 / reads：只有 BAM 与其索引同时存在时才挂，否则 IGV 会一直报错
    if (files.bam && files.bai && files.has_bam_index) {
      tracks.push({
        name: "Reads (vs reference)",
        url: files.bam,
        indexURL: files.bai,
        type: "alignment",
        format: "bam",
        displayMode: "EXPANDED",
        height: 230
      });
    }

    if (files.vcf) {
      tracks.push({
        name: comparisonForSample(sample)
          ? "Your variants (vs reference)"
          : "Variants (vs reference)",
        url: files.vcf,
        type: "variant",
        displayMode: "EXPANDED",
        height: 130
      });
    }

    // 对照历史样本的变异：同一参考、同一坐标，IGV 里直接看两边差异
    if (comparisonForSample(sample) && state.compareData.neighbor_vcf_url) {
      tracks.push({
        name: "Compare · " + (state.compareData.label || state.compareData.accession),
        url: state.compareData.neighbor_vcf_url,
        type: "variant",
        displayMode: "EXPANDED",
        height: 130
      });
    }

    return tracks;
  }

  async function loadBrowser(sample, token) {
    if (token !== undefined && token !== state.renderToken) return;

    disposeBrowser();

    if (typeof igv === "undefined") {
      showError("IGV.js failed to load (the CDN may be unreachable); the variant files can still be downloaded below.");
      setStatus("");
      return;
    }
    if (!sample.reference || !sample.reference.fasta_url) {
      showError("The reference FASTA for this species is missing, so the browser cannot be opened. VCF / BAM downloads are still available.");
      setStatus("");
      return;
    }

    setStatus("Loading tracks…");
    showError("");

    // 注释先取：首次需要访问 NCBI，之后走内存缓存
    let annotationUrl = "";
    if (sample.reference.accession) {
      setStatus("Loading NCBI annotation…");
      annotationUrl = await resolveAnnotationUrl(sample.reference.accession);
      // 注释可能要下载几秒；这期间用户又点了别的样本，就把这次渲染整体丢掉
      if (token !== undefined && token !== state.renderToken) return;
      setStatus("Loading tracks…");
    }

    const options = {
      reference: {
        id: "evotree-" + sample.species,
        // 与微生物详情页一致：不传 indexURL，细菌基因组直接整份读入
        fastaURL: sample.reference.fasta_url
      },
      tracks: buildTracks(sample, annotationUrl),
      showNavigation: true,
      showRuler: true,
      showIdeogram: false
    };

    if (state.locus && !state.locusUsed) {
      options.locus = state.locus;
      state.locusUsed = true;
    } else if (sample.reference.contig) {
      options.locus = sample.reference.contig;
    }

    try {
      const browser = await igv.createBrowser(container, options);
      if (token !== undefined && token !== state.renderToken) {
        // 迟到的实例：更新的点击已经在渲染了，扔掉这一个，否则会叠在同一个容器里
        detachBrowser(browser);
        return;
      }
      // 兜底：无论之前发生过什么，承载区内只留这次新建的实例
      keepOnlyBrowser(browser);

      state.browser = browser;
      setStatus("");
    } catch (error) {
      console.error("[evotree] IGV failed to start", error);
      setStatus("");
      showError("Failed to open the genome browser: " + (error.message || error));
    }
  }

  function updateLinks(sample) {
    const files = sample.files || {};
    if (files.vcf) {
      vcfLink.hidden = false;
      vcfLink.href = files.vcf;
      vcfLink.setAttribute("download", sample.id + ".vcf");
    } else {
      vcfLink.hidden = true;
      vcfLink.removeAttribute("href");
    }

    if (files.bam) {
      bamLink.hidden = false;
      bamLink.href = files.bam;
      bamLink.setAttribute("download", sample.id + ".bam");
    } else {
      bamLink.hidden = true;
      bamLink.removeAttribute("href");
    }
  }

  // ----------------------------- 选择样本 -----------------------------
  async function selectSample(sampleId) {
    const data = state.data;
    if (!data) return;

    const sample = (data.samples || []).find(function (item) {
      return item.id === sampleId;
    });
    if (!sample) return;

    // 先自增：任何更早的加载（注释下载 / createBrowser / compare）都会看到 token 变化而自行退出
    const token = ++state.renderToken;
    state.sampleId = sample.id;
    highlightSample(sample.id);
    currentSample.textContent = sample.label || sample.id;
    renderSummary(data, sample);
    updateLinks(sample);

    // 先取比较摘要，再建 IGV：对照轨道需要后端给出的 VCF 地址
    await loadComparison(sample, token);
    if (token !== state.renderToken) return;
    await loadBrowser(sample, token);
  }

  // ----------------------------- 初始化 -----------------------------
  async function init() {
    if (!state.jobId) {
      window.location.replace(UPLOAD_PAGE);
      return;
    }

    treeBtn.addEventListener("click", function () {
      window.location.assign(TREE_PAGE + "?job=" + encodeURIComponent(state.jobId));
    });

    let data;
    try {
      const response = await fetch(
        API + "jobs/" + encodeURIComponent(state.jobId) + "/report-data",
        { headers: { Accept: "application/json" } }
      );
      data = await safeJson(response);
      if (!response.ok && !data.pending) {
        throw new Error(data.error || ("HTTP " + response.status));
      }
    } catch (error) {
      setStatus("");
      showError("Failed to load the report: " + (error.message || error));
      return;
    }

    if (data.pending) {
      setStatus("This analysis is still running; the report becomes available when it finishes.");
      return;
    }

    state.data = data;
    if (!data.samples || !data.samples.length) {
      setStatus("");
      showError("No analysable samples were found for this job.");
      return;
    }

    // 从 Node details 进入时优先打开对应物种/用户样本；否则沿用第一个样本
    let initial = data.samples[0];
    if (state.compareSample) {
      const requested = data.samples.find(function (item) {
        return item.id === state.compareSample;
      });
      if (requested) initial = requested;
    }
    if (initial === data.samples[0] && state.compare) {
      const sameSpecies = data.samples.find(function (item) {
        return item.species === state.compareSpecies;
      });
      if (sameSpecies) initial = sameSpecies;
    }

    renderSummary(data, initial);
    renderSampleList(data, initial.id);
    await selectSample(initial.id);
  }

  init();
})();
