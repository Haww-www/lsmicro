export function buildPageConfig(PAGE_CONFIG, STATE_DEFAULT, session) {
    const cached  = session.read() || {};
    const urlInit = window.__URL_INIT__ || {};

    if (urlInit.reset) {
        session.clear();
        urlInit.hasParams = false;
    }

    const useUrl = urlInit.hasParams;

    const pageConfig = {
        ...PAGE_CONFIG,

        // ★ URL 参数只覆盖 searchConditions
        searchConditions: useUrl
            ? (urlInit.searchConditions || [])
            : (cached.searchConditions ?? STATE_DEFAULT.searchConditions),

        // ★ filterConditions 永远读缓存
        filterConditions: cached.filterConditions ?? STATE_DEFAULT.filterConditions,

        page:    useUrl ? 1 : (cached.page    ?? STATE_DEFAULT.page),
        perPage: cached.perPage  ?? STATE_DEFAULT.perPage,
        orderBy: cached.orderBy  ?? STATE_DEFAULT.orderBy,
    };

    session.write(pageConfig);
    return pageConfig;
}