# ============================================================
# 简单内存限流（防滥用；多进程下不精确，但可接受）
# ============================================================
import threading
import time
from collections import defaultdict, deque
from functools import wraps

from flask import request, jsonify


class _RateLimiter:
    """固定窗口限流：记录每个 key 的请求时间戳，窗口内超过 limit 即拒绝。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._hits = defaultdict(deque)

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


_rate_limiter = _RateLimiter()


def rate_limit(limit: int, window: float = 60):
    """装饰器：按来源 IP 限流，超限返回 429。"""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            key = request.remote_addr or "unknown"
            if not _rate_limiter.allow(key, limit, window):
                return jsonify({"error": "Too many requests, please try again later."}), 429
            return fn(*args, **kwargs)
        return wrapper
    return decorator