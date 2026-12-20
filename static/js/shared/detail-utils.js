// detail-utils.js — 详情页共享工具
// 通过 ES Module 引入，供 7 个详情页复用。
// goBack 需由调用方在模块顶层暴露为 window.goBack，以兼容 detail_header.html 中的 onclick="goBack()"。

export function goBack(fallbackPath) {
    if (document.referrer && document.referrer !== '') {
        window.history.back();
    } else {
        window.location.href = fallbackPath;
    }
}

export function parseDataScript(id) {
    const el = document.getElementById(id);
    if (!el) return null;
    try {
        const rawJson = el.textContent.trim();
        if (!rawJson) return null;
        const obj = JSON.parse(rawJson);
        if (obj && typeof obj === 'object') {
            if (Array.isArray(obj.data) && obj.data.length > 0) return obj.data[0];
            return obj;
        }
        return obj;
    } catch (e) {
        console.error('Failed to parse ' + id + ':', e);
        return null;
    }
}

export function escapeCsvCell(val) {
    if (val === null || val === undefined) return '';
    let s = String(val);
    if (/[",\n\r]/.test(s)) {
        s = '"' + s.replace(/"/g, '""') + '"';
    }
    return s;
}

export function downloadBlob(filename, content, mimeType = 'application/octet-stream') {
    const blob = content instanceof Blob ? content : new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}