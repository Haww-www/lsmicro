/**
 * 页面状态缓存
 * @param key{string} 缓存键名
 */

export function createCache(key) {
    return {
        read() {
            try {
                const raw = sessionStorage.getItem(key);
                return raw ? JSON.parse(raw) : null;
            } catch { return null; };
        },
        write(state) {
            try {
                sessionStorage.setItem(key, JSON.stringify(state));
            } catch (e) { console.warn(e); };
        },
        clear() {
            sessionStorage.removeItem(key);
        }
    }; 
};