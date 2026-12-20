/**
 * TableRender.js —— 表格渲染 + 分页显示
 * 表格结构与「风格参考/strain_list.html」的 .catalog-table 对齐：
 *   排名列(#) + 数据列（首列按衬线斜体「名」渲染并链接详情）+ 操作列
 * 生成的标记必须保留 BindEvent 依赖的钩子：
 *   .action-td / .menu-btn[data-row-index] / .menu
 */

import { escapeHtml } from "./sanitize.js";

/**
 * 更新分页控件显示
 * @param {number} page        当前页码
 * @param {number} totalPages  总页数
 */
export function renderPager(page, totalPages) {
  const input = document.getElementById("input");
  const total = document.getElementById("total");

  if (input) {
    input.placeholder = page;          // 显示当前页
    input.value = "";                  // 清掉上次输入
    input.max = totalPages;            // 限制范围（可选）
  }
  if (total) {
    total.textContent = totalPages;
  }
}

/**
 * 更新结果信息条（.result-meta 内的计数与区间）
 * 元素由 includes/result_meta.html 提供；缺失时静默跳过
 */
function updateMeta(result, rowCount) {
  const totalEl = document.getElementById("meta-total");
  const rangeEl = document.getElementById("meta-range");
  if (!totalEl || !rangeEl) return;

  const total = result?.total ?? 0;
  const page = result?.page ?? 1;
  const per = result?.per_page ?? 0;

  const start = total === 0 ? 0 : (page - 1) * per + 1;
  const end = total === 0 ? 0 : start + rowCount - 1;

  totalEl.textContent = Number(total).toLocaleString();
  rangeEl.textContent = `${start}–${end}`;
}

/**
 * 渲染结束后通知勾选模块（Selection.js 监听 "table-rendered" 同步复选框状态）
 * 用同步事件派发，保证浏览器绘制前就完成状态回填，不会闪烁
 */
function notifyRendered(container, rows, selectable) {
  container.dispatchEvent(new CustomEvent("table-rendered", {
    detail: { rows, selectable },
  }));
}

/**
 * 渲染表格
 * @param {HTMLElement} container  表格元素（<table id="result-table">）
 * @param {Object} result          后端响应 { data, total, page, per_page }
 * @param {Array}  columns         列配置 [{ key, label?, render?, primary?, cls? }]
 *   - primary: true  → 该列按「主名称」渲染（衬线斜体，链接到详情）；缺省取首列
 *   - cls: 额外的 td class
 * @param {Object} options
 *   - selectable: 主键字段名。传入后在最左渲染勾选列（表头 #select-page-all、
 *     行内 input.row-check[data-row-index]），并在渲染完成后派发
 *     "table-rendered" 事件（由 Selection.js 同步勾选状态）
 */
export function renderTable(container, result, columns, options = {}) {
  const rows = result?.data || [];

  // 勾选列：options.selectable 传主键字段名时启用（列表页批量下载用）
  const selectKey = options.selectable || null;
  const selectHead = selectKey
    ? `<th class="col-select"><input type="checkbox" class="row-check" id="select-page-all"
         title="Select all rows on this page" aria-label="Select all rows on this page"></th>`
    : "";

  // 菜单配置由 BindEvent 挂到表格元素上（提供详情链接目标）
  const menuConfig = container._menuConfig || {};
  const currentModule = container._currentModule || "";
  const links = menuConfig.links || [];
  const detailLink = links.find(l => l.module === currentModule) || links[0] || null;

  // 主名称列：column.primary 优先，否则首列
  let primaryIdx = columns.findIndex(c => c.primary);
  if (primaryIdx < 0) primaryIdx = 0;

  // 纯数字列 → 等宽右对齐（按当前页数据判断）
  const numericFlags = columns.map(c => {
    const vals = rows
      .map(r => r[c.key])
      .filter(v => v !== null && v !== undefined && v !== "");
    return vals.length > 0 && vals.every(v => !isNaN(Number(v)));
  });

  const totalCols = columns.length + 2 + (selectKey ? 1 : 0);   // [勾选] + 排名 + 数据 + 操作

  // ---- 表头 ----
  const headHTML = `
    <tr>
      ${selectHead}
      <th class="col-rank">#</th>
      ${columns.map((c, ci) => {
        const classes = [];
        if (ci === primaryIdx) classes.push("col-org");
        else if (numericFlags[ci]) classes.push("col-num");
        if (c.cls) classes.push(c.cls);
        return `<th${classes.length ? ` class="${classes.join(" ")}"` : ""}>${escapeHtml(c.label || c.key)}</th>`;
      }).join("")}
      <th class="col-link"></th>
    </tr>`;

  // ---- 空数据 ----
  if (rows.length === 0) {
    container.innerHTML = `<thead>${headHTML}</thead>
      <tbody><tr><td colspan="${totalCols}">No data</td></tr></tbody>`;
    container._rows = [];
    updateMeta(result, 0);
    if (selectKey) notifyRendered(container, rows, selectKey);
    return;
  }

  // ---- 表体 ----
  const bodyHTML = rows.map((row, i) => {
    const cells = columns.map((c, ci) => {
      const raw = row[c.key];
      let content = c.render ? c.render(raw, row) : escapeHtml(raw ?? "");

      const classes = [];
      if (ci === primaryIdx) classes.push("col-org");
      else if (numericFlags[ci]) classes.push("col-num");
      if (c.cls) classes.push(c.cls);

      // 主名称列：链接到详情（无可用 id 时退化为纯文本）
      if (ci === primaryIdx) {
        const id = detailLink?.target ? row[detailLink.target] : null;
        content = id
          ? `<a class="org-name" href="/${detailLink.module}/${encodeURIComponent(id)}">${content}</a>`
          : `<span class="org-name">${content}</span>`;
      }

      return `<td${classes.length ? ` class="${classes.join(" ")}"` : ""}>${content}</td>`;
    }).join("");

    return `
      <tr>
        ${selectKey ? `<td class="col-select"><input type="checkbox" class="row-check" data-row-index="${i}" aria-label="Select row ${i + 1}"></td>` : ""}
        <td class="col-rank">${String(i + 1).padStart(2, "0")}</td>
        ${cells}
        <td class="col-link action-td">
          <button class="menu-btn row-link" data-row-index="${i}" aria-haspopup="true">→</button>
          <ul class="menu" style="display:none;"></ul>
        </td>
      </tr>`;
  }).join("");

  container.innerHTML = `<thead>${headHTML}</thead><tbody>${bodyHTML}</tbody>`;

  // 把行数据挂到容器上，供 bind 用 data-row-index 反查
  container._rows = rows;
  updateMeta(result, rows.length);
  if (selectKey) notifyRendered(container, rows, selectKey);
}
