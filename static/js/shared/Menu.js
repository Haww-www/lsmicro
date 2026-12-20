/**
 * Menu.js —— 菜单项生成
 * 纯函数：row + 配置 → HTML 字符串，不含监听、不碰 DOM 属性
 */

import { escapeHtml, escapeAttr } from "./sanitize.js";

/** 模块默认标签 */
const MODULE_LABELS = {
  pathogens: "Pathogen",
  amr_data:  "AMR Genes",
  vf:        "Virulence Factors",
  epitope:   "Epitopes",
  ast:       "AST",
  ppi:       "PPI",
  phi:       "PHI",
  dti:       "DTI",
  amp:       "AMP",
};

/**
 * 生成一行数据的菜单 HTML
 * @param {Object} row          行数据对象
 * @param {Object} config       菜单配置 { links: [...], parents: [...] }
 * @param {string} currentModule 当前页面模块名（如 "pathogens"）
 * @returns {string}            <li>...</li> 拼接
 *
 * config 示例：
 * {
 *   links:   [ { module: "amr_data", target: "id" }, ... ],   // 用 row[target] 做 id
 *   parents: [ { module: "pathogens", target: "strain_taxon_id", label: "Pathogen" }, ... ],
 * }
 */
export function buildMenuHTML(row, config, currentModule) {
  const items = [];

  // ---- 1. 下级链接：以 row[link.target] 作为 id ----
  for (const link of config.links || []) {
    const id = row[link.target];
    if (!id) continue;

    const isCurrent = link.module === currentModule;
    const label = link.label
      || (isCurrent ? "Detail" : MODULE_LABELS[link.module])
      || link.module;

    items.push({ label, href: `/${link.module}/${id}` });
  }

  // ---- 2. 上级链接：以 row[parent.target] 作为 id ----
  for (const parent of config.parents || []) {
    const id = row[parent.target];
    if (!id) continue;

    const label = parent.label || MODULE_LABELS[parent.module] || "Parent";
    items.push({ label, href: `/${parent.module}/${id}` });
  }

  return items
    .map(it => `<li><a href="${escapeAttr(it.href)}">${escapeHtml(it.label)}</a></li>`)
    .join("");
}