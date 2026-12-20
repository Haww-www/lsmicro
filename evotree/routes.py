#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
routes.py —— EvoTree 工具的 Web 层：蓝图、路由、上传落盘、异常处理

EvoTree（微生物基因组分型 + 系统发育树）在站点里以蓝图形式挂在 /tools/evotree 下，
和主站共用同一个 Flask 进程与同一个域名；本目录自带 templates / static，
页面样式对齐主站（tokens.css + head.css + evotree.css）。

本目录的其它模块：

    config.py       路径 / 环境变量 / 常量 / 路径脱敏
    annotations.py  metadata.tsv 解析、叶名匹配、结果组装
    jobs.py         内存任务表、任务快照（工作目录）、单线程任务队列、SSE 事件生成
    newick.py       Newick 叶名提取
    pipeline.py     五阶段流水线（mash → fastANI → snippy → snippy-core → IQTREE）
    templates/upload.html  上传 + 进度页（批量文件 / zip 打包 / metadata）
    templates/tree.html    建树页（?job=<id>，树渲染完成后再显示侧栏信息）
    static/css/evotree.css     本工具页面样式（复用主站设计令牌）
    static/js/upload.js    上传页脚本
    static/js/tree.js      建树页脚本

本文件提供的页面 / 接口（都带 /tools/evotree 前缀）
    GET  /tools/evotree                上传 + 进度页
    GET  /tools/evotree/tree?job=<id>  建树页（只有任务完成后才有内容）
    GET  /tools/evotree/report?job=<id> 可视化报告页（IGV；?compare=... 进入同物种比较）
    POST /tools/evotree/jobs           接收上传、创建后台任务，立即返回 job_id
    GET  /tools/evotree/jobs/<id>/events   SSE 实时推送每个阶段的状态
    GET  /tools/evotree/jobs/<id>/result   取最终结果（未完成时返回 pending + 各阶段状态）
    GET  /tools/evotree/jobs/<id>/compare  用户样本 vs 历史样本的 VCF 差异
    GET  /tools/evotree/jobs/<id>/compare/differences.vcf
                                       差异位点合成 VCF（IGV 的 “Differences only” 轨道）
    GET  /tools/evotree/jobs/<id>/compare/differences.tsv
                                       全部差异位点表（下载）
    GET  /tools/evotree/jobs/<id>/neighbors/<species>/<accession>/variants.vcf
                                       历史样本 VCF（比较模式的对照轨道）
    GET  /tools/evotree/static/<path>  蓝图自带的静态文件（css / js / vendor）

POST /jobs 的 multipart 字段（三种上传方式，任选其一）
    genomes      可重复，批量上传的组装基因组（一个文件 = 一个样本）
    package      一个 .zip 包，服务端解包后按同样规则识别样本（推荐，减少请求数）
    genome       旧的单文件字段，保留兼容
    metadata     选填，任意 .tsv / .txt / .csv 文件：sample, country, host
                 （文件名随意；zip 里带一份时也会被自动识别，显式上传的优先）
    sample_name / country / host
                 仅单个样本时生效，作为该样本的显示名 / 采集地 / 宿主
    tree_model   高级选项，选填：IQ-TREE 模型（如 MFP / GTR+G / GTR+F+I+G4 / JC）
    model_merit  高级选项，选填：ModelFinder 准则 BIC / AIC / AICC / DT（仅自动选模型时生效）
    random_seed  高级选项，选填：IQ-TREE 随机种子（正整数；留空则每次随机）

输入类型
    目前只接受「组装好的基因组」（FASTA，可 .gz）。paired reads（R1/R2）的入口
    暂时关闭：mash / fastANI 定种需要 contig 级序列，直接喂 reads 跑不出 ANI 结果。

两种运行方式
    1) 合并进主站（正式部署）：主站 web.py 里 `from evotree.routes import init_app`
       然后 `init_app(app)`；浏览器访问 http://<host>/tools/evotree
    2) 单独调试（只跑本工具）：
       cd evotree && python routes.py          # http://127.0.0.1:8000/tools/evotree
       或 flask --app routes:create_app run --host 0.0.0.0 --port 8000

详细部署、数据库结构与 metadata.tsv 格式见 README.md 与 项目总结/15_项目总结_v3.md。
"""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any

from flask import (
    Blueprint,
    Flask,
    Response,
    jsonify,
    render_template,
    request,
    send_from_directory,
    stream_with_context,
    url_for,
)
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

try:  # 与主站共用同一套 IP 限流（单独运行 evotree/routes.py 时根目录不在 sys.path，降级为不限流）
    from limiter import rate_limit
except ImportError:  # pragma: no cover - 仅独立调试模式

    def rate_limit(limit: int, window: float = 60):
        def decorator(fn):
            return fn

        return decorator


try:  # 常规启动方式：在 evotree 目录执行 python routes.py / flask --app routes:create_app run
    from annotations import (
        canonical_host,
        clean_sample_name,
        detect_ref_accession,
        is_metadata_filename,
        lookup_sample_annotation,
        normalize_country,
        parse_metadata_file,
    )
    from config import (
        ASSEMBLY_SUFFIXES,
        CLEANUP_INTERVAL_SECONDS,
        DB_DIR,
        DEMO_INPUT_PACKAGE,
        DEMO_JOB_ID,
        resolve_demo_input_package,
        JOB_RETENTION_SECONDS,
        MAX_ACTIVE_JOBS,
        MAX_REQUEST_BYTES,
        MAX_SAMPLES,
        MAX_UPLOAD_BYTES,
        PACKAGE_SUFFIXES,
        UPLOAD_DIR,
        WORK_DIR,
        cleanup_stale_dirs,
        ensure_directories,
        is_demo_job,
        public_text,
    )
    from jobs import (
        JOBS,
        active_job_count,
        get_job,
        iter_sse_events,
        job_progress,
        prune_finished,
        start_job,
    )
except ImportError:  # 作为包导入时（主站 web.py / flask --app evotree.routes:create_app run）
    from .annotations import (  # type: ignore[no-redef]
        canonical_host,
        clean_sample_name,
        detect_ref_accession,
        is_metadata_filename,
        lookup_sample_annotation,
        normalize_country,
        parse_metadata_file,
    )
    from .config import (  # type: ignore[no-redef]
        ASSEMBLY_SUFFIXES,
        CLEANUP_INTERVAL_SECONDS,
        DB_DIR,
        DEMO_INPUT_PACKAGE,
        DEMO_JOB_ID,
        resolve_demo_input_package,
        JOB_RETENTION_SECONDS,
        MAX_ACTIVE_JOBS,
        MAX_REQUEST_BYTES,
        MAX_SAMPLES,
        MAX_UPLOAD_BYTES,
        PACKAGE_SUFFIXES,
        UPLOAD_DIR,
        WORK_DIR,
        cleanup_stale_dirs,
        ensure_directories,
        is_demo_job,
        public_text,
    )
    from .jobs import (  # type: ignore[no-redef]
        JOBS,
        active_job_count,
        get_job,
        iter_sse_events,
        job_progress,
        prune_finished,
        start_job,
    )

logger = logging.getLogger("evotree.web")
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)-7s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# 蓝图：页面/接口统一挂在 /tools/evotree 下，静态文件由蓝图自己做（/tools/evotree/static/...）
bp = Blueprint(
    "evotree",
    __name__,
    url_prefix="/tools/evotree",
    template_folder="templates",
    static_folder="static",
    static_url_path="/static",
)

# 合并模式下的请求体上限（单文件大小在 _save_upload 里再单独校验）
REQUEST_BODY_LIMIT = MAX_REQUEST_BYTES + 8 * 1024 * 1024

# 高级选项校验：模型名只允许安全字符，且不能以 - 开头（避免被当成命令行参数）
_TREE_MODEL_RE = re.compile(r"^[A-Za-z0-9+._-]{1,40}$")
_MERIT_CHOICES = {"BIC", "AIC", "AICC", "DT"}
_MAX_SEED = 2147483647

ensure_directories()


# ---------------------------------------------------------------------------
# 上传落盘
# ---------------------------------------------------------------------------


def _member_name(raw: str | None) -> str:
    """
    取安全文件名：zip 内路径 / 浏览器文件名都只保留 basename。

    这样即使包里写成 ../../etc/passwd 或 /abs/path，也只会落到上传目录里的 passwd。
    """
    name = str(raw or "").replace("\\", "/").split("/")[-1].strip()
    return "" if name in ("", ".", "..") else name


def _is_assembly_name(name: str) -> bool:
    return name.lower().endswith(ASSEMBLY_SUFFIXES)


def _save_upload(storage: Any, dest: Path, limit: int = MAX_UPLOAD_BYTES) -> int:
    """
    把 Werkzeug FileStorage 保存到 dest，返回字节数。

    边读边写 .part 临时文件：写满上限立即抛 413，不会先落一整份超大文件再判断；
    失败时临时文件会被删除，不会留下半个文件。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    total = 0
    try:
        with tmp.open("wb") as handle:
            stream = storage.stream
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise RequestEntityTooLarge(
                        description=f"uploaded file exceeds the {limit // (1024 * 1024)}MB limit"
                    )
                handle.write(chunk)
        tmp.replace(dest)
        return total
    finally:
        if tmp.exists():
            with contextlib.suppress(OSError):
                tmp.unlink()


def _write_zip_member(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    target: Path,
    written: list[int],
    file_limit: int,
    total_limit: int,
) -> None:
    """
    逐字节写出解压内容，不用 ZipFile.extract（避免路径穿越）。

    同时按「实际写出的字节」检查单文件上限与整包上限：压缩包头部声明的大小
    可以被伪造，只有真实解压量才能挡住压缩炸弹。written 是跨成员共享的计数器。
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    file_bytes = 0
    with archive.open(info) as source, target.open("wb") as destination:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            file_bytes += len(chunk)
            written[0] += len(chunk)
            if file_bytes > file_limit:
                raise ValueError(
                    f"a file in the package exceeds the {file_limit // (1024 * 1024)}MB limit"
                )
            if written[0] > total_limit:
                raise ValueError(
                    "the unpacked package is too large "
                    f"(limit {total_limit // (1024 * 1024)}MB)"
                )
            destination.write(chunk)


def _looks_like_doc(name: str) -> bool:
    """zip 里的 README/LICENSE 等 .txt 说明文件不当作注释表，避免占掉唯一的候选位置。"""
    lowered = Path(name).name.lower()
    if not lowered.endswith(".txt"):
        return False   # .tsv / .csv 通常就是注释表，一律保留
    return Path(lowered).stem.startswith(("readme", "license", "licence", "changelog", "notice"))


def _pick_metadata(
    candidates: list[tuple[str, zipfile.ZipInfo]],
) -> tuple[str, zipfile.ZipInfo] | None:
    """
    从 zip 里的多个 .tsv/.txt/.csv 里挑一份注释表。

    规则：名字里带 metadata 的唯一一份优先；否则只允许出现一份候选，
    出现多份时报错，让用户只保留一个（推荐命名 metadata.tsv），避免挂错注释。
    """
    if not candidates:
        return None
    preferred = [item for item in candidates if "metadata" in item[0].lower()]
    if len(preferred) == 1:
        return preferred[0]
    if len(candidates) == 1:
        return candidates[0]
    names = ", ".join(sorted(item[0] for item in candidates))
    raise ValueError(
        "the package contains more than one annotation table (" + names + "); "
        "keep only one (naming it metadata.tsv is recommended)"
    )


def _extract_package(
    package_path: Path,
    dest_dir: Path,
) -> tuple[list[Path], Path | None]:
    """
    解压上传的 .zip，返回 (基因组文件列表, 包内自带的 metadata 文件)。

    只保留一层文件名；忽略目录、隐藏文件、__MACOSX 和无关文件（README、图片等）。
    只收集组装基因组（FASTA 后缀，见 config.ASSEMBLY_SUFFIXES）。
    注释表按扩展名识别（.tsv/.txt/.csv，文件名随意）；多份候选时见 _pick_metadata。
    解压总大小超过 MAX_REQUEST_BYTES 直接拒绝，避免压缩炸弹。
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    genome_files: list[Path] = []
    metadata_path: Path | None = None
    metadata_candidates: list[tuple[str, zipfile.ZipInfo]] = []
    declared_bytes = 0
    written = [0]   # 实际解压字节数（跨成员累计，见 _write_zip_member）

    try:
        with zipfile.ZipFile(package_path) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                name = _member_name(info.filename)
                if not name or name.startswith("."):
                    continue
                lowered = name.lower()
                if lowered.startswith("__macosx"):
                    continue

                # 先用头部声明的大小快速拒绝明显超限的包；真实解压量在写出时再卡一次
                declared_bytes += max(0, int(info.file_size or 0))
                if declared_bytes > MAX_REQUEST_BYTES:
                    raise ValueError(
                        "the unpacked package is too large "
                        f"(limit {MAX_REQUEST_BYTES // (1024 * 1024)}MB)"
                    )

                # 先只登记注释文件候选，等扫描完再决定用哪一份（可能有多份）
                if is_metadata_filename(name) and not _looks_like_doc(name):
                    metadata_candidates.append((name, info))
                    continue

                if not _is_assembly_name(name):
                    continue  # 其他文件（README、图片、校验文件、非 FASTA）直接跳过

                target = dest_dir / name
                if target.exists():
                    raise ValueError(f"duplicate file name in the package: {name}")
                _write_zip_member(
                    archive, info, target, written, MAX_UPLOAD_BYTES, MAX_REQUEST_BYTES
                )
                genome_files.append(target)

            chosen = _pick_metadata(metadata_candidates)
            if chosen is not None:
                name, info = chosen
                metadata_path = dest_dir / name
                _write_zip_member(
                    archive, info, metadata_path, written, MAX_UPLOAD_BYTES, MAX_REQUEST_BYTES
                )
    except zipfile.BadZipFile as exc:
        raise ValueError("the uploaded package is not a valid .zip file") from exc

    genome_files.sort(key=lambda item: item.name.lower())
    return genome_files, metadata_path


def _sample_label(filename: str) -> str:
    """文件名 -> 展示名：去掉 .gz 和已知扩展名（sampleA.fasta.gz -> sampleA）。"""
    name = Path(filename).name
    lowered = name.lower()
    for suffix in sorted(ASSEMBLY_SUFFIXES, key=len, reverse=True):
        if lowered.endswith(suffix):
            return name[: -len(suffix)]
    return name.rsplit(".", 1)[0] if "." in name else name


def _build_samples(
    files: list[Path],
    single_label: str = "",
) -> list[dict[str, Any]]:
    """
    把落盘文件整理成样本列表：id / label / path / country / host。

    一个组装基因组文件 = 一个样本（reads 输入暂时关闭，见文件头说明）。
    id 会作为 snippy 目录名，也就是 newick 叶名：单个样本沿用 USER_SAMPLE，批量用 USER_01…
    """
    if not files:
        raise ValueError(
            "no assembly file was found in the upload; please upload FASTA "
            "(.fa/.fasta/.fna/.fas, .gz allowed) or a .zip package"
        )

    entries: list[dict[str, Any]] = []
    for path in files:
        label = single_label if single_label and len(files) == 1 else _sample_label(path.name)
        entries.append({"label": label, "path": path})

    total = len(entries)
    for index, entry in enumerate(entries, start=1):
        entry["id"] = "USER_SAMPLE" if total == 1 else f"USER_{index:02d}"
        entry["label"] = str(entry.get("label") or f"Sample {index}")
        entry["country"] = ""
        entry["host"] = ""
        entry["path"] = str(entry["path"])
    return entries


def _apply_metadata(samples: list[dict[str, Any]], metadata_path: Path | None) -> None:
    """把 metadata 文件里的 country / host 填进样本；按「展示名」和「原始文件名」各试一次。"""
    if metadata_path is None or not metadata_path.is_file():
        return
    table = parse_metadata_file(metadata_path, "")
    if not table:
        return
    for sample in samples:
        entry = lookup_sample_annotation(table, _sample_label(sample["label"]))
        if not entry:
            entry = lookup_sample_annotation(table, Path(sample["path"]).name)
        if entry:
            sample["country"] = str(entry.get("Country") or "")
            sample["host"] = str(entry.get("Host") or "")


def _json_error(message: str, status: int = 400) -> tuple[Response, int]:
    """统一错误 JSON，前端只读 data.error。"""
    return jsonify({"error": message}), status


# 过期上传 / 工作目录的清理节流：默认至少间隔 10 小时才扫一次，避免频繁遍历目录
_last_cleanup = 0.0


def _maybe_cleanup() -> None:
    """按保留时长清理 uploads / work 下的旧任务目录（失败不影响上传）。"""
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup < CLEANUP_INTERVAL_SECONDS:
        return
    _last_cleanup = now
    try:
        removed = cleanup_stale_dirs()
        if removed:
            logger.info("cleanup: removed %d expired job directories", removed)
    except Exception:  # noqa: BLE001 - 清理失败只记录日志
        logger.warning("cleanup failed", exc_info=True)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def _advanced_options() -> dict[str, Any]:
    """
    解析上传页「高级选项」的三个字段。

    空值表示使用服务器默认值；非法值直接抛 ValueError，由调用方转成 400。
    返回的 options 会一路传到 jobs.run_job 里的 Config。
    """
    model = (request.form.get("tree_model") or "").strip()
    if model:
        if model.lower() == "custom":
            raise ValueError("enter a custom tree model name, or choose a preset")
        if model.startswith("-") or not _TREE_MODEL_RE.match(model):
            raise ValueError(
                "invalid tree model: use letters, digits and + . _ - only (max 40 characters)"
            )

    merit = (request.form.get("model_merit") or "").strip().upper()
    if merit and merit not in _MERIT_CHOICES:
        raise ValueError("model_merit must be one of BIC, AIC, AICC or DT")

    seed_text = (request.form.get("random_seed") or "").strip()
    seed = 0
    if seed_text:
        if not seed_text.isdigit():
            raise ValueError("random_seed must be a non-negative integer (leave it blank for random)")
        seed = int(seed_text)
        if seed > _MAX_SEED:
            raise ValueError(f"random_seed must be between 0 and {_MAX_SEED}")

    return {"tree_model": model, "merit": merit, "seed": seed}


def _new_job_id() -> str:
    """
    生成一个当前未被占用的 job id。

    uuid4 本身碰撞概率极低（128 位随机），这里再做一次显式检查：
    避开示例任务、内存任务表，以及 uploads / work 下已存在的目录。
    """
    while True:
        job_id = uuid.uuid4().hex
        if is_demo_job(job_id) or job_id in JOBS:
            continue
        if (UPLOAD_DIR / job_id).exists() or (WORK_DIR / job_id).exists():
            continue
        return job_id


@bp.post("/jobs")
@rate_limit(10, 3600)   # 每个来源 IP 每小时最多提交 10 个分析任务
def create_job_route() -> Any:
    """
    接收批量文件 / zip 包 / 旧的单文件请求，落盘后立即返回 job_id，后台线程异步跑 pipeline。
    """
    # 同时排队 + 运行的任务数上限：避免一个来源无限提交把磁盘和 CPU 占满
    if active_job_count() >= MAX_ACTIVE_JOBS:
        return _json_error(
            "the server is busy: too many analyses are queued, please try again later",
            429,
        )

    # 顺手清理过期目录 / 已结束任务的内存条目
    _maybe_cleanup()
    prune_finished(JOB_RETENTION_SECONDS)

    # 高级选项：树模型 / ModelFinder 准则 / 随机种子（空值回落到服务器默认）
    try:
        options = _advanced_options()
    except ValueError as exc:
        return _json_error(str(exc))

    job_id = _new_job_id()

    # 每个任务一个上传目录：批量文件、解压结果、metadata 都放在里面，出错时整体删除
    upload_root = UPLOAD_DIR / job_id

    # 单样本可选的显示名 / 采集地 / 宿主，长度限制避免超长字段进日志
    sample_name = clean_sample_name(request.form.get("sample_name"))
    country = (request.form.get("country") or "").strip()[:100]
    host = (request.form.get("host") or "").strip()[:100]

    package = request.files.get("package")
    uploaded = [item for item in request.files.getlist("genomes") if item and item.filename]
    metadata_upload = request.files.get("metadata")

    files: list[Path] = []
    metadata_path: Path | None = None

    try:
        # 方式一：打包上传（推荐，文件多时请求数从 N 降到 1）
        if package is not None and package.filename:
            if not package.filename.lower().endswith(PACKAGE_SUFFIXES):
                return _json_error("the 'package' field must be a .zip file")
            upload_root.mkdir(parents=True, exist_ok=True)
            package_path = upload_root / f"{job_id}.zip"
            _save_upload(package, package_path, limit=MAX_REQUEST_BYTES)
            files, metadata_path = _extract_package(package_path, upload_root)

        # 方式二：批量选择多个文件（一个请求带多个 multipart part）
        elif uploaded:
            if len(uploaded) > MAX_SAMPLES:
                return _json_error(
                    f"too many files: at most {MAX_SAMPLES} samples per request"
                )
            upload_root.mkdir(parents=True, exist_ok=True)
            for storage in uploaded:
                name = _member_name(storage.filename)
                if not name:
                    continue
                if not _is_assembly_name(name):
                    raise ValueError(
                        "only assembly files are accepted "
                        f"(.fa/.fasta/.fna/.fas, .gz allowed): {name}"
                    )
                dest = upload_root / name
                if dest.exists():
                    raise ValueError(f"duplicate file name: {name}")
                _save_upload(storage, dest)
                files.append(dest)

        # 方式三：旧的单文件字段，保持兼容
        else:
            legacy = request.files.get("genome")
            if legacy is None or not legacy.filename:
                return _json_error(
                    "no file uploaded: use 'genomes' (multiple files), 'package' (.zip) "
                    "or 'genome' (legacy single file)"
                )
            upload_root.mkdir(parents=True, exist_ok=True)
            if not _is_assembly_name(legacy.filename):
                raise ValueError(
                    "only assembled genomes are accepted "
                    f"(.fa/.fasta/.fna/.fas, .gz allowed): {legacy.filename}"
                )
            dest = upload_root / f"{job_id}.fa"
            _save_upload(legacy, dest)
            files.append(dest)

        # 显式上传的 metadata 优先于 zip 里的同名文件
        if metadata_upload is not None and metadata_upload.filename:
            name = _member_name(metadata_upload.filename)
            if not is_metadata_filename(name):
                raise ValueError(
                    "metadata file must be a .tsv, .txt or .csv file (any file name is fine)"
                )
            metadata_path = upload_root / name
            _save_upload(metadata_upload, metadata_path, limit=MAX_REQUEST_BYTES)

        samples = _build_samples(files, single_label=sample_name)
        if len(samples) > MAX_SAMPLES:
            raise ValueError(f"too many samples: at most {MAX_SAMPLES} per request")

        _apply_metadata(samples, metadata_path)

        # 旧表单字段：只有单样本时才有意义，且不覆盖 metadata 里已给的注释
        if len(samples) == 1:
            if country and not samples[0]["country"]:
                samples[0]["country"] = country
            if host and not samples[0]["host"]:
                samples[0]["host"] = host

    except ValueError as exc:  # 用户输入 / 压缩包内容有问题
        shutil.rmtree(upload_root, ignore_errors=True)
        return _json_error(str(exc))
    except Exception:
        shutil.rmtree(upload_root, ignore_errors=True)
        raise

    start_job(job_id, samples, options=options)
    logger.info(
        "created job %s | samples=%d | files=%s",
        job_id,
        len(samples),
        ", ".join(Path(sample["path"]).name for sample in samples),
    )
    return jsonify({"job_id": job_id})


@bp.post("/examples/run")
@rate_limit(10, 3600)
def run_example_route() -> Any:
    """
    把预置示例数据重新跑一遍：随机生成 job id，走与普通上传完全相同的队列和流水线。
    与固定 DEMO_JOB_ID 的预计算结果互不影响：这个任务失败或被清理都不影响示例按钮。
    """
    example_package = resolve_demo_input_package()
    if not example_package.is_file():
        logger.warning(
            "example input package not found (configured=%s, resolved=%s)",
            DEMO_INPUT_PACKAGE,
            example_package,
        )
        return _json_error(
            "the example dataset is not available on this server: "
            f"{public_text(example_package)}; set EVOTREE_DEMO_INPUT_PACKAGE "
            "to the example zip file",
            503,
        )

    if active_job_count() >= MAX_ACTIVE_JOBS:
        return _json_error(
            "the server is busy: too many analyses are queued, please try again later",
            429,
        )

    _maybe_cleanup()
    prune_finished(JOB_RETENTION_SECONDS)

    try:
        options = _advanced_options()
    except ValueError as exc:
        return _json_error(str(exc))

    job_id = _new_job_id()
    upload_root = UPLOAD_DIR / job_id

    try:
        files, metadata_path = _extract_package(example_package, upload_root)
        samples = _build_samples(files)
        if len(samples) > MAX_SAMPLES:
            raise ValueError(f"too many samples: at most {MAX_SAMPLES} per request")
        _apply_metadata(samples, metadata_path)
    except ValueError as exc:
        shutil.rmtree(upload_root, ignore_errors=True)
        return _json_error(str(exc))
    except Exception:
        shutil.rmtree(upload_root, ignore_errors=True)
        raise

    start_job(job_id, samples, options=options)
    logger.info(
        "created example job %s | samples=%d | source=%s",
        job_id,
        len(samples),
        example_package.name,
    )
    return jsonify({"job_id": job_id})


@bp.get("/jobs/<job_id>")
def job_status_route(job_id: str) -> Any:
    """
    轻量任务状态查询：上传页用 job ID 找回任务时使用。

    只返回状态和阶段，不返回树数据；完成的任务由前端跳转到建树页，
    再由 `/jobs/<id>/result` 取完整结果。
    """
    job = get_job(job_id)
    if job is None:
        return _json_error(f"job_id not found: {job_id}", 404)

    if job.get("error"):
        state = "error"
    elif job.get("result") is not None:
        state = "done"
    elif job.get("finished"):
        state = "finished"
    else:
        state = str(job.get("state") or "queued")

    return jsonify(
        {
            "job_id": job_id,
            "state": state,
            "finished": bool(job.get("finished")),
            "error": job.get("error"),
            "stages": job_progress(job),
            "created": job.get("created"),
        }
    )


@bp.get("/jobs/<job_id>/events")
def job_events_route(job_id: str) -> Any:
    """SSE 进度流；事件拼接与心跳细节见 jobs.iter_sse_events()。"""
    job = get_job(job_id)
    if job is None:
        return _json_error(f"job_id not found: {job_id}", 404)

    response = Response(
        stream_with_context(iter_sse_events(job)),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 关闭 nginx 缓冲，事件能立刻到达
        },
    )
    return response


def _fill_ref_accessions(result: dict[str, Any]) -> dict[str, Any]:
    """
    给旧任务快照补 ref_accession。

    新任务的 build_result_payload 已经按 db/ref_genome_list.tsv 填过；
    升级前完成的任务没有这个字段，页面读取结果时再查一次清单即可。
    """
    def fill(payload: dict[str, Any]) -> None:
        if str(payload.get("ref_accession") or "").strip():
            return
        species = str(payload.get("species") or "").strip()
        if not species:
            return
        accession = detect_ref_accession(species)
        if accession:
            payload["ref_accession"] = accession

    fill(result)
    for tree in result.get("trees") or []:
        if isinstance(tree, dict):
            fill(tree)
    return result


def _job_tree_for_species(result: dict[str, Any], species: str) -> dict[str, Any] | None:
    """在结果里找某个物种对应的树；旧任务没有 trees 时把顶层结果当成唯一一棵树。"""
    trees = result.get("trees")
    candidates = trees if isinstance(trees, list) and trees else [result]
    for tree in candidates:
        if isinstance(tree, dict) and str(tree.get("species") or "") == species:
            return tree
    return None


# ---------------------------------------------------------------------------
# 样本注释覆盖：建树完成后，允许用户改正 upload 时填错的 Host / Country / label
#
# 原始注释来自 metadata.tsv，落盘在任务快照里；这里的覆盖表单独存一份
# work/<job_id>/annotations.json，读取结果时合并，删除文件即恢复上传时的注释。
# ---------------------------------------------------------------------------
_ANNOTATION_FILE_NAME = "annotations.json"
_ANNOTATION_VERSION = 1
_ANNOTATION_JOB_RE = re.compile(r"^[0-9a-f]{32}$")
_ANNOTATION_LIMITS = {"Host": 64, "Country": 80, "label": 60}
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _annotation_file(job_id: str) -> Path | None:
    """任务目录下的覆盖文件；job_id 不合法时返回 None，避免拼路径时逃出 work 目录。"""
    if not _ANNOTATION_JOB_RE.fullmatch(str(job_id or "")):
        return None
    return WORK_DIR / job_id / _ANNOTATION_FILE_NAME


def _load_annotation_overrides(job_id: str) -> dict[str, Any]:
    empty: dict[str, Any] = {"version": _ANNOTATION_VERSION, "trees": {}}
    path = _annotation_file(job_id)
    if path is None or not path.is_file():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("annotations.json 无法解析，忽略覆盖：%s", path)
        return empty
    if not isinstance(data, dict) or not isinstance(data.get("trees"), dict):
        return empty
    return data


def _save_annotation_overrides(job_id: str, data: dict[str, Any]) -> bool:
    """原子写：先写临时文件再 replace，避免半截文件；目录不存在时创建。"""
    path = _annotation_file(job_id)
    if path is None:
        return False
    trees = data.get("trees") if isinstance(data, dict) else None
    has_changes = any(
        isinstance(changes, dict) and changes
        for changes in (trees or {}).values()
    ) if isinstance(trees, dict) else False
    try:
        if not has_changes:
            # 全部回滚：直接删文件，任务目录回到"与上传时一致"的状态
            path.unlink(missing_ok=True)
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError as exc:
        logger.warning("annotations.json 写入失败：%s (%s)", path, exc)
        return False


def _clean_annotation_text(value: Any, limit: int) -> str:
    """去掉控制字符、折叠成单行并截断；前端也会限制，这里是服务端兜底。"""
    text = _CONTROL_CHARS.sub("", str(value if value is not None else ""))
    text = text.replace("\r", " ").replace("\n", " ").strip()
    return text[:limit]


def _apply_annotation_overrides(result: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """
    把覆盖表合并进结果的 metadata，返回**副本**。

    合并只在副本上做：job["result"] 是内存里的原始结果，删覆盖后必须能回到上传时的值。
    只复制 metadata 字典，newick 等大字段仍然共享引用。
    """
    tree_overrides = overrides.get("trees") if isinstance(overrides, dict) else None
    if not isinstance(tree_overrides, dict) or not tree_overrides:
        return result

    patched = dict(result)
    if isinstance(result.get("metadata"), dict):
        patched["metadata"] = copy.deepcopy(result["metadata"])
    trees = result.get("trees")
    if isinstance(trees, list) and trees:
        copied_trees: list[Any] = []
        for tree in trees:
            if not isinstance(tree, dict):
                copied_trees.append(tree)
                continue
            tree_copy = dict(tree)
            if isinstance(tree.get("metadata"), dict):
                tree_copy["metadata"] = copy.deepcopy(tree["metadata"])
            copied_trees.append(tree_copy)
        patched["trees"] = copied_trees

    for species, changes in tree_overrides.items():
        if not isinstance(changes, dict) or not changes:
            continue
        targets: list[dict[str, Any]] = []
        patched_trees = patched.get("trees")
        if isinstance(patched_trees, list) and patched_trees:
            targets = [
                tree for tree in patched_trees
                if isinstance(tree, dict) and str(tree.get("species") or "") == species
            ]
        elif str(patched.get("species") or "") == species:
            targets = [patched]
        for tree in targets:
            metadata = tree.get("metadata")
            if not isinstance(metadata, dict):
                continue
            for leaf, fields in changes.items():
                entry = metadata.get(leaf)
                if not isinstance(entry, dict) or not isinstance(fields, dict):
                    continue
                for key in ("Host", "Country", "label"):
                    if key in fields:
                        entry[key] = fields[key]

    # 单物种任务：顶层 metadata 是同一份数据的镜像，一并更新，避免旧读者看到旧值
    mirrored = patched.get("metadata")
    patched_trees = patched.get("trees")
    if isinstance(mirrored, dict) and isinstance(patched_trees, list) and len(patched_trees) == 1:
        only_species = str(patched_trees[0].get("species") or "")
        for species, changes in tree_overrides.items():
            if species != only_species:
                continue
            for leaf, fields in changes.items():
                entry = mirrored.get(leaf)
                if not isinstance(entry, dict) or not isinstance(fields, dict):
                    continue
                for key in ("Host", "Country", "label"):
                    if key in fields:
                        entry[key] = fields[key]
    return patched


def _annotation_metadata(result: dict[str, Any], species: str) -> dict[str, Any]:
    tree = _job_tree_for_species(result, species)
    if isinstance(tree, dict) and isinstance(tree.get("metadata"), dict):
        return tree["metadata"]
    return {}


@bp.post("/jobs/<job_id>/annotations")
@rate_limit(60, 60)   # 手改注释是人工操作，每分钟 60 次足够
def job_annotations_route(job_id: str) -> Any:
    """
    修改若干样本的注释；返回该物种合并后的完整 metadata，前端据此重绘图例。

    body: {"species": "Escherichia coli",
           "updates": {"sampleA": {"host": "Human", "country": "USA", "label": "sampleA"}}}
    """
    if is_demo_job(job_id):
        return _json_error("demo job annotations are read-only", 403)
    job = get_job(job_id)
    if job is None:
        return _json_error(f"job_id not found: {job_id}", 404)
    if job["error"]:
        return _json_error(str(job["error"]), 409)
    result = job["result"]
    if result is None:
        return _json_error("job is still running", 409)

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_error("expected a JSON object")
    species = str(body.get("species") or "").strip()
    updates = body.get("updates")
    if not species or not isinstance(updates, dict) or not updates:
        return _json_error("species and updates are required")
    if len(updates) > MAX_SAMPLES:
        return _json_error(f"too many updates (max {MAX_SAMPLES})")

    metadata = _annotation_metadata(result, species)
    if not metadata:
        return _json_error(f"species not found in this job: {species}", 404)

    cleaned: dict[str, dict[str, str]] = {}
    for leaf, fields in updates.items():
        entry = metadata.get(leaf)
        if not isinstance(entry, dict):
            return _json_error(f"unknown sample: {leaf}")
        if entry.get("isReference"):
            return _json_error(f"reference genome cannot be annotated: {leaf}")
        if not entry.get("isUser"):
            # 库里的参考/背景基因组不属于用户数据，只读
            return _json_error(f"only your uploaded samples can be edited: {leaf}")
        if not isinstance(fields, dict):
            return _json_error(f"invalid annotation for {leaf}")
        item: dict[str, str] = {}
        if "host" in fields:
            item["Host"] = canonical_host(_clean_annotation_text(fields.get("host"), _ANNOTATION_LIMITS["Host"]))
        if "country" in fields:
            item["Country"] = normalize_country(_clean_annotation_text(fields.get("country"), _ANNOTATION_LIMITS["Country"]))
        if "label" in fields:
            item["label"] = _clean_annotation_text(fields.get("label"), _ANNOTATION_LIMITS["label"])
        if not item:
            return _json_error(f"nothing to update for {leaf}")
        cleaned[leaf] = item

    overrides = _load_annotation_overrides(job_id)
    bucket = overrides.setdefault("trees", {}).setdefault(species, {})
    for leaf, item in cleaned.items():
        merged = dict(bucket.get(leaf) or {})
        merged.update(item)
        bucket[leaf] = merged
    overrides["version"] = _ANNOTATION_VERSION
    overrides["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    if not _save_annotation_overrides(job_id, overrides):
        return _json_error("failed to save annotations", 500)

    merged_result = _apply_annotation_overrides(result, overrides)
    counts = {
        name: len(changes)
        for name, changes in overrides["trees"].items()
        if isinstance(changes, dict) and changes
    }
    return jsonify({
        "metadata": _annotation_metadata(merged_result, species),
        "overrides": counts,
    })


@bp.delete("/jobs/<job_id>/annotations")
def job_annotations_reset_route(job_id: str) -> Any:
    """删除本任务的注释覆盖（不传 species 则整份清空），返回恢复后的 metadata。"""
    if is_demo_job(job_id):
        return _json_error("demo job annotations are read-only", 403)
    job = get_job(job_id)
    if job is None:
        return _json_error(f"job_id not found: {job_id}", 404)
    result = job["result"] or {}

    species = str(request.args.get("species") or "").strip()
    overrides = _load_annotation_overrides(job_id)
    trees = overrides.setdefault("trees", {})
    if species:
        trees.pop(species, None)
    else:
        trees.clear()
    overrides["version"] = _ANNOTATION_VERSION
    overrides["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    if not _save_annotation_overrides(job_id, overrides):
        return _json_error("failed to save annotations", 500)

    if species:
        counts = {
            name: len(changes)
            for name, changes in trees.items()
            if isinstance(changes, dict) and changes
        }
        return jsonify({
            "metadata": _annotation_metadata(result, species),
            "overrides": counts,
        })
    return jsonify({"metadata": {}, "overrides": {}})


@bp.get("/jobs/<job_id>/result")
def job_result_route(job_id: str) -> Any:
    """
    获取结果：pending / 失败消息 / 成功结果 + metadata。

    pending 时附带「各阶段最新状态」：前端即使拿不到 SSE
    （代理断开、浏览器限制等），也能靠轮询把进度条和树补齐。
    这里只回传 stage/status，不回传事件里的 newick 等大字段，避免反复轮询传输大内容。
    """
    job = get_job(job_id)
    if job is None:
        return _json_error(f"job_id not found: {job_id}", 404)

    if job["error"]:
        return jsonify({"error": job["error"]})

    result = job["result"]
    if result is None:
        return jsonify({"error": "pending", "stages": job_progress(job)})

    # run_job 里已经用 annotations.build_result_payload 补过 metadata；
    # 旧快照可能缺 ref_accession，这里按清单补一次
    result = _fill_ref_accessions(result)
    # 建树后用户改过的注释优先（work/<job_id>/annotations.json）
    overrides = _load_annotation_overrides(job_id)
    if overrides.get("trees"):
        result = _apply_annotation_overrides(result, overrides)
        result["annotation_overrides"] = {
            name: len(changes)
            for name, changes in overrides["trees"].items()
            if isinstance(changes, dict) and changes
        }
    return jsonify(result)


# ---------------------------------------------------------------------------
# 可视化报告：页面 + 只读数据接口（IGV.js 读取参考 FASTA / VCF / BAM）
# ---------------------------------------------------------------------------

_JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _first_fasta_contig(path: Path) -> str:
    """取 FASTA 第一条序列的名字，给 IGV 做初始 locus。"""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.startswith(">"):
                    name = line[1:].strip().split()
                    return name[0] if name else ""
    except OSError:
        pass
    return ""


def _reference_fasta(species: str) -> Path:
    """<db>/species/<species>/ref/ref.fa —— 与流水线使用的参考一致。"""
    return DB_DIR / "species" / species / "ref" / "ref.fa"


def _sample_folder(job_id: str, sample_id: str) -> Path:
    """用户样本目录：work/<job_id>/<sample_id>/（snippy 的输出目录）。"""
    return WORK_DIR / job_id / sample_id


def _sample_file(folder: Path, candidates: list[str]) -> str:
    for name in candidates:
        if (folder / name).is_file():
            return name
    return ""


def _neighbor_vcf_file(species: str, accession: str) -> Path | None:
    """db/species/<species>/snippy_samples/<accession>/<accession>.vcf（历史样本）。"""
    folder = DB_DIR / "species" / species / "snippy_samples" / accession
    if not folder.is_dir():
        return None

    name = _sample_file(folder, [f"{accession}.vcf", "snps.vcf"])
    if not name:
        any_vcf = sorted(folder.glob("*.vcf"))
        name = any_vcf[0].name if any_vcf else ""
    return folder / name if name else None


def _user_vcf_file(job_id: str, sample_id: str) -> Path | None:
    """work/<job_id>/<sample_id>/<sample_id>.vcf（用户样本）。"""
    folder = _sample_folder(job_id, sample_id)
    if not folder.is_dir():
        return None

    name = _sample_file(folder, [f"{sample_id}.vcf", "snps.vcf"])
    if not name:
        any_vcf = sorted(folder.glob("*.vcf"))
        name = any_vcf[0].name if any_vcf else ""
    return folder / name if name else None


def _read_vcf_variants(path: Path) -> dict[tuple[str, int, str], str]:
    """把单样本 VCF 读成 {(chrom, pos, ref): alt}；只保留有 ALT 的记录。"""
    variants: dict[tuple[str, int, str], str] = {}
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line or line.startswith("#"):
                continue
            fields = line.rstrip("\r\n").split("\t")
            if len(fields) < 5:
                continue
            chrom, pos, ref, alt = fields[0], fields[1], fields[3], fields[4]
            if not alt or alt == ".":
                continue
            try:
                position = int(pos)
            except ValueError:
                continue
            variants[(chrom, position, ref.upper())] = alt.upper()
    return variants


def _compare_variant_sets(
    user_variants: dict[tuple[str, int, str], str],
    neighbor_variants: dict[tuple[str, int, str], str],
) -> dict[str, Any]:
    """
    比较两个样本相对同一参考的变异。

    两边都有的位点：ALT 相同算 shared，不同算 different_alt；
    只有一边有的位点：另一边视为参考等位基因（user_only / neighbor_only）。
    """
    differences: list[dict[str, Any]] = []
    shared = 0
    user_only = 0
    neighbor_only = 0
    different_alt = 0

    for key, user_alt in user_variants.items():
        chrom, pos, ref = key
        neighbor_alt = neighbor_variants.get(key)
        if neighbor_alt is None:
            user_only += 1
            differences.append(
                {
                    "chrom": chrom, "pos": pos, "ref": ref,
                    "user": user_alt, "neighbor": ref, "kind": "user_only",
                }
            )
        elif neighbor_alt == user_alt:
            shared += 1
        else:
            different_alt += 1
            differences.append(
                {
                    "chrom": chrom, "pos": pos, "ref": ref,
                    "user": user_alt, "neighbor": neighbor_alt, "kind": "different",
                }
            )

    for key, neighbor_alt in neighbor_variants.items():
        if key in user_variants:
            continue
        chrom, pos, ref = key
        neighbor_only += 1
        differences.append(
            {
                "chrom": chrom, "pos": pos, "ref": ref,
                "user": ref, "neighbor": neighbor_alt, "kind": "neighbor_only",
            }
        )

    differences.sort(key=lambda item: (item["chrom"], item["pos"]))
    differing = user_only + neighbor_only + different_alt
    return {
        "compared_sites": len(user_variants) + len(neighbor_variants) - shared - different_alt,
        "differing_sites": differing,
        "shared_sites": shared,
        "user_only": user_only,
        "neighbor_only": neighbor_only,
        "different_alt": different_alt,
        "differences": differences,
    }


def _comparison_context(
    job_id: str, species: str, sample_id: str, accession: str
) -> tuple[dict[str, Any] | None, tuple[Response, int] | None]:
    """
    校验任务 / 物种 / 样本并计算两个 VCF 的差异。

    三个比较接口（摘要、合成 VCF、TSV）共用；失败时返回 (None, 错误响应)。
    """
    if not _JOB_ID_RE.match(job_id):
        return None, _json_error("invalid job id", 400)

    job = get_job(job_id)
    if job is None:
        return None, _json_error(f"job_id not found: {job_id}", 404)
    if job.get("error"):
        return None, _json_error(str(job["error"]), 409)

    result = job.get("result")
    if result is None:
        return None, _json_error("pending", 409)
    _fill_ref_accessions(result)

    if not (
        _SAFE_ID_RE.match(species)
        and _SAFE_ID_RE.match(sample_id)
        and _SAFE_ID_RE.match(accession)
    ):
        return None, _json_error("invalid species, sample or accession", 400)

    tree = _job_tree_for_species(result, species)
    if tree is None:
        return None, _json_error(f"species not found in this job: {species}", 404)

    user_ids: set[str] = set()
    for item in tree.get("user_samples") or []:
        if isinstance(item, dict):
            value = str(item.get("id") or "").strip()
        elif isinstance(item, str):
            value = item.strip()
        else:
            value = ""
        if value:
            user_ids.add(value)
    if not user_ids and result.get("user_sample"):
        user_ids = {str(result["user_sample"])}
    if sample_id not in user_ids:
        return None, _json_error(f"sample not found in this species: {sample_id}", 404)

    user_vcf = _user_vcf_file(job_id, sample_id)
    neighbor_vcf = _neighbor_vcf_file(species, accession)
    if user_vcf is None:
        return None, _json_error(f"VCF not found for your sample: {sample_id}", 404)
    if neighbor_vcf is None:
        return None, _json_error(f"VCF not found for comparison genome: {accession}", 404)

    return _compare_variant_sets(
        _read_vcf_variants(user_vcf),
        _read_vcf_variants(neighbor_vcf),
    ), None


_VCF_INFO_UNSAFE_RE = re.compile(r"[\s,;=]+")


def _vcf_info_value(value: object) -> str:
    """INFO 字段里不能出现空格 / 逗号 / 分号 / 等号；多等位基因写成 A/T。"""
    text = _VCF_INFO_UNSAFE_RE.sub("/", str(value or ".")).strip("/")
    return text or "."


def _difference_vcf(differences: list[dict[str, Any]]) -> str:
    """
    把差异位点写成一份只含差异的 VCF（IGV 的 “Differences only” 轨道）。

    ALT 用两边实际出现的等位基因：user_only 只有用户的 ALT，neighbor_only 只有
    对照基因组的 ALT，different 则两个都列出；KIND 写在 INFO 里供前端着色。
    """
    lines = [
        "##fileformat=VCFv4.2",
        "##source=EvoTree",
        '##INFO=<ID=KIND,Number=1,Type=String,Description="user_only | neighbor_only | different">',
        '##INFO=<ID=USER,Number=1,Type=String,Description="Allele in your sample (reference if absent)">',
        '##INFO=<ID=NEIGHBOR,Number=1,Type=String,Description="Allele in the comparison genome (reference if absent)">',
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO",
    ]
    for item in differences:
        ref = str(item.get("ref") or "").upper()
        user = str(item.get("user") or "").upper()
        neighbor = str(item.get("neighbor") or "").upper()
        alts: list[str] = []
        for allele in (user, neighbor):
            if allele and allele not in (ref, ".", "*") and allele not in alts:
                alts.append(allele)
        if not alts:
            continue
        info = "KIND={};USER={};NEIGHBOR={}".format(
            _vcf_info_value(item.get("kind")),
            _vcf_info_value(user),
            _vcf_info_value(neighbor),
        )
        lines.append(
            "\t".join(
                [
                    str(item.get("chrom") or ""),
                    str(item.get("pos") or ""),
                    ".",
                    ref,
                    ",".join(alts),
                    ".",
                    ".",
                    info,
                ]
            )
        )
    return "\n".join(lines) + "\n"


@bp.get("/report")
def report_page() -> Any:
    """可视化报告页；用 ?job=<job_id> 指定任务。/tools/evotree/report"""
    job_id = str(request.args.get("job") or "")
    return render_template(
        "report.html",
        api_base=url_for("evotree.upload_page"),
        tree_url=url_for("evotree.tree_page"),
        report_url=url_for("evotree.report_page"),
        is_demo=is_demo_job(job_id),
    )


@bp.get("/jobs/<job_id>/report-data")
def job_report_data_route(job_id: str) -> Any:
    """
    报告页的元数据：有哪些物种 / 样本、每个样本能用的轨道（VCF / BAM）和参考序列。

    只读，不触发任何分析；文件是否存在的判断也在这一步完成，
    前端据此决定要不要显示 BAM 轨道。
    """
    job = get_job(job_id)
    if job is None:
        return _json_error(f"job_id not found: {job_id}", 404)
    if job.get("error"):
        return _json_error(str(job["error"]), 409)

    result = job.get("result")
    if result is None:
        return jsonify({"pending": True, "stages": job_progress(job)})

    # 旧快照可能没有 ref_accession：按 db/ref_genome_list.tsv 补齐
    _fill_ref_accessions(result)

    # 多物种任务有 trees；旧任务只有单棵树，用顶层字段补一份
    trees = result.get("trees") or [
        {
            "species": result.get("species"),
            "ref_accession": result.get("ref_accession"),
            "user_samples": result.get("user_samples")
            or [{"id": result.get("user_sample"), "label": result.get("user_sample")}],
        }
    ]

    samples: list[dict[str, Any]] = []
    species_order: list[str] = []
    for tree in trees:
        species = str(tree.get("species") or "").strip()
        if not species:
            continue
        if species not in species_order:
            species_order.append(species)

        ref_path = _reference_fasta(species)
        ref_contig = _first_fasta_contig(ref_path) if ref_path.is_file() else ""
        # 结果构建 / 旧快照补齐时已写入 ref_accession
        accession = str(tree.get("ref_accession") or "").strip()

        for item in tree.get("user_samples") or []:
            sample_id = str(item.get("id") or "").strip()
            if not sample_id:
                continue
            folder = _sample_folder(job_id, sample_id)
            has_folder = folder.is_dir()

            vcf_name = _sample_file(
                folder, [f"{sample_id}.vcf", "snps.vcf"]
            ) if has_folder else ""
            if not vcf_name and has_folder:
                any_vcf = sorted(folder.glob("*.vcf"))
                vcf_name = any_vcf[0].name if any_vcf else ""

            bam_name = _sample_file(folder, ["snps.bam", "alignment.bam"]) if has_folder else ""
            bai_name = _sample_file(
                folder, ["snps.bam.bai", "alignment.bam.bai"]
            ) if has_folder else ""

            files: dict[str, Any] = {
                "vcf": url_for(
                    "evotree.job_sample_vcf", job_id=job_id, sample_id=sample_id
                ) if vcf_name else None,
                "bam": url_for(
                    "evotree.job_sample_bam", job_id=job_id, sample_id=sample_id
                ) if bam_name else None,
                "bai": url_for(
                    "evotree.job_sample_bai", job_id=job_id, sample_id=sample_id
                ) if bai_name else None,
                "has_bam_index": bool(bam_name and bai_name),
            }

            samples.append(
                {
                    "id": sample_id,
                    "label": str(item.get("label") or sample_id),
                    "species": species,
                    "ani": item.get("ani"),
                    "snps": item.get("snps"),
                    "reference": {
                        "accession": accession,
                        "contig": ref_contig,
                        "fasta_url": url_for(
                            "evotree.job_reference_fasta", job_id=job_id, species=species
                        ) if ref_path.is_file() else None,
                    },
                    "files": files,
                }
            )

    return jsonify(
        {
            "job_id": job_id,
            "created": job.get("created"),
            "species": species_order,
            "samples": samples,
        }
    )


@bp.get("/jobs/<job_id>/reference/<species>/ref.fa")
def job_reference_fasta(job_id: str, species: str) -> Any:
    """参考基因组 FASTA（只读），IGV 作为 reference 轨道加载。"""
    if get_job(job_id) is None:
        return _json_error(f"job_id not found: {job_id}", 404)
    if not _SAFE_ID_RE.match(species):
        return _json_error("invalid species name", 400)

    ref = _reference_fasta(species)
    if not ref.is_file():
        return _json_error(f"reference not found for species: {species}", 404)
    return send_from_directory(
        str(ref.parent), ref.name, conditional=True, mimetype="text/plain"
    )


@bp.get("/jobs/<job_id>/samples/<sample_id>/variants.vcf")
def job_sample_vcf(job_id: str, sample_id: str) -> Any:
    """用户样本相对参考的变异（snippy 输出）。"""
    if not _JOB_ID_RE.match(job_id) or not _SAFE_ID_RE.match(sample_id):
        return _json_error("invalid job or sample id", 400)

    folder = _sample_folder(job_id, sample_id)
    if not folder.is_dir():
        return _json_error(f"sample files not found: {sample_id}", 404)

    name = _sample_file(folder, [f"{sample_id}.vcf", "snps.vcf"])
    if not name:
        any_vcf = sorted(folder.glob("*.vcf"))
        name = any_vcf[0].name if any_vcf else ""
    if not name:
        return _json_error(f"VCF not found: {sample_id}", 404)
    return send_from_directory(
        str(folder), name, conditional=True, mimetype="text/plain"
    )


@bp.get("/jobs/<job_id>/samples/<sample_id>/alignment.bam")
def job_sample_bam(job_id: str, sample_id: str) -> Any:
    """snippy 的比对 BAM（支持 HTTP Range，IGV 按区间读取）。"""
    if not _JOB_ID_RE.match(job_id) or not _SAFE_ID_RE.match(sample_id):
        return _json_error("invalid job or sample id", 400)

    folder = _sample_folder(job_id, sample_id)
    name = _sample_file(folder, ["snps.bam", "alignment.bam"]) if folder.is_dir() else ""
    if not name:
        return _json_error(f"BAM not found: {sample_id}", 404)
    return send_from_directory(
        str(folder), name, conditional=True, mimetype="application/octet-stream"
    )


@bp.get("/jobs/<job_id>/samples/<sample_id>/alignment.bam.bai")
def job_sample_bai(job_id: str, sample_id: str) -> Any:
    """BAM 索引，IGV 需要它才能按区间随机访问。"""
    if not _JOB_ID_RE.match(job_id) or not _SAFE_ID_RE.match(sample_id):
        return _json_error("invalid job or sample id", 400)

    folder = _sample_folder(job_id, sample_id)
    name = _sample_file(
        folder, ["snps.bam.bai", "alignment.bam.bai"]
    ) if folder.is_dir() else ""
    if not name:
        return _json_error(f"BAM index not found: {sample_id}", 404)
    return send_from_directory(
        str(folder), name, conditional=True, mimetype="application/octet-stream"
    )


@bp.get("/jobs/<job_id>/neighbors/<species>/<accession>/variants.vcf")
def job_neighbor_vcf(job_id: str, species: str, accession: str) -> Any:
    """历史样本相对参考的 VCF（只读），报告中作为对照轨道加载。"""
    if get_job(job_id) is None:
        return _json_error(f"job_id not found: {job_id}", 404)
    if not _SAFE_ID_RE.match(species) or not _SAFE_ID_RE.match(accession):
        return _json_error("invalid species or accession", 400)

    path = _neighbor_vcf_file(species, accession)
    if path is None:
        return _json_error(f"VCF not found for {accession}", 404)
    return send_from_directory(
        str(path.parent), path.name, conditional=True, mimetype="text/plain"
    )


@bp.get("/jobs/<job_id>/compare")
def job_compare_route(job_id: str) -> Any:
    """
    用户样本 vs 某个历史样本（同物种）的变异差异。

    两个 VCF 都是相对同一参考调用的，所以按 (chrom, pos, ref) 合并即可比较；
    返回差异位点摘要 + 前 200 个位点，以及合成差异 VCF / TSV 的下载地址。
    """
    species = str(request.args.get("species") or "").strip()
    sample_id = str(request.args.get("sample") or "").strip()
    accession = str(request.args.get("accession") or "").strip()

    comparison, error = _comparison_context(job_id, species, sample_id, accession)
    if error is not None:
        return error

    differences = comparison.pop("differences")
    limit = 200

    return jsonify(
        {
            "job_id": job_id,
            "species": species,
            "sample": sample_id,
            "accession": accession,
            "label": accession,
            "user_vcf_url": url_for(
                "evotree.job_sample_vcf", job_id=job_id, sample_id=sample_id
            ),
            "neighbor_vcf_url": url_for(
                "evotree.job_neighbor_vcf",
                job_id=job_id,
                species=species,
                accession=accession,
            ),
            "difference_vcf_url": url_for(
                "evotree.job_compare_vcf",
                job_id=job_id,
                species=species,
                sample=sample_id,
                accession=accession,
            ),
            "differences_tsv_url": url_for(
                "evotree.job_compare_tsv",
                job_id=job_id,
                species=species,
                sample=sample_id,
                accession=accession,
            ),
            **comparison,
            "differences": differences[:limit],
            "truncated": len(differences) > limit,
        }
    )


@bp.get("/jobs/<job_id>/compare/differences.vcf")
def job_compare_vcf(job_id: str) -> Any:
    """差异位点合成的 VCF（只含两边不一致的位点），IGV 里作为 “Differences only” 轨道。"""
    species = str(request.args.get("species") or "").strip()
    sample_id = str(request.args.get("sample") or "").strip()
    accession = str(request.args.get("accession") or "").strip()

    comparison, error = _comparison_context(job_id, species, sample_id, accession)
    if error is not None:
        return error

    response = Response(_difference_vcf(comparison["differences"]), mimetype="text/plain")
    response.headers["Content-Disposition"] = 'inline; filename="evotree-differences.vcf"'
    return response


@bp.get("/jobs/<job_id>/compare/differences.tsv")
def job_compare_tsv(job_id: str) -> Any:
    """把全部差异位点导出成 TSV（chrom / pos / ref / user / neighbor / kind）。"""
    species = str(request.args.get("species") or "").strip()
    sample_id = str(request.args.get("sample") or "").strip()
    accession = str(request.args.get("accession") or "").strip()

    comparison, error = _comparison_context(job_id, species, sample_id, accession)
    if error is not None:
        return error

    fields = ("chrom", "pos", "ref", "user", "neighbor", "kind")
    rows = ["\t".join(fields)]
    for item in comparison["differences"]:
        rows.append("\t".join(str(item.get(field) or "") for field in fields))

    response = Response("\n".join(rows) + "\n", mimetype="text/tab-separated-values")
    response.headers["Content-Disposition"] = 'attachment; filename="evotree-differences.tsv"'
    return response


# ---------------------------------------------------------------------------
# 页面（Jinja 模板，套主站的 head.html 导航与静态样式）
# ---------------------------------------------------------------------------


@bp.get("/")
def upload_page() -> Any:
    """上传 + 进度页。/tools/evotree/"""
    demo_dir = WORK_DIR / DEMO_JOB_ID if DEMO_JOB_ID else None
    demo_available = bool(
        demo_dir
        and (demo_dir / "job_state.json").is_file()
        and (demo_dir / "result.json").is_file()
    )
    demo_input_available = resolve_demo_input_package().is_file()
    return render_template(
        "upload.html",
        api_base=url_for("evotree.upload_page"),      # /tools/evotree/
        tree_url=url_for("evotree.tree_page"),        # /tools/evotree/tree
        report_url=url_for("evotree.report_page"),    # /tools/evotree/report
        demo_job_id=DEMO_JOB_ID,
        demo_available=demo_available,
        demo_input_available=demo_input_available,
    )


@bp.get("/tree")
def tree_page() -> Any:
    """建树页；用 ?job=<job_id> 指定要展示的任务。/tools/evotree/tree"""
    job_id = str(request.args.get("job") or "")
    return render_template(
        "tree.html",
        api_base=url_for("evotree.upload_page"),
        tree_url=url_for("evotree.tree_page"),
        report_url=url_for("evotree.report_page"),
        is_demo=is_demo_job(job_id),
    )


# ---------------------------------------------------------------------------
# 异常处理：统一转成 {"error": "..."}，不裸崩 500
# ---------------------------------------------------------------------------


@bp.errorhandler(HTTPException)
def _http_exception_handler(exc: HTTPException) -> Any:
    if exc.code == 413:
        message = (
            "uploaded data is too large "
            f"(limit {MAX_UPLOAD_BYTES // (1024 * 1024)}MB per file, "
            f"{MAX_REQUEST_BYTES // (1024 * 1024)}MB per request)"
        )
    else:
        message = exc.description or "request failed"
    return _json_error(str(message), exc.code or 500)


@bp.errorhandler(Exception)
def _unhandled_exception_handler(exc: Exception) -> Any:
    logger.exception("unhandled exception: %s", exc)
    return _json_error("internal server error: " + public_text(exc), 500)


# ---------------------------------------------------------------------------
# 挂载
# ---------------------------------------------------------------------------


def init_app(app: Flask) -> None:
    """合并模式：主站 web.py 里调用，注册蓝图并统一上传请求体上限。"""
    app.register_blueprint(bp)

    limit = REQUEST_BODY_LIMIT
    current = app.config.get("MAX_CONTENT_LENGTH")
    # 主站可能已经设了更小的值；EvoTree 需要能收 2GB 的打包上传，这里取两者较大值
    if not isinstance(current, int) or current < limit:
        app.config["MAX_CONTENT_LENGTH"] = limit
    app.config["JSON_SORT_KEYS"] = False
    with contextlib.suppress(Exception):
        app.json.ensure_ascii = False   # Flask >= 2.2：中文直接输出，便于人看日志


def create_app() -> Flask:
    """
    单独调试用：只跑 EvoTree，不加载主站的数据库 / 页面。

    页面模板（upload.html / tree.html）由蓝图自带，样式里的 tokens.css / head.css
    以及 {% include "head.html" %} 仍来自主站，所以把 app 的模板与静态目录指向
    项目根目录（evotree/ 的上一级），和合并模式的视觉效果保持一致。
    """
    project_root = Path(__file__).resolve().parent.parent
    app = Flask(
        __name__,
        template_folder=str(project_root / "templates"),
        static_folder=str(project_root / "static"),
    )
    init_app(app)
    return app


if __name__ == "__main__":
    # 开发/内网部署直接 python routes.py；threaded=True 是 Flask 默认值，SSE 需要多线程
    create_app().run(host="0.0.0.0", port=8000, threaded=True, debug=False)
