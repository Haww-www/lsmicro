/**
 * sanitize.js —— HTML/属性转义工具
 * 供渲染层与详情页共用，避免多份重复实现。
 */

/** 转义 HTML 文本内容，防止标签注入 */
export function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, m =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
}

/** 转义 HTML 属性值 */
export function escapeAttr(s) {
  return String(s ?? "").replace(/[&"']/g, m =>
    ({ "&": "&amp;", '"': "&quot;", "'": "&#39;" }[m]));
}