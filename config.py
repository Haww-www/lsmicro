# ============================================================
# 配置常量
# ============================================================
import os

try:
    from dotenv import load_dotenv  # 可选：读取本地 .env 文件（未安装则跳过）
    load_dotenv()
except ImportError:
    pass

# 云端部署时改成云端路径，例如 /data/LSmicro/fasta
FASTA_ROOT = r"D:\projects\LSmicro\fasta"
DNA_SUBDIRS = ["dna_1", "dna_1149615"]
PRO_SUBDIRS = ["pro_1", "pro_1149615"]

# 数据库连接串：优先读环境变量 DATABASE_URL（生产环境必须设置，见 .env.example）。
# 本地开发可回退到默认值（请勿写入真实生产密码）。
DATABASE = os.getenv(
    "DATABASE_URL",
    "mysql+pymysql://lsmicro_reader:CHANGE_ME@localhost/lsmicro",
)

# /search 与 /stats 允许查询的主表 / 视图白名单（防任意表扫描）
ALLOWED_TABLES = {
    "pathogen", "amr", "vf", "epitope", "ppi", "dti",
    "amp", "ast", "taxon_rank", "drug", "aro", "metadata", "assembly",
    # 视图（VIEW，前端页面会查询）
    "strain_detail", "amr_detail", "dti_view", "dti_detail", "vf_view", "vf_detail"
}

# 联表白名单：/search、/stats 的 joins[].table 以及 "table.column" 形式的字段
# 只允许出现在这个集合里的表，避免通过联表反射读取 schema 中的其它表。
ALLOWED_JOIN_TABLES = ALLOWED_TABLES

# 单次查询最多联表张数（防止构造大表交叉联表拖垮数据库）
MAX_JOINS = 2

# 通用查询的 MySQL 执行时间上限（毫秒）：超时由 MySQL 中止，避免慢查询长期占用连接。
# 可用环境变量 QUERY_MAX_EXECUTION_MS 调整；0 表示不限制。
QUERY_MAX_EXECUTION_MS = int(os.getenv("QUERY_MAX_EXECUTION_MS", "25000"))

# 单次下载最大记录数（超过返回 413）
MAX_DOWNLOAD_ROWS = 100_000

# 列表页「勾选下载」单次上限（勾选 / Select all matching 都不得超过）
SELECTION_MAX_ROWS = 10_000

# URL 参数 → 搜索条件映射
PAGE_URL_MAP = {
    "pathogens": {
        "path":  {"strain_taxon_id": {"field": "strain_taxon_id", "op": "=", "type": int}},
        "query": {"zoonosis":         {"field": "zoonosis",         "op": "=", "type": int}},
    },
    "amr":     {"path": {"strain_id":        {"field": "strain_id",        "op": "="}}},
    "vf":      {"path": {"strain_id":        {"field": "strain_id",        "op": "="}}},
    "epitope": {"path": {"taxon_id":         {"field": "taxon_id",         "op": "="}}},
    "ppi":     {"path": {"strain_taxon_id":  {"field": "strain_taxon_id",  "op": "="}}},
    "dti":     {"path": {"amr_id":           {"field": "amr_id",           "op": "=", "type": int}}},
}

_STATS_ALLOWED_GROUP_FIELDS = {
    "isolation_country",   # 国家（世界地图用这个）
    "strain_taxon_id",     # 物种 taxon id
    "host_common_name",    # 宿主
    "species", "genus", "family", "kingdom",
}