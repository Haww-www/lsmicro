/**
 * Filter.js —— 筛选按钮与 action 的 DOM 构建器
 * 只负责"配置 → DOM"，不含任何事件监听
 */

/**
 * 构建一个筛选单元（span + 按钮）
 * @param {{name: string}} item
 * @returns {HTMLSpanElement}
 */
export function buildFilterButton(item) {
    const span = document.createElement("span");
    span.className = "filter-elm";
    span.id = "filter-elm-" + item.name;

    const btn = document.createElement("button");
    // .filter-btn 为 BindEvent 的选择器钩子；.chip 为参考稿的按钮外观
    btn.className = "filter-btn chip";
    btn.id = "filter-btn-" + item.name;
    btn.dataset.name = item.name;
    btn.textContent = item.name;

    span.appendChild(btn);
    return span;
}

/**
 * 构建文本输入型 action（input / range 共用）
 * @private
 */
function buildTextInputEl(item, trigger, defaultPlaceholder) {
    const input = document.createElement("input");
    input.id = "filter-action-" + item.name;
    input.className = "filter-action";
    input.placeholder = item.placeholder || defaultPlaceholder;
    input.style.display = "none";
    input.dataset.trigger = trigger;
    input.dataset.searchKey = item.search_key;
    return input;
}

/**
 * 构建 select 型 action
 * @private
 */
function buildSelectEl(item) {
    const select = document.createElement("select");
    select.id = "filter-action-" + item.name;
    select.className = "filter-action";
    select.style.display = "none";
    select.dataset.trigger = "select";
    select.dataset.searchKey = item.search_key;

    (item.options || []).forEach(opt =>
        select.add(new Option(opt.label, opt.value))
    );
    return select;
}

/**
 * 根据 item.trigger 构建对应 action 元素
 * @param {{name: string, trigger: "input"|"select"|"range"|"button", search_key: string}} item
 * @returns {HTMLElement|null}
 */
export function buildActionEl(item) {
    if (item.trigger === "input")  return buildTextInputEl(item, "input", "Input " + item.name);
    if (item.trigger === "range")  return buildTextInputEl(item, "range", "Min-Max");
    if (item.trigger === "select") return buildSelectEl(item);
    if (item.trigger === "button") return null;   // 点击即生效，无 action
    return null;
}