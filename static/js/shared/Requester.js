/**
 * 构建请求体
 * @param conditions{object} 条件
 */
function buildRequestBody(conditions) {
    const searchConditions = [...conditions.searchConditions, ...conditions.filterConditions];

    const requestBody = {
        main_table: conditions.table,
        select_fields: conditions.field,
        conditions: searchConditions,
        page: conditions.page,
        per_page: conditions.perPage,
        order_by: conditions.orderBy
    };

    return requestBody;
};

/**
 * 发送请求，返回响应数据
 * @param conditions{object} 搜索需要的所有信息
 */
export async function request(conditions) {
    // 构建搜索条件
    const requestBody = buildRequestBody(conditions);

    // 发送请求
    const response = await fetch("/search", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(requestBody)
    });
    const result = await response.json();
    
    // 返回结果
    return result;
};