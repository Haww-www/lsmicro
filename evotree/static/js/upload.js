/*
  static/js/upload.js —— EvoTree 上传 + 进度页逻辑（无框架，ES2017）

  页面：/tools/evotree/（templates/upload.html，Jinja 注入 window.EVOTREE）

  流程
    1) 选择 / 拖拽组装基因组文件（FASTA，contig 级别），或单个 .zip 包（更快，服务端解包）
    2) POST /tools/evotree/jobs（multipart）→ 拿到 job_id
    3) SSE /tools/evotree/jobs/<id>/events 显示五阶段进度与每个样本的 i/n 状态；
       SSE 不可用时退化为轮询 /tools/evotree/jobs/<id>/result
    4) 收到 done 且成功 → 跳转 /tools/evotree/tree?job=<job_id>，由建树页渲染并展开侧栏

  约定
    - 路由前缀来自模板注入的 window.EVOTREE.apiBase（合并进主站后是 /tools/evotree/）
    - 后端阶段名已归一化为小写：mash / fastani / snippy / snippy-core / iqtree
    - 后端单线程跑任务：先收到 stage="queue" 的 waiting / start 事件（排队提示）
    - 批量事件在 data 里带 sample / index / total（见 pipeline._sample_callback）
    - 成功后用 sessionStorage 记住 job_id，刷新页面可以继续看进度
    - 目前只接受组装基因组：paired reads（R1/R2）入口已移除（mash / fastANI 需要 contig）
*/
(function () {
  "use strict";

  // 同源部署：模板注入 apiBase（/tools/evotree/）；单独调试时也能回退到默认前缀
  const API = (window.EVOTREE && window.EVOTREE.apiBase) || "/tools/evotree/";
  const TREE_PAGE = (window.EVOTREE && window.EVOTREE.treeUrl) || "/tools/evotree/tree";
  const REPORT_PAGE = (window.EVOTREE && window.EVOTREE.reportUrl) || "/tools/evotree/report";

  const STAGE_ORDER = ["mash", "fastani", "snippy", "snippy-core", "iqtree"];
  const STAGE_LABELS = {
    mash: "mash",
    fastani: "fastANI",
    snippy: "snippy",
    "snippy-core": "snippy-core",
    iqtree: "IQ-TREE"
  };
  const STEP_CLASS = { start: "running", done: "done", error: "failed", pending: "pending" };
  const SAMPLE_STAGES = ["mash", "fastani", "snippy"];

  // 与 config.py 的 ASSEMBLY_SUFFIXES 保持一致
  const ASSEMBLY_SUFFIXES = [".fasta.gz", ".fna.gz", ".fa.gz", ".fasta", ".fna", ".fas", ".fa"];

  const SESSION_KEY = "evotree.job";

  const DROP_HINT = "FASTA assemblies: .fa / .fasta / .fna / .fas (.gz allowed), or a .zip package";

  // ----------------------------- 元素 -----------------------------
  const fileInput = document.getElementById("file-input");
  const dropZone = document.getElementById("drop-zone");
  const dropHint = document.getElementById("drop-hint");
  const fileList = document.getElementById("file-list");
  const filesSummary = document.getElementById("files-summary");
  const uploadError = document.getElementById("upload-error");

  const metadataInput = document.getElementById("metadata-input");
  const metadataInfo = document.getElementById("metadata-info");
  const sampleNameInput = document.getElementById("sample-name");
  const countryInput = document.getElementById("country");
  const hostInput = document.getElementById("host");

  // 高级选项（默认折叠）
  const advancedDetails = document.querySelector("#advanced-panel details");
  const treeModelSelect = document.getElementById("tree-model");
  const customModelField = document.getElementById("custom-model-field");
  const customModelInput = document.getElementById("custom-model");
  const modelMeritSelect = document.getElementById("model-merit");
  const randomSeedInput = document.getElementById("random-seed");
  const modelHint = document.getElementById("model-hint");

  const startBtn = document.getElementById("start-btn");
  const runExampleBtn = document.getElementById("run-example-btn");

  const lookupInput = document.getElementById("job-lookup");
  const lookupBtn = document.getElementById("job-lookup-btn");
  const lookupError = document.getElementById("lookup-error");

  const progressPanel = document.getElementById("progress-panel");
  const jobIdLine = document.getElementById("job-id-line");
  const jobIdValue = document.getElementById("job-id-value");
  const copyJobBtn = document.getElementById("copy-job-btn");
  const progressNote = document.getElementById("progress-note");
  const stepEls = {};
  Array.prototype.forEach.call(document.querySelectorAll("#steps li"), function (li) {
    stepEls[li.getAttribute("data-stage")] = li;
  });
  const samplesBlock = document.getElementById("samples-block");
  const sampleList = document.getElementById("sample-list");
  const progressError = document.getElementById("progress-error");
  const openTreeBtn = document.getElementById("open-tree-btn");
  const openReportBtn = document.getElementById("open-report-btn");

  // ----------------------------- 状态 -----------------------------
  const state = {
    files: [],          // 选中的 File（.zip 也放在这里，提交时判断）
    metadata: null,     // 选中的 metadata 文件
    jobId: "",
    source: null,       // EventSource
    guard: null,        // SSE 无数据的兜底计时器
    polling: null,      // 是否正在轮询
    pollTimer: null,    // 下一次轮询的计时器
    pollDelay: 0,       // 当前轮询间隔（ms），逐次放大
    rows: {},           // sample id -> 行 DOM / 子阶段状态
    busy: false,
    finished: false,
    lastEvent: 0
  };

  // ----------------------------- 小工具 -----------------------------
  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function formatBytes(size) {
    const value = Number(size) || 0;
    const units = ["B", "KB", "MB", "GB"];
    let index = 0;
    let shown = value;
    while (shown >= 1024 && index < units.length - 1) {
      shown /= 1024;
      index += 1;
    }
    return (index === 0 ? shown : shown.toFixed(1)) + " " + units[index];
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

  /** 从用户输入里提取 job ID：支持纯 32 位 ID，也支持含 ?job= 的完整 URL。 */
  function parseJobId(raw) {
    let text = String(raw || "").trim();
    if (!text) return "";
    try {
      const url = new URL(text, window.location.origin);
      const fromQuery = url.searchParams.get("job");
      if (fromQuery) text = fromQuery;
    } catch (error) { /* 不是 URL，按纯文本处理 */ }
    const match = text.match(/[0-9a-f]{32}/i);
    return match ? match[0].toLowerCase() : "";
  }

  /** 把 job ID 显示在进度区、写进地址栏和 sessionStorage，方便用户复制 / 刷新 / 分享。 */
  function setJobId(jobId) {
    state.jobId = jobId || "";
    if (jobIdLine) jobIdLine.hidden = !state.jobId;
    if (jobIdValue) jobIdValue.textContent = state.jobId;
    if (copyJobBtn) copyJobBtn.textContent = "Copy";

    try {
      if (state.jobId) {
        window.sessionStorage.setItem(SESSION_KEY, state.jobId);
      } else {
        window.sessionStorage.removeItem(SESSION_KEY);
      }
    } catch (error) { /* 隐私模式忽略 */ }

    try {
      const url = new URL(window.location.href);
      if (state.jobId) {
        url.searchParams.set("job", state.jobId);
      } else {
        url.searchParams.delete("job");
      }
      window.history.replaceState(null, "", url.pathname + (url.search || "") + url.hash);
    } catch (error) { /* 老浏览器忽略 */ }
  }

  /** 按 job ID 找回任务：运行中 → 显示进度；已完成 → 跳到建树页；失败 → 显示错误。 */
  async function lookupJob(raw) {
    showError(lookupError, "");
    const jobId = parseJobId(raw);
    if (!jobId) {
      showError(lookupError, "Enter a 32-character job ID (or a URL containing ?job=...).");
      return;
    }

    lookupInput.value = jobId;
    lookupBtn.disabled = true;
    try {
      const response = await fetch(API + "jobs/" + encodeURIComponent(jobId), {
        headers: { Accept: "application/json" }
      });
      const data = await safeJson(response);

      if (!response.ok) {
        try {
          if (window.sessionStorage.getItem(SESSION_KEY) === jobId) {
            window.sessionStorage.removeItem(SESSION_KEY);
          }
        } catch (error) { /* 忽略 */ }
        showError(
          lookupError,
          data.error ||
          "Job not found. Check the ID; finished jobs survive a restart, but analyses still " +
          "running during a restart must be resubmitted."
        );
        return;
      }

      if (data.state === "done") {
        revealProgress();
        resetProgress();
        setBusy(false);
        setJobId(jobId);
        applyStages(data.stages || {});
        finish();
        return;
      }

      revealProgress();
      resetProgress();
      setBusy(false);
      setJobId(jobId);
      applyStages(data.stages || {});

      if (data.state === "error" || data.state === "finished") {
        fail(data.error || "The analysis finished without a result; check the server log");
        return;
      }

      progressNote.textContent = data.state === "queued"
        ? "Queued · the tool runs one analysis at a time, this one will start automatically"
        : "Resuming the analysis…";
      openEvents(jobId);
    } catch (error) {
      showError(lookupError, "Failed to look up the job: " + (error.message || error));
    } finally {
      lookupBtn.disabled = false;
    }
  }

  lookupBtn.addEventListener("click", function () { lookupJob(lookupInput.value); });
  lookupInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter") {
      event.preventDefault();
      lookupJob(lookupInput.value);
    }
  });

  copyJobBtn.addEventListener("click", async function () {
    if (!state.jobId) return;
    try {
      await navigator.clipboard.writeText(state.jobId);
      copyJobBtn.textContent = "Copied";
      window.setTimeout(function () { copyJobBtn.textContent = "Copy"; }, 1500);
    } catch (error) {
      window.prompt("Copy this job ID:", state.jobId);
    }
  });

  function lower(name) {
    return String(name || "").toLowerCase();
  }

  function isZip(name) {
    return lower(name).endsWith(".zip");
  }

  function isAssembly(name) {
    return ASSEMBLY_SUFFIXES.some(function (suffix) { return lower(name).endsWith(suffix); });
  }

  function assemblySuffix(name) {
    const text = lower(name);
    let found = "";
    ASSEMBLY_SUFFIXES.forEach(function (suffix) {
      if (text.endsWith(suffix) && suffix.length > found.length) found = suffix;
    });
    return found;
  }

  /** sampleA.fasta.gz -> sampleA（只用于单样本的默认显示名） */
  function defaultSampleName(name) {
    const text = String(name || "");
    const suffix = assemblySuffix(text);
    const stem = suffix ? text.slice(0, -suffix.length) : text.replace(/\.zip$/i, "");
    return stem || text;
  }

  // ----------------------------- 文件选择 -----------------------------
  function setFiles(list) {
    const files = Array.prototype.slice.call(list || []);
    const seen = {};
    state.files = files.filter(function (file) {
      if (seen[file.name]) return false;   // 后端会拒绝重名文件，前端先去掉
      seen[file.name] = true;
      return true;
    });
    renderFiles();
    showError(uploadError, "");
  }

  function renderFiles() {
    const files = state.files;
    const totalBytes = files.reduce(function (sum, file) { return sum + file.size; }, 0);

    fileList.innerHTML = files.map(function (file) {
      return "<li><span>" + escapeHtml(file.name) + "</span>" +
        "<span class=\"file-size\">" + formatBytes(file.size) + "</span></li>";
    }).join("");

    fileList.hidden = files.length === 0;
    filesSummary.hidden = files.length === 0;
    filesSummary.textContent = files.length
      ? files.length + " file(s) · " + formatBytes(totalBytes) +
        (files.length === 1 && isZip(files[0].name) ? " · zip package" : "")
      : "";

    dropHint.textContent = files.length
      ? "click to choose a different set of files"
      : DROP_HINT;
  }

  dropZone.addEventListener("click", function () {
    if (state.busy) return;
    fileInput.click();
  });

  dropZone.addEventListener("keydown", function (event) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (!state.busy) fileInput.click();
    }
  });

  fileInput.addEventListener("change", function () {
    setFiles(fileInput.files);
  });

  ["dragenter", "dragover"].forEach(function (name) {
    dropZone.addEventListener(name, function (event) {
      event.preventDefault();
      if (!state.busy) dropZone.classList.add("dragging");
    });
  });

  ["dragleave", "dragend"].forEach(function (name) {
    dropZone.addEventListener(name, function () {
      dropZone.classList.remove("dragging");
    });
  });

  dropZone.addEventListener("drop", function (event) {
    event.preventDefault();
    dropZone.classList.remove("dragging");
    if (state.busy) return;
    const dropped = event.dataTransfer && event.dataTransfer.files;
    if (dropped && dropped.length) setFiles(dropped);
  });

  metadataInput.addEventListener("change", function () {
    const file = metadataInput.files && metadataInput.files[0];
    state.metadata = file || null;
    metadataInfo.hidden = !file;
    metadataInfo.textContent = file ? file.name + " · " + formatBytes(file.size) : "";
  });

  function updateModelHint() {
    if (!modelHint) return;
    // ModelFinder 会先比较多个候选模型，明显比固定模型慢
    modelHint.hidden = treeModelSelect.value !== "MFP";
  }

  treeModelSelect.addEventListener("change", function () {
    const isCustom = treeModelSelect.value === "custom";
    customModelField.hidden = !isCustom;
    if (isCustom) customModelInput.focus();
    updateModelHint();
  });

  updateModelHint();

  // ----------------------------- 提交前校验 -----------------------------
  function validateSelection() {
    const files = state.files;
    if (!files.length) {
      throw new Error("Choose at least one genome file or a .zip package first");
    }

    const zipCount = files.filter(function (file) { return isZip(file.name); }).length;
    if (zipCount) {
      if (zipCount > 1 || files.length > 1) {
        throw new Error("Upload a .zip package on its own, or choose the genome files individually");
      }
      return files[0];   // 包内容由服务端检查
    }

    const bad = files.filter(function (file) { return !isAssembly(file.name); });
    if (bad.length) {
      throw new Error(
        "only assembly files are accepted (.fa/.fasta/.fna/.fas, .gz allowed); " +
        "not supported: " + bad.map(function (file) { return file.name; }).join(", ")
      );
    }
    return null;
  }

  // 高级选项：空值表示使用服务器默认；非法值在提交前拦下来
  function readAdvancedOptions() {
    let model = treeModelSelect ? treeModelSelect.value : "";
    if (model === "custom") {
      model = (customModelInput.value || "").trim();
      if (!model) {
        openAdvanced();
        throw new Error("Enter a custom tree model or choose a preset");
      }
      if (model.charAt(0) === "-" || !/^[A-Za-z0-9+._-]{1,40}$/.test(model)) {
        openAdvanced();
        throw new Error(
          "Tree model may only contain letters, digits and + . _ - (max 40 characters)"
        );
      }
    }

    const merit = modelMeritSelect ? modelMeritSelect.value : "";
    const seedText = randomSeedInput ? randomSeedInput.value.trim() : "";
    let seed = 0;
    if (seedText) {
      if (!/^\d+$/.test(seedText)) {
        openAdvanced();
        throw new Error("Random seed must be a non-negative integer, or leave it blank");
      }
      seed = Number(seedText);
      if (seed > 2147483647) {
        openAdvanced();
        throw new Error("Random seed must be between 0 and 2147483647");
      }
    }
    return { model: model, merit: merit, seed: seed };
  }

  function openAdvanced() {
    if (advancedDetails) advancedDetails.open = true;
  }

  // ----------------------------- 提交任务 -----------------------------
  async function startJob() {
    showError(uploadError, "");
    let packageFile = null;
    let advanced = null;
    try {
      packageFile = validateSelection();
      advanced = readAdvancedOptions();
    } catch (error) {
      showError(uploadError, error.message || String(error));
      return;
    }

    const form = new FormData();

    if (packageFile) {
      form.append("package", packageFile, packageFile.name);
    } else {
      state.files.forEach(function (file) {
        form.append("genomes", file, file.name);
      });
    }

    if (state.metadata) {
      // 后端只按扩展名识别 metadata（文件名随意），这里拦截拖拽进来的其他文件
      if (!/\.(tsv|txt|csv)$/i.test(state.metadata.name)) {
        showError(uploadError, "metadata must be a .tsv, .txt or .csv file");
        return;
      }
      form.append("metadata", state.metadata, state.metadata.name);
    }

    // 单样本的显示名 / 宿主 / 采集地；批量时后端会忽略这三个字段
    let sampleName = sampleNameInput.value.trim();
    if (!sampleName && !packageFile && state.files.length === 1) {
      sampleName = defaultSampleName(state.files[0].name);
    }
    if (sampleName) form.append("sample_name", sampleName);
    if (countryInput.value.trim()) form.append("country", countryInput.value.trim());
    if (hostInput.value.trim()) form.append("host", hostInput.value.trim());

    // 高级选项：留空时后端使用服务器默认值
    if (advanced.model) form.append("tree_model", advanced.model);
    if (advanced.merit) form.append("model_merit", advanced.merit);
    if (advanced.seed > 0) form.append("random_seed", String(advanced.seed));

    revealProgress();
    setBusy(true);
    resetProgress();
    progressNote.textContent = "Uploading files and starting the analysis…";

    let response;
    let data;
    try {
      response = await fetch(API + "jobs", { method: "POST", body: form });
      data = await safeJson(response);
    } catch (error) {
      fail("Upload failed: " + (error.message || error));
      return;
    }

    if (!response.ok || !data.job_id) {
      fail(
        data.error ||
        ("Upload failed (HTTP " + response.status + "); the file may be too large or the server is not ready")
      );
      return;
    }

    setJobId(data.job_id);
    console.info("[evotree] job " + state.jobId + " started");

    openEvents(state.jobId);
  }

  startBtn.addEventListener("click", startJob);

  // 示例数据一键重跑：服务端从预置 zip 读取样本，随机 job id，走同一套队列和流水线
  async function runExample() {
    showError(uploadError, "");
    let advanced;
    try {
      advanced = readAdvancedOptions();
    } catch (error) {
      showError(uploadError, error.message || String(error));
      return;
    }

    const form = new FormData();
    if (advanced.model) form.append("tree_model", advanced.model);
    if (advanced.merit) form.append("model_merit", advanced.merit);
    if (advanced.seed > 0) form.append("random_seed", String(advanced.seed));

    revealProgress();
    setBusy(true);
    resetProgress();
    progressNote.textContent = "Starting the example analysis…";

    let response;
    let data;
    try {
      response = await fetch(API + "examples/run", { method: "POST", body: form });
      data = await safeJson(response);
    } catch (error) {
      fail("Could not start the example analysis: " + (error.message || error));
      return;
    }

    if (!response.ok || !data.job_id) {
      fail(data.error || ("Could not start the example analysis (HTTP " + response.status + ")"));
      return;
    }

    setJobId(data.job_id);
    console.info("[evotree] example job " + state.jobId + " started");
    openEvents(data.job_id);
  }

  if (runExampleBtn) runExampleBtn.addEventListener("click", runExample);

  // ----------------------------- 进度：SSE -----------------------------
  function openEvents(jobId) {
    if (typeof EventSource === "undefined") {
      startPolling();
      return;
    }

    let source;
    try {
      source = new EventSource(API + "jobs/" + encodeURIComponent(jobId) + "/events");
    } catch (error) {
      console.warn("[evotree] EventSource unavailable, falling back to polling:", error);
      startPolling();
      return;
    }

    state.source = source;
    state.lastEvent = Date.now();

    source.onmessage = function (message) {
      state.lastEvent = Date.now();
      let payload;
      try {
        payload = JSON.parse(message.data);
      } catch (error) {
        return;
      }
      handleEvent(payload);
    };

    // SSE 断开（网络抖动 / 代理超时）：切换到轮询，进度不会卡住
    source.onerror = function () {
      closeEvents();
      if (!state.finished) startPolling();
    };

    // 事件流长时间没有数据（被代理缓冲）时，也切到轮询
    state.guard = window.setInterval(function () {
      if (state.finished) return;
      if (Date.now() - state.lastEvent > 20000) {
        console.warn("[evotree] SSE idle, falling back to polling");
        closeEvents();
        startPolling();
      }
    }, 5000);
  }

  function closeEvents() {
    if (state.source) {
      try { state.source.close(); } catch (error) { /* 忽略 */ }
      state.source = null;
    }
    if (state.guard) {
      window.clearInterval(state.guard);
      state.guard = null;
    }
  }

  function handleEvent(payload) {
    if (payload.ping) return;   // 心跳：只用来刷新 lastEvent，不代表状态变化
    if (payload.done) {
      if (payload.error) {
        fail(payload.error);
      } else if (payload.result) {
        finish();
      } else {
        fail("The analysis finished without a result; check the server log");
      }
      return;
    }
    if (payload.stage && payload.status) {
      applyStage(payload.stage, payload.status, payload.data || {});
    }
  }

  // ----------------------------- 进度：轮询兜底 -----------------------------
  // 正常情况下依赖 SSE，只有连接真的断了才轮询。
  // 轮询间隔从 5s 起逐次放大到 15s，避免长时间任务刷出大量 /result 请求。
  const POLL_START_MS = 5000;
  const POLL_MAX_MS = 15000;

  function startPolling() {
    if (state.polling) return;
    state.polling = true;
    state.pollDelay = POLL_START_MS;
    pollLoop();
  }

  function pollLoop() {
    if (state.finished) {
      stopPolling();
      return;
    }
    pollOnce();
    state.pollDelay = Math.min(POLL_MAX_MS, Math.round(state.pollDelay * 1.5));
    state.pollTimer = window.setTimeout(pollLoop, state.pollDelay);
  }

  function stopPolling() {
    state.polling = null;
    if (state.pollTimer) {
      window.clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  async function pollOnce() {
    if (!state.jobId || state.finished) return;
    let response;
    let data;
    try {
      response = await fetch(API + "jobs/" + encodeURIComponent(state.jobId) + "/result");
      data = await safeJson(response);
    } catch (error) {
      console.warn("[evotree] polling failed, retrying:", error);   // 网络抖动：下一轮再试
      return;
    }

    if (!response.ok) {
      fail(data.error || ("Failed to read the job status (HTTP " + response.status + ")"));
      return;
    }
    if (data.error === "pending") {
      applyStages(data.stages || {});
      return;
    }
    if (data.error) {
      fail(data.error);
      return;
    }
    finish();
  }

  function applyStages(stages) {
    Object.keys(stages).forEach(function (stage) {
      applyStage(stage, stages[stage], {});
    });
  }

  // ----------------------------- 进度渲染 -----------------------------
  // 进度面板默认隐藏，只有真正开始分析（或刷新后恢复任务）才展开
  function revealProgress() {
    if (!progressPanel) return;
    progressPanel.hidden = false;
    if (typeof progressPanel.scrollIntoView === "function") {
      progressPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function resetProgress() {
    state.finished = false;
    setJobId("");
    stopPolling();
    closeEvents();
    state.rows = {};
    sampleList.innerHTML = "";
    samplesBlock.hidden = true;
    showError(progressError, "");
    openTreeBtn.hidden = true;
    if (openReportBtn) openReportBtn.hidden = true;
    STAGE_ORDER.forEach(function (stage) {
      const li = stepEls[stage];
      if (!li) return;
      li.className = "pending";
      li.querySelector(".step-state").textContent = "pending";
    });
  }

  function setBusy(busy) {
    state.busy = busy;
    startBtn.disabled = busy;
    if (runExampleBtn) {
      runExampleBtn.disabled = busy || (window.EVOTREE && window.EVOTREE.demoInputAvailable === false);
    }
    metadataInput.disabled = busy;
    sampleNameInput.disabled = busy;
    countryInput.disabled = busy;
    hostInput.disabled = busy;
    [treeModelSelect, customModelInput, modelMeritSelect, randomSeedInput]
      .forEach(function (element) {
        if (element) element.disabled = busy;
      });
    dropZone.classList.toggle("is-busy", busy);
    dropZone.setAttribute("aria-disabled", busy ? "true" : "false");
  }

  function stageLabel(stage) {
    return STAGE_LABELS[stage] || stage;
  }

  function applyStage(stage, status, data) {
    // 后端单线程执行：排队中的任务先收到 queue/waiting，真正开跑时再来 queue/start
    if (stage === "queue") {
      if (status === "waiting") {
        progressNote.textContent = "Queued · the tool runs one analysis at a time, this one will start automatically";
      } else if (status === "start") {
        progressNote.textContent = "Analysis started…";
      }
      return;
    }

    if (stage === "pipeline") {
      if (status === "start") {
        initSamples(data.samples || []);
      } else if (status === "error") {
        fail(data.error || "The analysis failed");
      }
      return;
    }

    updateStep(stage, status, data);
    if (data.sample) markSample(data.sample, stage, status);
    if (status === "start") updateNote(stage, data);
    if (status === "error" && data.error) fail(data.error);
  }

  function updateStep(stage, status, data) {
    const li = stepEls[stage];
    if (!li) return;
    li.className = STEP_CLASS[status] || "pending";

    let text = status === "done" ? "done" : status === "error" ? "failed" : status === "start" ? "running" : "pending";
    const index = Number(data.index);
    const total = Number(data.total);
    if (index && total) text += " " + index + "/" + total;
    li.querySelector(".step-state").textContent = text;
  }

  function updateNote(stage, data) {
    const index = Number(data.index);
    const total = Number(data.total);
    if (stage === "snippy-core") {
      progressNote.textContent = "Merging all samples (snippy-core)…";
    } else if (stage === "iqtree") {
      progressNote.textContent = "Building the tree (IQ-TREE)…";
    } else if (index && total) {
      progressNote.textContent = "Sample " + index + " of " + total + " · " + stageLabel(stage) + "…";
    } else {
      progressNote.textContent = "Running " + stageLabel(stage) + "…";
    }
  }

  function initSamples(samples) {
    if (!samples.length) return;
    samplesBlock.hidden = false;
    samples.forEach(function (item) {
      const row = ensureRow(item.id);
      row.label = item.label || item.id;
      row.nameEl.textContent = row.label;
      renderSample(row);
    });
    progressNote.textContent = samples.length === 1
      ? "Running 1 sample…"
      : "Running " + samples.length + " samples…";
  }

  function ensureRow(id) {
    const key = String(id || "").trim();
    if (state.rows[key]) return state.rows[key];

    const li = document.createElement("li");
    li.className = "sample-row";
    const nameEl = document.createElement("span");
    nameEl.className = "sample-name";
    nameEl.textContent = key;
    const stateEl = document.createElement("span");
    stateEl.className = "sample-state";
    stateEl.textContent = "queued";
    li.appendChild(nameEl);
    li.appendChild(stateEl);
    sampleList.appendChild(li);

    state.rows[key] = { li: li, nameEl: nameEl, stateEl: stateEl, stages: {}, label: key };
    return state.rows[key];
  }

  function markSample(id, stage, status) {
    if (!SAMPLE_STAGES.includes(stage)) return;   // snippy-core / iqtree 是全体样本一起跑
    const row = ensureRow(id);
    row.stages[stage] = status;
    renderSample(row);
  }

  function renderSample(row) {
    const done = SAMPLE_STAGES.filter(function (stage) { return row.stages[stage] === "done"; }).length;
    const failed = SAMPLE_STAGES.filter(function (stage) { return row.stages[stage] === "error"; })[0];
    const running = SAMPLE_STAGES.filter(function (stage) { return row.stages[stage] === "start"; })[0];

    if (failed) {
      row.li.className = "failed";
      row.stateEl.textContent = stageLabel(failed) + " failed";
    } else if (running) {
      row.li.className = "running";
      row.stateEl.textContent = stageLabel(running) + " running";
    } else if (done === SAMPLE_STAGES.length) {
      row.li.className = "done";
      row.stateEl.textContent = "typed";
    } else {
      row.li.className = "pending";
      row.stateEl.textContent = done + "/" + SAMPLE_STAGES.length;
    }
  }

  // ----------------------------- 结束 -----------------------------
  function finish() {
    if (state.finished) return;
    state.finished = true;
    closeEvents();
    stopPolling();
    setBusy(false);
    // 任务已结束：清掉恢复标记，之后从「New analysis」回到本页时重新开始
    try { window.sessionStorage.removeItem(SESSION_KEY); } catch (error) { /* 忽略 */ }

    STAGE_ORDER.forEach(function (stage) {
      const li = stepEls[stage];
      if (!li) return;
      li.className = "done";
      li.querySelector(".step-state").textContent = "done";
    });
    Object.keys(state.rows).forEach(function (id) {
      const row = state.rows[id];
      row.li.className = "done";
      row.stateEl.textContent = "typed";
    });

    showError(progressError, "");
    progressNote.textContent = "Analysis finished. Open the tree or the variant-level report.";
    openTreeBtn.hidden = false;

    const target = TREE_PAGE + "?job=" + encodeURIComponent(state.jobId);
    openTreeBtn.onclick = function () { window.location.assign(target); };

    if (openReportBtn) {
      openReportBtn.hidden = false;
      openReportBtn.onclick = function () {
        window.open(REPORT_PAGE + "?job=" + encodeURIComponent(state.jobId), "_blank", "noopener");
      };
    }
  }

  function fail(message) {
    if (state.finished) return;
    state.finished = true;
    closeEvents();
    stopPolling();
    setBusy(false);
    try { window.sessionStorage.removeItem(SESSION_KEY); } catch (error) { /* 忽略 */ }

    const text = String(message || "The analysis failed").trim();
    showError(progressError, text);
    progressNote.textContent = "Analysis failed.";

    STAGE_ORDER.forEach(function (stage) {
      const li = stepEls[stage];
      if (li && li.className === "running") {
        li.className = "failed";
        li.querySelector(".step-state").textContent = "failed";
      }
    });
    console.warn("[evotree] job failed:", text);
  }

  // 页面关闭时释放 SSE / 轮询
  window.addEventListener("beforeunload", function () {
    closeEvents();
    stopPolling();
  });

  // 刷新 / 从其他页面回到本页时恢复任务：
  //   1. 优先用地址栏里的 ?job=<id>（可直接分享链接）
  //   2. 其次用 sessionStorage 里的最近任务
  (function resume() {
    let saved = "";
    try { saved = window.sessionStorage.getItem(SESSION_KEY) || ""; } catch (error) { saved = ""; }

    let fromUrl = "";
    try {
      fromUrl = new URLSearchParams(window.location.search).get("job") || "";
    } catch (error) { fromUrl = ""; }

    const candidate = fromUrl || saved;
    if (!candidate) return;
    lookupInput.value = candidate;
    lookupJob(candidate);
  })();
})();
