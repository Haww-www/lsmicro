import { buildFilterButton, buildActionEl } from "./Filter.js";
import { buildMenuHTML } from "./Menu.js";

/**
 * 解析范围输入，转成 Searcher 可识别的条件
 * 支持： "700-800"  "700~800"  "700,800"  ">=700"  "<=800"  "700-"  "-800"
 * 返回：null | {field, op, value} | {group:[...], connector:"AND"}
 */
function parseRange(raw, field) {
    if (raw == null) return null;
    const text = String(raw).trim();
    if (!text) return null;

    // 单边： >=700 / <=800 / >700 / <800
    const oneSide = text.match(/^\s*(>=|<=|>|<)\s*([\d.]+)\s*$/);
    if (oneSide) {
        const [, op, num] = oneSide;
        const v = Number(num);
        if (!Number.isFinite(v)) return null;
        return { field, op, value: v };
    }

    // 双边： 700-800 / 700~800 / 700,800  （任一侧可留空）
    const twoSide = text.match(/^\s*([\d.]+)?\s*[-~,]\s*([\d.]+)?\s*$/);
    if (twoSide) {
        const [, minStr, maxStr] = twoSide;
        const sub = [];
        if (minStr) {
            const min = Number(minStr);
            if (Number.isFinite(min)) sub.push({ field, op: ">=", value: min });
        }
        if (maxStr) {
            const max = Number(maxStr);
            if (Number.isFinite(max)) sub.push({ field, op: "<=", value: max });
        }
        if (sub.length === 0) return null;
        if (sub.length === 1) return sub[0];
        return { group: sub, connector: "AND" };
    }

    return null;
}

/**
 * 绑定事件：搜索 + 筛选 + 表格菜单 + 翻页
 *
 * @param conditions  状态对象 { searchConditions, filterConditions, page, totalPages }
 * @param config      配置对象 { searchMap, filterConfig, menuConfig, currentModule }
 * @param onChange    状态变化后的回调（页面注入，负责请求 + 渲染）
 */
export function bind(conditions, config, onChange) {
    const {
        searchMap = {},
        filterConfig = [],
        menuConfig = {},
        currentModule = "",
    } = config;

    // ================================================================
    // 一、搜索
    // ================================================================
    const searcher = document.getElementById("search");

    function handleSearch() {
        const select = document.getElementById("search-select");
        const input  = document.getElementById("search-input");
        const field  = select.value;
        const value  = input.value.trim();

        const resolver = searchMap[field];
        if (typeof resolver !== "function") {
            console.warn(`No parser configured for search field "${field}"; ignoring it.`);
            return;
        }

        conditions.searchConditions = value ? resolver(value) : [];
        conditions.filterConditions = [];   // 清空筛选
        conditions.page = 1;

        onChange?.(conditions);
    }

    if (searcher) {
        searcher.addEventListener("click", (e) => {
            if (!e.target.closest("button")) return;
            handleSearch();
        });

        searcher.addEventListener("keydown", (e) => {
            if (e.key !== "Enter") return;
            e.preventDefault();
            handleSearch();
        });
    }

    // ================================================================
    // 二、筛选
    // ================================================================
    const filter = document.getElementById("filter");
    let currentBtn = null;

    filter.append(...filterConfig.map(buildFilterButton));

    function closeCurrent() {
        if (!currentBtn) return;
        const action = currentBtn
            .closest(".filter-elm")
            ?.querySelector(".filter-action");
        if (action) action.style.display = "none";
        currentBtn = null;
    }

    function openAction(btn) {
        const span = btn.closest(".filter-elm");
        let action = span.querySelector(".filter-action");

        if (!action) {
            const name = btn.dataset.name;
            const item = filterConfig.find(i => i.name === name);
            if (!item) return;
            action = buildActionEl(item);
            if (!action) return;
            span.appendChild(action);
        }

        action.style.display = "block";
        currentBtn = btn;
    }

    // ★ 改造后：根据 item 配置类型分派
    function applyFilterFromItem(item, rawValue) {
        // 1. 显式 build 回调优先
        if (typeof item.build === "function") {
            conditions.filterConditions = item.build(rawValue) || [];
        }
        // 2. 范围筛选
        else if (item.trigger === "range") {
            const cond = parseRange(rawValue, item.search_key);
            // 空 → 清空范围条件；有值 → 写入
            conditions.filterConditions = cond ? [cond] : [];
        }
        // 3. 普通 input / select
        else {
            const value = String(rawValue ?? item.fixedValue ?? "").trim();
            if (value === "") return;   // 普通筛选仍保持"空则不动"

            const op = item.op || "=";
            conditions.filterConditions = [
                { field: item.search_key, op, value },
            ];
        }

        conditions.page = 1;
        onChange?.(conditions);
    }

    function findItemByAction(action) {
        const name = action.id.replace("filter-action-", "");
        return filterConfig.find(i => i.name === name);
    }

    filter.addEventListener("click", (e) => {
        const btn = e.target.closest(".filter-btn");

        if (btn) {
            const name = btn.dataset.name;
            const item = filterConfig.find(i => i.name === name);
            if (!item) return;

            // button 类型：点击立即应用固定条件
            if (item.trigger === "button") {
                applyFilterFromItem(item);
                return;
            }

            // input / select / range：toggle 展开
            if (btn === currentBtn) { closeCurrent(); return; }
            closeCurrent();
            openAction(btn);
            return;
        }

        if (e.target.closest(".filter-elm")) return;
        closeCurrent();
    });

    // ★ 放行 range：与 input 一样支持 Enter 提交
    filter.addEventListener("keydown", (e) => {
        const action = e.target.closest(".filter-action");
        if (!action) return;

        const trigger = action.dataset.trigger;
        if (trigger !== "input" && trigger !== "range") return;
        if (e.key !== "Enter") return;

        e.preventDefault();
        const item = findItemByAction(action);
        if (item) applyFilterFromItem(item, action.value);
    });

    filter.addEventListener("change", (e) => {
        const action = e.target.closest(".filter-action");
        if (!action || action.dataset.trigger !== "select") return;

        const item = findItemByAction(action);
        if (item) applyFilterFromItem(item, action.value);
    });

    // ================================================================
    // 三、表格菜单
    // ================================================================
    const resultTable = document.getElementById("result-table");
    // 把菜单配置挂到表格元素上，供 TableRender 生成「主列详情链接」时读取
    resultTable._menuConfig = menuConfig;
    resultTable._currentModule = currentModule;
    let currentMenu = null;

    function closeMenu() {
        if (!currentMenu) return;
        currentMenu.style.display = "none";
        currentMenu = null;
    }

    /**
     * 计算菜单的 fixed 坐标：默认在按钮下方、右对齐；
     * 下方空间不足时向上展开，左右再做视口内收边。
     */
    function positionMenu(menuEl, btn) {
        const gap = 6;
        const edge = 8;

        // 先放到左上角量尺寸（菜单此时已 display:block）
        menuEl.style.top = "0px";
        menuEl.style.left = "0px";

        const btnRect = btn.getBoundingClientRect();
        const menuRect = menuEl.getBoundingClientRect();

        let top = btnRect.bottom + gap;
        if (top + menuRect.height > window.innerHeight - edge) {
            top = btnRect.top - gap - menuRect.height;
        }
        // 视口太矮时兜底到顶部
        top = Math.max(edge, Math.min(top, window.innerHeight - menuRect.height - edge));

        let left = btnRect.right - menuRect.width;
        left = Math.max(edge, Math.min(left, window.innerWidth - menuRect.width - edge));

        menuEl.style.top = `${top}px`;
        menuEl.style.left = `${left}px`;
    }

    resultTable.addEventListener("click", (e) => {
        const btn = e.target.closest(".menu-btn");
        if (btn) {
            const td = btn.closest(".action-td");
            const menuEl = td.querySelector(".menu");

            if (menuEl === currentMenu) {
                closeMenu();
                return;
            }

            closeMenu();

            if (!menuEl.innerHTML) {
                const idx = Number(btn.dataset.rowIndex);
                const row = resultTable._rows?.[idx];
                if (row) {
                    menuEl.innerHTML = buildMenuHTML(row, menuConfig, currentModule);
                }
            }

            menuEl.style.display = "block";
            positionMenu(menuEl, btn);
            currentMenu = menuEl;
            return;
        }

        if (e.target.closest(".menu")) return;
        closeMenu();
    });

    // 菜单是 fixed 定位，页面/表格一旦滚动就会与按钮脱开，直接收起
    // capture 阶段可捕获 .table-wrap 等内部滚动容器的 scroll 事件；
    // 但菜单自身滚动（内容过长）不能触发收起，否则滚不动
    function handleScroll(e) {
        if (currentMenu && e.target instanceof Node && currentMenu.contains(e.target)) return;
        closeMenu();
    }
    window.addEventListener("scroll", handleScroll, true);
    window.addEventListener("resize", closeMenu);

    document.addEventListener("click", (e) => {
        if (!currentMenu) return;
        if (e.target.closest("#result-table")) return;
        closeMenu();
    });

    // ================================================================
    // 四、翻页
    // ================================================================
    const pager = document.getElementById("pager");
    const pagerInput = document.getElementById("input");

    function goToPage(p) {
        if (!Number.isInteger(p)) return;
        if (p < 1) return;
        if (conditions.totalPages && p > conditions.totalPages) return;
        if (p === conditions.page) return;

        conditions.page = p;
        onChange?.(conditions);
    }

    pager.addEventListener("click", (e) => {
        if (e.target.closest("#prev")) {
            goToPage(conditions.page - 1);
            return;
        }
        if (e.target.closest("#next")) {
            goToPage(conditions.page + 1);
            return;
        }
    });

    pagerInput.addEventListener("keydown", (e) => {
        if (e.key !== "Enter") return;
        e.preventDefault();
        goToPage(Number(e.target.value));
    });
}