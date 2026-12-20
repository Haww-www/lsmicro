/**
 * Pager.js —— 分页显示
 * 只负责"把状态渲染到 DOM"，不含监听、不含请求
 */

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