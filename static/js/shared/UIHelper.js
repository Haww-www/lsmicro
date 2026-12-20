/**
 * UIHelper.js —— 列表页表格加载/错误状态渲染
 * 各列表页共用，避免重复实现。
 */

/** 表格加载中占位 */
export function showLoading(tableEl, colCount) {
  tableEl.innerHTML = `
    <tbody>
      <tr>
        <td colspan="${colCount}" class="table-loading">
          <span>Loading...</span>
        </td>
      </tr>
    </tbody>
  `;
}

/** 表格加载失败占位 */
export function showError(tableEl, colCount, msg) {
  tableEl.innerHTML = `
    <tbody>
      <tr>
        <td colspan="${colCount}" class="table-error">
          <span>${msg || 'Failed to load data. Please try again.'}</span>
        </td>
      </tr>
    </tbody>
  `;
}