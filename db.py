# ============================================================
# 共享数据库引擎：应用启动时创建一次，所有路由复用（避免每个请求重建连接）
# ============================================================
from sqlalchemy import create_engine

from config import DATABASE

_engine_kwargs = {"pool_pre_ping": True, "pool_recycle": 3600}
if "+pymysql" in DATABASE.lower():
    # PyMySQL 的连接/读写超时，避免慢查询长期占用连接
    _engine_kwargs["connect_args"] = {
        "connect_timeout": 10,
        "read_timeout": 30,
        "write_timeout": 30,
    }

engine = create_engine(DATABASE, **_engine_kwargs)