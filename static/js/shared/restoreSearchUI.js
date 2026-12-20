/**
 * restoreSearchUI.js —— 将缓存/URL 中的搜索条件回填到搜索栏 UI
 * 各列表页共用；字段名 → select option value 的映射由页面传入。
 */

/**
 * @param {Array}  conditions  当前搜索条件数组（可能为空）
 * @param {Object} reverseMap  { fieldName: optionValue }，用于反查下拉框选中项
 */
export function restoreSearchUI(conditions, reverseMap) {
  const select = document.getElementById("search-select");
  const input  = document.getElementById("search-input");
  const first  = conditions?.[0];
  if (!first) return;

  const strip = v => String(v ?? "").replace(/^%|%$/g, "");

  // 情况 A：组合条件（OR group）
  if (Array.isArray(first.group)) {
    const hit = first.group[0];
    const key = hit && reverseMap[hit.field];
    if (key) {
      select.value = key;
      input.value  = strip(hit.value);
    }
    return;
  }

  // 情况 B：单字段结构
  const key = reverseMap[first.field];
  if (key) {
    select.value = key;
    input.value  = strip(first.value);
  }
}