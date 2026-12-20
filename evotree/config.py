#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
config.py —— 路径、环境变量与全局常量

职责
    - 定义所有服务器本机路径（BASE_DIR / DB_DIR / UPLOAD_DIR / WORK_DIR / STATIC_DIR）
    - 读取 EVOTREE_* 环境变量，给出 pipeline 需要的默认参数
    - 提供 public_path() / public_text()：把服务器绝对路径换成页面可见的相对写法

为什么要脱敏
    报错信息和注释诊断会回传到浏览器，直接返回 /home/xxx/evotree/db/... 这类绝对路径
    会把服务器目录结构暴露给使用者。统一在这里转成 db/、work/ 这样的相对写法，
    真实绝对路径只留在服务端日志里。

页面/代码里出现的都是相对写法；真正的绝对路径只在服务端使用。
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# 本机路径
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent


def _load_local_env_file() -> None:
    """
    读取 evotree/evotree.env（如果存在）。

    部署方可以只在服务目录放一份 evotree.env，不必改 systemd/supervisor 配置。
    已存在的环境变量优先，不覆盖显式 export 或服务管理器传入的值。
    支持 KEY=VALUE、export KEY=VALUE、# 注释和成对引号。
    """
    path = BASE_DIR / "evotree.env"
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


_load_local_env_file()

UPLOAD_DIR = BASE_DIR / "uploads"      # 上传的原始文件（旧单文件字段会存成 <job_id>.fa）
WORK_DIR = BASE_DIR / "work"           # 每个任务的中间文件与阶段日志
STATIC_DIR = BASE_DIR / "static"       # 本工具的静态资源（css/、js/），由蓝图在 /tools/evotree/static 提供


def _env_path(name: str, default: Path) -> Path:
    """读取路径型环境变量；相对路径按本文件（evotree/）所在目录解析。"""
    raw = os.getenv(name)
    if not raw:
        return default
    path = Path(raw).expanduser()
    return path if path.is_absolute() else (BASE_DIR / path)


def _default_db_dir() -> Path:
    """数据库默认位置：先找 evotree/db，再回退到与 evotree 同级的 db/。"""
    local = BASE_DIR / "db"
    if local.is_dir():
        return local
    sibling = BASE_DIR.parent / "db"
    return sibling if sibling.is_dir() else local


DB_DIR = _env_path("EVOTREE_DB_DIR", _default_db_dir())

# ---------------------------------------------------------------------------
# 运行参数（环境变量，全部可选）
# ---------------------------------------------------------------------------

THREADS = int(os.getenv("EVOTREE_THREADS", "8"))
FASTANI_BIN = os.getenv("EVOTREE_FASTANI_BIN", "fastANI").strip() or "fastANI"
IQTREE_BIN = os.getenv("EVOTREE_IQTREE_BIN", "iqtree3").strip() or "iqtree3"

# 默认固定模型 GTR+G（跳过 ModelFinder）；需要自动选模型时设 EVOTREE_IQTREE_MODEL=MFP
IQTREE_MODEL = os.getenv("EVOTREE_IQTREE_MODEL", "GTR+G").strip() or "GTR+G"

# ModelFinder 选模型的准则（仅在自动选模型 MFP/TEST 时生效）：BIC / AIC / AICC / DT
IQTREE_MERIT = os.getenv("EVOTREE_IQTREE_MERIT", "BIC").strip().upper() or "BIC"

# IQ-TREE 随机种子：0 表示不传 -seed（每次随机）；>0 时固定种子，便于复现
IQTREE_SEED = int(os.getenv("EVOTREE_IQTREE_SEED", "0") or 0)

# IQ-TREE 的线程数单独控制：snippy / bwa / samtools 仍用 EVOTREE_THREADS（避免内存不足），
# 建树可以吃满 CPU —— UFBoot 的每次重抽样是独立的，并行效率接近线性
IQTREE_THREADS = int(os.getenv("EVOTREE_IQTREE_THREADS", "32"))

# UFBoot 重抽样次数：0 = 不做 bootstrap（最快，树上无支持率）；
# IQ-TREE 要求 >= 1000，因此 1~999 会被运行期夹到 1000
IQTREE_BOOT = int(os.getenv("EVOTREE_IQTREE_BOOT", "1000"))

# UFBoot + ModelFinder 时默认加 -bnni（pipeline.py 内部只在自动选模型时才生效）
IQTREE_BNNI = os.getenv("EVOTREE_IQTREE_BNNI", "1").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
}

# ---------------------------------------------------------------------------
# 其他常量
# ---------------------------------------------------------------------------

MAX_UPLOAD_BYTES = 500 * 1024 * 1024   # 单个文件 500MB 上限
# 批量上传 / 打包上传时整个请求的上限；默认 2GB，可用 EVOTREE_MAX_REQUEST_BYTES 调整
MAX_REQUEST_BYTES = int(os.getenv("EVOTREE_MAX_REQUEST_BYTES", str(2 * 1024 * 1024 * 1024)))
MAX_SAMPLES = int(os.getenv("EVOTREE_MAX_SAMPLES", "20"))   # 一次请求最多处理多少个样本

# 单次请求最多同时排队 + 运行的任务数（防止无限提交把磁盘和 CPU 占满）
MAX_ACTIVE_JOBS = int(os.getenv("EVOTREE_MAX_ACTIVE_JOBS", "5"))

# 上传目录与工作目录的保留时长（秒）：超过后由 janitor 自动删除，避免磁盘只增不减
JOB_RETENTION_SECONDS = int(os.getenv("EVOTREE_JOB_RETENTION_SECONDS", str(7 * 24 * 3600)))

# 示例任务：部署方预先跑好一个 job，把它的 32 位 hex ID 配到这里；
# 留空表示不展示示例入口。cleanup_stale_dirs() 会跳过这个目录，避免被保留期清理。
DEMO_JOB_ID = os.getenv("EVOTREE_DEMO_JOB_ID", "").strip()

# 示例原始数据包：上传页的 "Run example analysis" 会从这里读取数据，
# 走与普通上传完全相同的 mash → fastANI → snippy → snippy-core → IQ-TREE 流程。
# 默认优先使用随 evotree 一起部署的 examples/pig_farm_TH.zip，
# 其次兼容项目根目录 test/example_1/ 下的同名文件。
def _default_demo_input_package() -> Path:
    candidates = [
        BASE_DIR / "examples" / "pig_farm_TH.zip",
        BASE_DIR.parent / "test" / "example_1" / "pig_farm_TH.zip",
        BASE_DIR / "test" / "example_1" / "pig_farm_TH.zip",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


DEMO_INPUT_PACKAGE = _env_path(
    "EVOTREE_DEMO_INPUT_PACKAGE",
    _default_demo_input_package(),
)


def resolve_demo_input_package() -> Path:
    """
    返回实际可用的示例数据包。

    优先使用 EVOTREE_DEMO_INPUT_PACKAGE；如果它指向的文件不存在，
    再回退到随 evotree 部署的 examples/ 以及 test/example_1/，
    避免环境变量写错时示例按钮直接失效。
    """
    candidates = [
        DEMO_INPUT_PACKAGE,
        BASE_DIR / "examples" / "pig_farm_TH.zip",
        BASE_DIR.parent / "test" / "example_1" / "pig_farm_TH.zip",
        BASE_DIR / "test" / "example_1" / "pig_farm_TH.zip",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return DEMO_INPUT_PACKAGE


def is_demo_job(job_id: str) -> bool:
    """判断是否是受保护的示例任务。"""
    return bool(DEMO_JOB_ID) and str(job_id) == DEMO_JOB_ID


# 清理扫描的最小间隔（秒）：默认 10 小时，避免频繁遍历 uploads / work 目录
CLEANUP_INTERVAL_SECONDS = int(os.getenv("EVOTREE_CLEANUP_INTERVAL_SECONDS", str(10 * 3600)))

DEFAULT_SAMPLE_NAME = "Your sample"    # 用户没填样本名时的最后兜底
PACKAGE_SUFFIXES = (".zip",)           # 支持打包上传的压缩包格式（服务端解包）

# 上传页 / zip 解包只接受组装好的基因组（FASTA 后缀，可 .gz）
ASSEMBLY_SUFFIXES = (
    ".fasta.gz",
    ".fna.gz",
    ".fa.gz",
    ".fasta",
    ".fna",
    ".fas",
    ".fa",
)


def ensure_directories() -> None:
    """import 时创建 uploads / work，保证上传与工作目录可用。"""
    for directory in (UPLOAD_DIR, WORK_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def cleanup_stale_dirs(max_age_seconds: int | None = None) -> int:
    """
    删除 uploads / work 下超过保留时长的任务目录，返回删除的目录数。

    只在任务提交时顺手调用（见 routes._maybe_cleanup），不额外起后台线程；
    目录 CGI 出错时安静跳过，清理失败不能影响正常上传。
    """
    max_age = JOB_RETENTION_SECONDS if max_age_seconds is None else int(max_age_seconds)
    now = time.time()
    removed = 0
    for root in (UPLOAD_DIR, WORK_DIR):
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_dir():
                    continue
                # 示例任务长期保留，不参与保留期清理
                if is_demo_job(entry.name):
                    continue
                if now - entry.stat().st_mtime < max_age:
                    continue
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
            except OSError:
                continue
    return removed


# ---------------------------------------------------------------------------
# 路径脱敏（回传浏览器前使用）
# ---------------------------------------------------------------------------

def _public_roots() -> list[tuple[str, str]]:
    """
    绝对路径前缀 -> 页面上的相对前缀。

    顺序按长度倒序，保证 /a/b/work 先于 /a/b 匹配；
    DB_DIR 放在最前面，因为数据库可能被配置到 evotree/ 内部。
    """
    pairs = [
        (str(Path(DB_DIR).resolve()), "db"),
        (str(Path(WORK_DIR).resolve()), "work"),
        (str(Path(BASE_DIR).resolve()), "evotree"),
    ]
    return sorted(pairs, key=lambda item: len(item[0]), reverse=True)


def public_path(path: object) -> str:
    """
    绝对路径 -> 页面可见的相对写法：

        /srv/evotree/db/species/X/metadata.tsv   -> db/species/X/metadata.tsv
        /srv/evotree/evotree/work/<job>/core.aln     -> work/<job>/core.aln

    不在以上三个目录下时只返回文件名，避免泄露其他服务器目录。
    """
    text = str(path or "").strip()
    if not text:
        return ""
    resolved = str(Path(text).resolve())
    for root, prefix in _public_roots():
        if resolved == root:
            return prefix
        if resolved.startswith(root + os.sep):
            return prefix + "/" + Path(resolved[len(root) + 1:]).as_posix()
    return Path(text).name


def public_text(text: object) -> str:
    """把一段文本里的服务器绝对路径替换成相对写法（用于回传报错信息）。"""
    result = str(text or "")
    if not result:
        return result
    replaced = False
    for root, prefix in _public_roots():
        if root in result:
            result = result.replace(root, prefix)
            replaced = True
    # Windows 上拼出来的路径是反斜杠，统一换成正斜杠，页面里更规整
    return result.replace("\\", "/") if replaced else result
