/**
 * Selection.js —— 列表页「勾选下载」
 *
 * 与 TableRender.js 的勾选列（renderTable 的第 4 个参数 options.selectable）配套：
 *   - 行勾选跨页保留（按主键记账，翻页 / 改每页条数都不丢）
 *   - 表头复选框 = 勾选 / 取消「当前页」
 *   - "Select all matching" = 按当前搜索 + 筛选条件向服务端要主键（上限 maxRows）
 *   - "Download selected" = POST /download/selected，
 *     内容与 Tools → Batch Download 完全一致（同一段 SQL、同一套 CSV 列）
 *
 * 用法（列表页 <script type="module"> 内，refresh() 之前）：
 *   initSelection({ tableEl, pageConfig, module: "pathogens", idKey: "id" });
 */

const DEFAULT_MAX_ROWS = 10000;

/**
 * @param {Object} config
 * @param {HTMLElement} config.tableEl    <table id="result-table">
 * @param {Object}      config.pageConfig 页面状态对象（含 searchConditions / filterConditions）
 * @param {string}      config.module     后端 DOWNLOAD_SPECS 的键：pathogens/amr/vf/ppi/dti/epitope/amp
 * @param {string}      config.idKey      主键字段名（列表页 pageConfig 里的 id / ppi_id / dti_id）
 * @param {number}     [config.maxRows]   单次勾选上限，默认 10000（与后端 SELECTION_MAX_ROWS 一致）
 */
export function initSelection(config) {
  const {
    tableEl,
    pageConfig,
    module,
    idKey,
    maxRows = DEFAULT_MAX_ROWS,
  } = config || {};

  const bar = document.getElementById("selection-bar");
  if (!tableEl || !bar || !module || !idKey) return null;

  const el = {
    count: bar.querySelector("[data-selection-count]"),
    all: bar.querySelector("[data-selection-all]"),
    clear: bar.querySelector("[data-selection-clear]"),
    download: bar.querySelector("[data-selection-download]"),
    msg: bar.querySelector("[data-selection-msg]"),
  };

  const selected = new Map();   // 主键字符串 → true（保持勾选顺序）
  let busy = false;

  // ---------------- 基础工具 ----------------
  const rows = () => tableEl._rows || [];

  const keyOf = row => {
    const value = row?.[idKey];
    return value === null || value === undefined ? "" : String(value);
  };

  const pageKeys = () => rows().map(keyOf).filter(Boolean);

  function message(text, isError = false) {
    if (!el.msg) return;
    el.msg.textContent = text || "";
    el.msg.classList.toggle("is-error", !!isError);
  }

  /** 结果条里的匹配总数（result_meta.html 的 #meta-total，带千分位） */
  function totalCount() {
    const node = document.getElementById("meta-total");
    const n = Number(String(node?.textContent || "0").replace(/,/g, ""));
    return Number.isFinite(n) ? n : 0;
  }

  /** 把一批主键加入选中；返回因超上限被丢弃的条数 */
  function addKeys(keys) {
    let dropped = 0;
    for (const key of keys) {
      if (!key || selected.has(key)) continue;
      if (selected.size >= maxRows) {
        dropped += 1;
        continue;
      }
      selected.set(key, true);
    }
    return dropped;
  }

  /** 当前页勾选 / 取消 */
  function togglePage(on) {
    const keys = pageKeys();
    if (!on) {
      keys.forEach(key => selected.delete(key));
      return;
    }
    const dropped = addKeys(keys);
    if (dropped) message(`Selection is limited to ${maxRows.toLocaleString()} rows.`, true);
  }

  /** 同步 UI：行复选框、表头态、计数、按钮文案 */
  function sync() {
    const currentRows = rows();

    tableEl.querySelectorAll("tbody input.row-check").forEach(box => {
      const row = currentRows[Number(box.dataset.rowIndex)];
      const on = !!row && selected.has(keyOf(row));
      box.checked = on;
      const tr = box.closest("tr");
      if (tr) tr.classList.toggle("is-selected", on);
    });

    const head = document.getElementById("select-page-all");
    if (head) {
      const keys = pageKeys();
      const hit = keys.filter(key => selected.has(key)).length;
      head.checked = keys.length > 0 && hit === keys.length;
      head.indeterminate = hit > 0 && hit < keys.length;
    }

    const size = selected.size;
    if (el.count) el.count.textContent = size.toLocaleString();
    if (el.download) {
      el.download.disabled = size === 0 || busy;
      el.download.classList.toggle("is-busy", busy);
    }
    if (el.clear) el.clear.hidden = size === 0;

    updateSelectAllLabel();
  }

  /** "Select all matching" 的文案与语义（选中态可反向取消） */
  function updateSelectAllLabel() {
    if (!el.all) return;

    const total = totalCount();
    if (!total) {
      el.all.hidden = true;
      return;
    }

    el.all.hidden = false;
    const cap = Math.min(total, maxRows);
    const isAll = selected.size >= cap;

    if (isAll) {
      el.all.textContent = "Deselect all matching";
      el.all.dataset.mode = "deselect";
    } else {
      el.all.dataset.mode = "select";
      el.all.textContent = total > maxRows
        ? `Select first ${cap.toLocaleString()} of ${total.toLocaleString()} matching`
        : `Select all ${total.toLocaleString()} matching`;
    }
  }

  // ---------------- 网络 ----------------
  async function postJSON(url, payload) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    let data = null;
    try { data = await resp.json(); } catch (e) { data = null; }

    if (!resp.ok) {
      throw new Error(data?.error || data?.message || `Request failed (${resp.status})`);
    }
    return data || {};
  }

  function filenameFrom(header) {
    if (!header) return "";
    const star = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(header);
    if (star) {
      try { return decodeURIComponent(star[1].replace(/"/g, "").trim()); } catch (e) { /* fallthrough */ }
    }
    const plain = /filename="?([^";]+)"?/i.exec(header);
    return plain ? plain[1].trim() : "";
  }

  /** Select all matching：按当前条件取主键 */
  async function selectAllMatching() {
    if (el.all?.dataset.mode === "deselect") {
      selected.clear();
      message("");
      sync();
      return;
    }

    const conditions = [
      ...(pageConfig?.searchConditions || []),
      ...(pageConfig?.filterConditions || []),
    ];
    // 列表页当前的排序：带上它，「全选匹配」取到的就是列表最前面的 N 条
    const orderBy = pageConfig?.orderBy || "";

    if (el.all) el.all.disabled = true;
    message("Selecting matching rows…");

    try {
      const data = await postJSON("/download/selection-ids", { module, conditions, order_by: orderBy });

      const keys = (data.ids || []).map(String);
      const dropped = addKeys(keys);

      let note = "";
      if (data.truncated) {
        note = `Only the first ${Number(data.limit || maxRows).toLocaleString()} matching rows were selected.`;
      } else if (dropped) {
        note = `Selection is limited to ${maxRows.toLocaleString()} rows.`;
      }
      // 排序在视图上太慢时后端会退回表格顺序，这里明确告诉用户
      if (orderBy && data.ordered === false) {
        note = `${note}${note ? " " : ""}Selected in table order (sorting this filter would be too slow).`;
      }
      message(note);
      sync();
    } catch (err) {
      console.error("[selection] select all failed:", err);
      message(err?.message || "Could not select matching rows.", true);
    } finally {
      if (el.all) el.all.disabled = false;
    }
  }

  /** Download selected：一次 POST，拿 ZIP blob */
  async function downloadSelected() {
    if (busy || selected.size === 0) return;

    busy = true;
    sync();
    message(`Preparing ${selected.size.toLocaleString()} rows…`);

    try {
      const resp = await fetch("/download/selected", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ module, ids: [...selected.keys()] }),
      });

      if (!resp.ok) {
        let text = `Download failed (${resp.status})`;
        try {
          const data = await resp.json();
          if (data?.error) text = data.error;
        } catch (e) { /* 非 JSON 响应，保留默认文案 */ }
        throw new Error(text);
      }

      const blob = await resp.blob();
      const filename = filenameFrom(resp.headers.get("Content-Disposition")) || `${module}.zip`;

      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);

      message(`Downloaded ${selected.size.toLocaleString()} rows.`);
    } catch (err) {
      console.error("[selection] download failed:", err);
      message(err?.message || "Download failed, please try again.", true);
    } finally {
      busy = false;
      sync();
    }
  }

  // ---------------- 事件 ----------------
  tableEl.addEventListener("change", event => {
    const box = event.target.closest("input.row-check");
    if (!box) return;

    if (box.id === "select-page-all") {
      togglePage(box.checked);
    } else {
      const row = rows()[Number(box.dataset.rowIndex)];
      const key = keyOf(row);
      if (!key) return;

      if (box.checked) {
        const dropped = addKeys([key]);
        if (dropped) message(`Selection is limited to ${maxRows.toLocaleString()} rows.`, true);
      } else {
        selected.delete(key);
      }
    }
    sync();
  });

  // 表格每次重渲染后回填勾选状态（含空数据）
  tableEl.addEventListener("table-rendered", sync);

  el.all?.addEventListener("click", selectAllMatching);

  el.clear?.addEventListener("click", () => {
    selected.clear();
    message("");
    sync();
  });

  el.download?.addEventListener("click", downloadSelected);

  // 初始状态（表格尚未渲染时先占位）
  sync();

  return {
    keys: () => [...selected.keys()],
    size: () => selected.size,
    clear: () => { selected.clear(); sync(); },
    sync,
  };
}
