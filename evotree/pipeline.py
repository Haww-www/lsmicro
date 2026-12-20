#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pipeline.py —— 微生物基因组分型 + 系统发育树构建胶水脚本

作用
    把 5 个命令行工具串成一条流水线：
        mash 初筛 -> fastani 精筛 -> snippy 处理用户样本
        -> snippy-core 合并历史样本 -> iqtree 建树
    对外只暴露 Config / SampleSpec / USER_SAMPLE_ID / run_pipeline / run_pipeline_multi，
    jobs.py（Web 任务）与 CLI 直接调用。

    单样本走 run_pipeline（内部包装成 1 个 SampleSpec 再调用 run_pipeline_multi）；
    批量样本走 run_pipeline_multi：每个样本单独做 mash + fastANI 定种，再按物种分组；
    每个物种各建一棵树（snippy-core / iqtree 在 trees/<NN>_<species>/ 下），结果页用页签切换。

依赖
    Python 3.9+
    外部命令：mash、fastANI（部分环境为 fastani）、snippy、snippy-core、
             iqtree3（IQ-TREE 3，向下兼容 iqtree2/iqtree）
    运行前需要已有只读数据库目录：
        db/refs.msh
        db/species/<species>/ref/ref.fa（建议已有 ref.fa.fai 索引，缺失时日志会提示）
        db/species/<species>/snippy_samples/<accession>/
            <accession>.aligned.fa 与 <accession>.vcf（snippy-core 4.x 要求成对）
            至少两个历史样本目录（和用户样本一起才够建树）
        db/species/<species>/metadata.tsv              （可选）样本注释，格式见 README.md 第 4 节

如何运行（CLI）
    python pipeline.py --genome sample.fasta --db db --work work/job1 --threads 8
    python pipeline.py --genome sample.fasta --db db --work work/job3 --iqtree-model GTR+G
    python pipeline.py --genome sample.fasta --db db --work work/job4 --iqtree-model MFP
    python pipeline.py --genome sample.fasta --db db --work work/job5 --iqtree-bin /opt/iqtree3/bin/iqtree3

iqtree 选模型（IQ-TREE 3）
    - 默认 -m GTR+G：固定模型直接建树，跳过 ModelFinder（更快，样本少时也更稳）。
    - 需要自动选模型时显式传 --iqtree-model MFP（或设 EVOTREE_IQTREE_MODEL=MFP），
      此时会额外启用 -bnni（UFBoot 与模型选择同时使用时的官方建议），可用 --no-bnni 关闭。
    - 固定模型时 result.json 里 iqtree_model 与 iqtree_model_requested 相同。

注意
    - iqtree 可能运行很久，本脚本不设置超时。
    - 输入只支持组装好的基因组（FASTA，可 .gz）。paired reads（R1/R2）入口已移除：
      mash / fastANI 定种需要 contig 级序列，直接喂 reads 得不到 ANI 结果。
"""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

# 用户样本固定标识：前端靠这个名字做红色高亮，必须与 routes.py / static/js/tree.js 保持一致
USER_SAMPLE_ID = "USER_SAMPLE"

# 回调签名：callback(stage, status, data)
Callback = Callable[[str, str, dict[str, Any]], None]

# 阶段名常量（三处必须一致：mash / fastANI / snippy / snippy-core / iqtree）
STAGE_MASH = "mash"
STAGE_FASTANI = "fastANI"
STAGE_SNIPPY = "snippy"
STAGE_SNIPPY_CORE = "snippy-core"
STAGE_IQTREE = "iqtree"
STAGE_PIPELINE = "pipeline"

# 每个阶段的日志文件名（snippy-core 用下划线，避免文件名里出现 "-"）
_LOG_FILE_NAMES = {
    STAGE_MASH: "mash",
    STAGE_FASTANI: "fastANI",
    STAGE_SNIPPY: "snippy",
    STAGE_SNIPPY_CORE: "snippy_core",
    STAGE_IQTREE: "iqtree",
    STAGE_PIPELINE: "pipeline",
}

# 当前阶段放在 ContextVar 里，供 logging Filter 注入到日志格式中
_STAGE_VAR: contextvars.ContextVar[str] = contextvars.ContextVar(
    "evotree_stage", default=STAGE_PIPELINE
)


class _StageFilter(logging.Filter):
    """把当前阶段名注入 LogRecord.stage，使日志格式统一带阶段名。"""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        record.stage = _STAGE_VAR.get()
        return True


logger = logging.getLogger("evotree")
logger.setLevel(logging.INFO)
logger.propagate = False

_LOG_FORMAT = logging.Formatter(
    "[%(asctime)s] [%(levelname)-7s] [%(stage)-12s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


def _ensure_console_handler() -> None:
    """模块导入时挂一个控制台 handler（重复 import 不会重复添加）。"""
    for handler in logger.handlers:
        if getattr(handler, "_evotree_console", False):
            return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_LOG_FORMAT)
    handler.addFilter(_StageFilter())
    handler._evotree_console = True  # type: ignore[attr-defined]
    logger.addHandler(handler)


_ensure_console_handler()


@dataclass
class Config:
    """流水线配置。work_dir 即本 job 的输出根目录。"""

    db_dir: Path
    work_dir: Path
    threads: int = 8
    mash_topn: int = 20
    ani_threshold: float = 95.0
    # 默认固定模型 GTR+G（不做 ModelFinder 自动选择）；设成 "MFP" 可恢复自动选模型
    iqtree_model: str = "GTR+G"
    # ModelFinder 选模型准则（仅自动选模型时生效）：BIC / AIC / AICC / DT
    iqtree_merit: str = "BIC"
    iqtree_seed: int = 0              # >0 时给 IQ-TREE 传 -seed，固定随机种子便于复现
    iqtree_boot: int = 1000           # UFBoot 次数：0 = 不做 bootstrap；1~999 会被夹到 1000
    iqtree_threads: int = 32          # -T 单独设置；<=0 时回退到 threads
    iqtree_bin: str = "iqtree3"       # IQ-TREE 3；缺失时会自动回退 iqtree2 / iqtree
    # UFBoot + ModelFinder 时是否加 -bnni（官方推荐，降低模型不确定性的影响）
    iqtree_bnni: bool = True
    mash_bin: str = "mash"
    fastani_bin: str = "fastANI"      # 官方名 fastANI；conda 常为 fastani，缺失时自动回退
    snippy_bin: str = "snippy"
    snippy_core_bin: str = "snippy-core"


@dataclass
class SampleSpec:
    """
    一个待建树的用户样本。

    id      snippy 输出目录名，也就是最终 newick 里的叶名（USER_SAMPLE / USER_1 ...）
    path    落盘后的组装基因组文件（FASTA）
    label   页面展示用名字（默认取上传文件名），只影响前端标签，不参与目录命名
    """

    id: str
    path: Path
    label: str = ""


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def _stage_log(outdir: Path, stage: str):
    """进入某个阶段：把阶段名写入日志格式，并把 Python 日志同时落到阶段日志文件。"""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    log_path = outdir / f"{_LOG_FILE_NAMES.get(stage, stage)}.log"
    token = _STAGE_VAR.set(stage)
    file_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    file_handler.setFormatter(_LOG_FORMAT)
    file_handler.addFilter(_StageFilter())
    logger.addHandler(file_handler)
    try:
        yield log_path
    finally:
        logger.removeHandler(file_handler)
        file_handler.close()
        _STAGE_VAR.reset(token)


@contextlib.contextmanager
def _stage_scope(
    callback: Optional[Callback],
    stage: str,
    outdir: Path,
    start_data: Optional[dict[str, Any]] = None,
):
    """
    包装一个阶段：
      1) 先发 start 回调
      2) 打开阶段日志文件
      3) 阶段内抛异常时发 error 回调（带日志路径）并把异常继续抛出
    """
    cb_safe(callback, stage, "start", start_data or {})
    with _stage_log(outdir, stage) as log_path:
        try:
            yield log_path
        except Exception as exc:  # noqa: BLE001 - 需要把任何错误转成阶段错误事件
            logger.exception("[%s] stage failed: %s", stage, exc)
            cb_safe(
                callback,
                stage,
                "error",
                {"error": str(exc), "log": str(log_path)},
            )
            raise


def cb_safe(
    callback: Optional[Callback],
    stage: str,
    status: str,
    data: dict[str, Any],
) -> None:
    """安全调用 callback：callback 自己抛异常不能中断主流程。"""
    if callback is None:
        return
    try:
        callback(stage, status, data)
    except Exception:  # noqa: BLE001 - 回调异常只记录，不影响流水线
        logger.exception("callback raised an exception; ignored (stage=%s, status=%s)", stage, status)


def _sample_callback(
    callback: Optional[Callback],
    sample: SampleSpec,
    index: int,
    total: int,
) -> Optional[Callback]:
    """
    给某个样本的所有事件补上 sample / index / total。

    批量模式下同样的 mash/fastani/snippy 会执行多次，前端靠这三个字段
    显示「第 i / n 个样本」，而不用自己去数事件。
    """
    if callback is None:
        return None

    def wrapped(stage: str, status: str, data: dict[str, Any]) -> None:
        payload = dict(data or {})
        payload["sample"] = sample.id
        payload["index"] = index
        payload["total"] = total
        cb_safe(callback, stage, status, payload)

    return wrapped


def sh(
    cmd: list[Any],
    log_path: Path,
    stdout_to: Optional[Path] = None,
) -> subprocess.CompletedProcess:
    """
    统一执行外部命令。

    - stderr 始终追加到 log_path
    - stdout 可重定向到 stdout_to（如 mash.tsv）；否则也写入 log_path
    - 返回码非 0 时抛 RuntimeError，消息包含阶段名、完整命令、日志路径
    """
    cmd_strs = [str(part) for part in cmd]
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger.info("RUN: %s", " ".join(cmd_strs))

    try:
        with open(log_path, "a", encoding="utf-8") as log_file:
            if stdout_to is not None:
                stdout_to = Path(stdout_to)
                stdout_to.parent.mkdir(parents=True, exist_ok=True)
                with open(stdout_to, "w", encoding="utf-8") as out_file:
                    proc = subprocess.run(
                        cmd_strs,
                        stdout=out_file,
                        stderr=log_file,
                        text=True,
                        check=False,
                    )
            else:
                proc = subprocess.run(
                    cmd_strs,
                    stdout=log_file,
                    stderr=log_file,
                    text=True,
                    check=False,
                )
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"[{_STAGE_VAR.get()}] executable not found: {cmd_strs[0]!r}"
            f" (install it and make sure it is on PATH); log: {log_path}"
        ) from exc

    if proc.returncode != 0:
        tail = _tail_lines(log_path)
        detail = f"\n  reason: {tail}" if tail else ""
        raise RuntimeError(
            f"[{_STAGE_VAR.get()}] command failed (exit={proc.returncode}): "
            f"{_short_cmd(cmd_strs)}\nlog: {log_path}{detail}"
        )
    return proc


def _read_text(path: Path) -> str:
    """以 UTF-8 读取文本（兼容外部工具偶尔写的 BOM）。"""
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def _count_vcf_records(path: Path) -> int:
    """数 VCF 的数据行（跳过 # 表头），用于结果页概览表的 SNP 数；文件缺失返回 0。"""
    try:
        with Path(path).open("r", encoding="utf-8", errors="ignore") as handle:
            return sum(1 for line in handle if line.strip() and not line.startswith("#"))
    except OSError:
        return 0


def _species_slug(name: str) -> str:
    """物种名转目录名：Escherichia_coli -> Escherichia_coli（只保留安全字符）。"""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "")).strip("_")
    return slug or "species"


def _user_sample_payload(item: dict[str, Any]) -> dict[str, Any]:
    """结果页概览表 / ANI 归属图需要的单个用户样本信息。"""
    sample = item["sample"]
    return {
        "id": sample.id,
        "label": sample.label or sample.id,
        "species": item["species"],
        "ani": item["ani"],
        "snps": item.get("snps"),
        "ani_all": [
            {"species": row["species"], "ani": round(float(row["ani"]), 2)}
            for row in item.get("ani_results") or []
        ],
    }


def _short_cmd(cmd_strs: list[str], limit: int = 180) -> str:
    """压缩命令行显示，避免 5 个样本目录拼成超长一行。"""
    text = " ".join(cmd_strs)
    if len(text) <= limit:
        return text
    return text[:limit] + " …"


# 用这些关键词从外部工具输出里筛出“真正的报错行”，过滤掉启动 banner 一类噪音
_ERROR_HINTS = (
    "error", "fatal", "could not", "can't", "cannot", "no such",
    "not found", "unknown option", "usage", "invalid", "failed",
    "requires", "does not", "already exists", "permission denied",
)


def _tail_lines(path: Path, count: int = 6, max_chars: int = 800) -> str:
    """
    从外部工具的日志里抽取少量“像报错”的行（而不是简单取末尾 N 行）。

    外部工具（尤其是 snippy-core 这类 Perl 脚本）失败时往往只给一个 exit code，
    真正的报错在 stderr 的最后一行；直接取末尾 N 行会把启动 banner 一起带进来，
    造成报错又长又难读。这里优先挑含错误关键词的行，挑不到再退回末尾几行。
    """
    try:
        lines = _read_text(path).splitlines()
    except OSError:
        return ""

    stripped = [line.strip() for line in lines if line.strip()]
    interesting = [
        line for line in stripped
        if any(hint in line.lower() for hint in _ERROR_HINTS)
    ]
    chosen = interesting or stripped

    tail_lines: list[str] = []
    for line in chosen[-count:]:
        tail_lines.append(line[:200] + "…" if len(line) > 200 else line)
    tail = "\n".join(tail_lines).strip()
    if len(tail) > max_chars:
        tail = "…" + tail[-max_chars:]
    return tail


# ---------------------------------------------------------------------------
# iqtree / ModelFinder 辅助
# ---------------------------------------------------------------------------

# iqtree -m 的“自动选模型”别名，统一成 IQ-TREE 接受的写法；其余值按固定模型原样传入
_AUTO_MODEL_ALIASES: dict[str, str] = {
    "mfp": "MFP",                 # ModelFinder Plus：选模型 + 建树（IQ-TREE 3 推荐）
    "mfp+merge": "MFP+MERGE",
    "mf": "MFP",                  # 容错：MF 只选模型不出树，本流水线必须有树，按 MFP 处理
    "mf+merge": "MFP+MERGE",
    "test": "TEST",               # 标准模型集自动选择
    "test+merge": "TEST+MERGE",
    "modelfinder": "MFP",         # 允许写人类可读名字（ModelFinder）
    "modelfinderplus": "MFP",
    "auto": "MFP",
    "automatic": "MFP",
}

_AUTO_MODEL_KEYWORDS = {"MFP", "MFP+MERGE", "TEST", "TEST+MERGE"}
_IQTREE_FALLBACK_BINS = ("iqtree3", "iqtree2", "iqtree")


def _normalize_iqtree_model(model: Optional[str]) -> str:
    """
    规范化 iqtree 模型参数。

    - 空值 → GTR+G（默认固定模型，直接建树）
    - ModelFinder / auto → MFP（自动选模型 + 建树）
    - 其它值（如 GTR、GTR+G、GTR+F+I+G4）视为固定模型，原样返回
    """
    text = (model or "").strip()
    if not text:
        return "GTR+G"
    key = re.sub(r"\s+", "", text).lower()
    return _AUTO_MODEL_ALIASES.get(key, text)


def _is_auto_model(model: str) -> bool:
    """是否为自动选模型模式（MFP / TEST 系列）。"""
    return model.upper() in _AUTO_MODEL_KEYWORDS


_MERIT_CHOICES = {"BIC", "AIC", "AICC", "DT"}


def _normalize_iqtree_merit(merit: Optional[str]) -> str:
    """
    规范化 ModelFinder 的 -merit 取值。

    只接受 BIC / AIC / AICC / DT（大小写不敏感）；其他值回退到 BIC，
    避免用户填错时 IQ-TREE 直接失败。
    """
    text = (merit or "").strip().upper()
    return text if text in _MERIT_CHOICES else "BIC"


def _resolve_iqtree_bin(configured: str) -> str:
    """
    解析 iqtree 可执行文件。

    - 优先使用配置值（IQ-TREE 3 默认 iqtree3）；
    - 当配置值是 iqtree3/iqtree2/iqtree 且当前环境找不到时，
      按 iqtree3 → iqtree2 → iqtree 的顺序回退，避免旧环境直接失败。
    """
    name = (configured or "").strip() or "iqtree3"
    if shutil.which(name):
        return name

    if name.lower() in {bin_name.lower() for bin_name in _IQTREE_FALLBACK_BINS}:
        for fallback in _IQTREE_FALLBACK_BINS:
            if shutil.which(fallback):
                logger.warning("%s not found; falling back to %s", name, fallback)
                return fallback

    raise RuntimeError(
        f"[iqtree] executable not found: {name!r}. Install IQ-TREE 3 and make sure "
        "'iqtree3' is on PATH, or pass an absolute path via --iqtree-bin / EVOTREE_IQTREE_BIN"
    )


# FastANI 的可执行文件名在不同安装方式下大小写不同：
#   源码/预编译发布 → fastANI；conda/部分系统包 → fastani
_FASTANI_FALLBACK_BINS = ("fastANI", "fastani")


def _resolve_fastani_bin(configured: str) -> str:
    """
    解析 FastANI 可执行文件，兼容 fastANI / fastani 两种大小写。

    优先使用配置值；当配置值是这两个默认名之一、但当前环境找不到时，
    按 fastANI → fastani 的顺序回退，避免因大小写写错而失败。
    """
    name = (configured or "").strip() or "fastANI"
    if shutil.which(name):
        return name

    if name.lower() in {bin_name.lower() for bin_name in _FASTANI_FALLBACK_BINS}:
        for fallback in _FASTANI_FALLBACK_BINS:
            if shutil.which(fallback):
                logger.warning("%s not found; falling back to %s", name, fallback)
                return fallback

    raise RuntimeError(
        f"[fastANI] executable not found: {name!r}. Install FastANI and make sure it is "
        "on PATH (the official binary is 'fastANI', conda ships 'fastani'), or pass an "
        "absolute path via --fastani-bin / EVOTREE_FASTANI_BIN"
    )


_BEST_MODEL_RE = re.compile(
    r"best-fit model[^\n:]*:\s*([A-Za-z0-9+\-_.]+)", re.IGNORECASE
)


def _parse_best_model(iqtree_report: Path) -> Optional[str]:
    """
    从 IQ-TREE 的 <prefix>.iqtree 报告里解析 ModelFinder 选出的最佳模型。

    兼容两种常见写法：
        Best-fit model: GTR+F+I+G4 chosen according to BIC
        Best-fit model according to BIC: GTR+F+I+G4
    """
    path = Path(iqtree_report)
    if not path.is_file():
        return None
    try:
        text = _read_text(path)
    except OSError:
        return None
    match = _BEST_MODEL_RE.search(text)
    return match.group(1) if match else None


def _link_or_copy(src: Path, dst: Path) -> None:
    """
    在 dst 处创建指向 src 的链接；Windows 无符号链接权限时回退为复制。

    注意：snippy-core 靠样本目录名 / VCF 名识别样本，
    所以 USER_SAMPLE 目录里必须有 USER_SAMPLE.vcf 这个名字。

    注意：src 先转成绝对路径，否则相对路径的符号链接会相对于 dst 所在目录解析，
    变成指向不存在的文件。
    """
    src = Path(src).resolve()
    dst = Path(dst)
    if dst.exists() or dst.is_symlink():
        return
    try:
        os.symlink(src, dst)
        logger.info("symlink created %s -> %s", dst, src)
    except OSError:
        shutil.copy2(src, dst)
        logger.warning("symlink failed (Windows privileges); copied instead: %s -> %s", src, dst)


def _first_file(sample_dir: Path, names: list[str]) -> Optional[Path]:
    for name in names:
        candidate = sample_dir / name
        if candidate.is_file():
            return candidate
    return None


def _pick_sample_pair(sample_dir: Path) -> tuple[Optional[Path], Optional[Path]]:
    """
    snippy-core 4.x 对每个样本目录要求「同时存在」.aligned.fa 和 .vcf：

        - guess_prefix() 用 *.aligned.fa（或 snps.aligned.fa）确定样本前缀；
        - 再读 <前缀>.vcf 和 <前缀>.aligned.fa 两个文件。

    只放 VCF 不放 aligned.fa 会报 "Could not find .aligned.fa/.vcf"。
    这里把两个文件当成一对挑出来，返回 (aligned_fa, vcf)，找不到的那项为 None。
    """
    name = sample_dir.name
    aln = _first_file(sample_dir, ["snps.aligned.fa", f"{name}.aligned.fa"])
    if aln is None:
        alns = sorted(sample_dir.glob("*.aligned.fa"))
        aln = alns[0] if alns else None

    vcf: Optional[Path] = None
    if aln is not None:
        prefix = aln.name[: -len(".aligned.fa")]
        vcf = _first_file(sample_dir, [f"{prefix}.vcf"])
    if vcf is None:
        vcf = _first_file(sample_dir, ["snps.vcf", f"{name}.vcf"])
    if vcf is None:
        vcfs = sorted(sample_dir.glob("*.vcf"))
        vcf = vcfs[0] if vcfs else None

    return aln, vcf


def _stage_core_samples(
    sample_dirs: list[Path], staging_root: Path
) -> tuple[list[Path], list[str]]:
    """
    把每个样本在 staging_root/<sample>/ 下归一化成 snippy-core 需要的成对文件：
        snps.aligned.fa + snps.vcf

    树上的样本名用目录名（snippy-core 内部 basename($dir)），改文件名不影响展示。
    统一用 snps 前缀是因为 snippy-core 的 guess_prefix 默认 --inprefix snps。

    返回 (staging 目录列表, 不可用的样本说明)。不直接修改 db（数据库只读）。
    """
    staged_dirs: list[Path] = []
    problems: list[str] = []

    for sample_dir in sample_dirs:
        if not sample_dir.is_dir():
            problems.append(f"{sample_dir} (directory not found)")
            continue

        aln, vcf = _pick_sample_pair(sample_dir)
        missing: list[str] = []
        if aln is None:
            missing.append("*.aligned.fa")
        if vcf is None:
            missing.append("*.vcf")
        if missing:
            gz = ""
            if vcf is None and any(sample_dir.glob("*.vcf.gz")):
                gz = "; only .vcf.gz exists, decompress it first"
            problems.append(f"{sample_dir} (missing {' and '.join(missing)}{gz})")
            continue

        dest_dir = staging_root / sample_dir.name
        if dest_dir.exists():
            shutil.rmtree(dest_dir)  # 重跑时清掉上次输入，避免残留
        dest_dir.mkdir(parents=True)

        # 直接复制而不是建符号链接：跨文件系统/Windows 挂载盘上的符号链接
        # 可能变成断链，snippy-core 会认为目录里没有输入文件。
        shutil.copy2(aln, dest_dir / "snps.aligned.fa")
        shutil.copy2(vcf, dest_dir / "snps.vcf")
        logger.info("snippy-core input: %s + %s -> %s", aln.name, vcf.name, dest_dir)
        staged_dirs.append(dest_dir)

    return staged_dirs, problems


# 这些目录名是路径结构本身的关键字，不能当物种名使用
_INVALID_SPECIES_NAMES = {"", "species", "ref", "db", ".", ".."}


def _species_from_ref_path(ref_path: str) -> str:
    """
    从 mash dist 输出里的 ref 路径解析物种名。

    标准布局：<db>/species/<species>/ref/ref.fa

    优先按 "species/<species>/ref" 结构取 <species>（对相对/绝对路径都稳）；
    解析不到再回退到规格里的 parent.parent.name；仍解析不到（或解析到结构关键字，
    如 "db/species/ref/ref.fa" 里的 "species"）则返回空字符串，由调用方跳过该行。

    坑：mash sketch 会原样记录建库时传入的路径。如果是在某个 ref 目录里用
    `mash sketch -o refs.msh ref.fa` 生成的，输出里就只有 "ref.fa"，
    此时 parent.parent.name 是空字符串，会把 ref 拼成 db/species/ref/ref.fa。
    """
    normalized = str(ref_path).replace("\\", "/")
    parts = Path(normalized).parts
    for index in range(len(parts) - 1):
        if parts[index] == "species" and index + 2 < len(parts) and parts[index + 2] == "ref":
            candidate = parts[index + 1]
            return "" if candidate in _INVALID_SPECIES_NAMES else candidate

    candidate = Path(normalized).parent.parent.name
    return "" if candidate in _INVALID_SPECIES_NAMES else candidate


def _same_file(left: str, right: str) -> bool:
    """判断两个路径是否指向同一个文件（相对/绝对混用也尽量识别）。"""
    try:
        return os.path.realpath(left) == os.path.realpath(right)
    except OSError:
        return False


def _mash_rows(mash_tsv: Path) -> list[tuple[str, str, float]]:
    """
    解析 mash dist 输出，返回 [(ref_path, query_path, distance), ...]。

    兼容两种格式（不同版本的 mash 对 `-t` 解释不同）：
      1) 表格/矩阵格式（常见于新版 mash）：
             #query  ref1  ref2 ...
             query   d1    d2   ...
         表头第一列是 "#query"，其余列是参考路径；之后每行是一个查询及各参考的距离。
      2) 逐对（pairwise）格式：
             ref  query  distance  pvalue  hashes
    """
    lines = [line.strip() for line in _read_text(mash_tsv).splitlines() if line.strip()]
    if not lines:
        return []

    def split_fields(line: str) -> list[str]:
        return line.split("\t") if "\t" in line else line.split()

    first = split_fields(lines[0])
    if first and first[0].startswith("#"):
        # 表格格式：从表头拿参考路径，再按列对齐每行查询的距离
        refs = [field for field in first[1:] if field and not field.startswith("#")]
        matrix_rows: list[tuple[str, str, float]] = []
        for line in lines[1:]:
            fields = split_fields(line)
            if not fields or fields[0].startswith("#"):
                continue
            query = fields[0]
            for ref_path, distance_raw in zip(refs, fields[1:]):
                try:
                    matrix_rows.append((ref_path, query, float(distance_raw)))
                except ValueError:
                    continue
        return matrix_rows

    # 逐对格式：ref query distance [pvalue] [hashes]
    rows: list[tuple[str, str, float]] = []
    for line in lines:
        if line.startswith("#"):
            continue
        fields = split_fields(line)
        if len(fields) < 3:
            continue
        try:
            rows.append((fields[0], fields[1], float(fields[2])))
        except ValueError:
            continue
    return rows


def _samples_from_mash(mash_tsv: Path) -> list[dict[str, Any]]:
    """解析 mash dist 输出（兼容矩阵/逐对两种格式），每个物种只保留最小距离。"""
    best_per_species: dict[str, dict[str, Any]] = {}
    skipped_refs: list[str] = []
    self_matches: list[str] = []
    for ref_path, query_path, distance in _mash_rows(mash_tsv):
        # 参考 == 查询：说明 refs.msh 里包含待分析样本本身（自比对距离为 0，结果会失真）
        if _same_file(ref_path, query_path):
            self_matches.append(ref_path)

        # 关键路径解析规则：ref.fa 位于 db/species/<species>/ref/ref.fa
        species = _species_from_ref_path(ref_path)
        if not species:
            skipped_refs.append(ref_path)
            continue

        previous = best_per_species.get(species)
        if previous is None or distance < previous["distance"]:
            best_per_species[species] = {
                "species": species,
                "distance": distance,
                "ref": ref_path,
                "query": query_path,
            }

    if self_matches:
        logger.warning(
            "mash.tsv has %d record(s) where the reference and the query are the same file "
            "(example: %r): db/refs.msh may contain the sample under analysis, which makes the "
            "distance 0 and distorts the result",
            len(self_matches),
            self_matches[0],
        )
    if skipped_refs:
        logger.warning(
            "mash.tsv has %d reference path(s) whose species name cannot be parsed (example: %r)",
            len(skipped_refs),
            skipped_refs[0],
        )
    if not best_per_species and skipped_refs:
        hint = ""
        if self_matches:
            hint = (
                "\nNote: that reference path is the same file as the query genome, so db/refs.msh "
                "was probably built from the sample under analysis (or from test files) instead of "
                "the reference database.\n"
                "The reference database must only contain db/species/<species>/ref/ref.fa and must "
                "not include the sample itself."
            )
        raise RuntimeError(
            "[mash] cannot parse a species name from the reference paths in mash.tsv (example: "
            f"{skipped_refs[0]!r}).\n"
            "The reference path must look like <db>/species/<species>/ref/ref.fa.\n"
            "Fix: rebuild the sketch from the project root that contains db/, then rerun:\n"
            "  mash sketch -f -o db/refs.msh db/species/*/ref/ref.fa\n"
            f"  (current mash.tsv: {mash_tsv})"
            f"{hint}"
        )
    return list(best_per_species.values())


def _ani_warning(ani_results: list[dict[str, Any]], threshold: float) -> Optional[str]:
    """按规格生成 fastani 警告（不报错，只提示）。"""
    if not ani_results:
        return None
    warnings: list[str] = []
    best = ani_results[0]
    if best["ani"] < threshold:
        warnings.append(f"best ANI={best['ani']:.2f}%; possibly a novel species or not in the database")
    if len(ani_results) >= 2 and (best["ani"] - ani_results[1]["ani"]) < 1.0:
        warnings.append("the top two are within 1% ANI; low confidence")
    return "; ".join(warnings) if warnings else None


# ---------------------------------------------------------------------------
# 五个 stage
# ---------------------------------------------------------------------------


def stage_mash(
    cfg: Config,
    genome: Path,
    outdir: Path,
    cb: Optional[Callback],
) -> list[tuple[str, float]]:
    """
    mash 初筛：mash dist db/refs.msh <genome> -t -p <threads>

    返回 [(species, distance), ...]，按 distance 升序、每物种仅保留最小距离、Top-N。
    """
    outdir = Path(outdir)
    with _stage_scope(cb, STAGE_MASH, outdir, {"genome": str(genome)}) as log_path:
        refs_msh = Path(cfg.db_dir) / "refs.msh"
        if not refs_msh.is_file():
            raise RuntimeError(
                f"[mash] mash sketch database not found: {refs_msh}"
                f" (make sure db/refs.msh was built from db/species/*/ref/ref.fa)"
            )
        if not Path(genome).is_file():
            raise RuntimeError(f"[mash] input genome not found: {genome}")

        mash_tsv = outdir / "mash.tsv"
        cmd = [
            cfg.mash_bin,
            "dist",
            str(refs_msh),
            str(genome),
            "-t",
            "-p",
            str(cfg.threads),
        ]
        sh(cmd, log_path, stdout_to=mash_tsv)

        candidates_all = _samples_from_mash(mash_tsv)
        if not candidates_all:
            raise RuntimeError(
                f"[mash] no candidate reference could be parsed from {mash_tsv}"
                f" (log: {log_path})"
            )

        candidates_all.sort(key=lambda item: item["distance"])
        candidates = candidates_all[: max(1, int(cfg.mash_topn))]

        (outdir / "mash_candidates.json").write_text(
            json.dumps(candidates, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        public_candidates = [
            {"species": item["species"], "distance": item["distance"]}
            for item in candidates
        ]
        cb_safe(
            cb,
            STAGE_MASH,
            "done",
            {"candidates": public_candidates, "mash_tsv": str(mash_tsv)},
        )
        return [(item["species"], float(item["distance"])) for item in candidates]


def stage_fastani(
    cfg: Config,
    genome: Path,
    outdir: Path,
    candidates: list[tuple[str, float]],
    cb: Optional[Callback],
) -> tuple[str, float, list[dict[str, Any]]]:
    """
    fastani 精筛：把候选 ref 写入 ref_list.txt，跑 fastani，取 ANI 最高的物种。

    返回 (species, ani, results)，ani 是百分数（如 98.7）。
    警告规则只写 warning，不报错。
    """
    outdir = Path(outdir)
    start_data = {
        "candidates": [{"species": species, "distance": distance} for species, distance in candidates]
    }
    with _stage_scope(cb, STAGE_FASTANI, outdir, start_data) as log_path:
        ref_list = outdir / "ref_list.txt"
        ref_paths: list[str] = []
        missing: list[str] = []
        for species, _distance in candidates:
            ref = Path(cfg.db_dir) / "species" / species / "ref" / "ref.fa"
            if not ref.is_file():
                missing.append(str(ref))
                continue
            ref_paths.append(str(ref))

        if missing:
            raise RuntimeError(
                "[fastani] these candidate reference genomes are missing:\n  "
                + "\n  ".join(missing)
                + f"\nlog: {log_path}\n"
                "Hint: the species name comes from the ref path in column 1 of mash.tsv and must look "
                "like db/species/<species>/ref/ref.fa. If mash.tsv only holds short paths such as "
                "'ref.fa', rebuild it from the project root: "
                "mash sketch -f -o db/refs.msh db/species/*/ref/ref.fa"
            )
        if not ref_paths:
            raise RuntimeError(f"[fastani] no usable candidate reference genome (log: {log_path})")

        ref_list.write_text("\n".join(ref_paths) + "\n", encoding="utf-8")

        ani_tsv = outdir / "ani.tsv"
        fastani_bin = _resolve_fastani_bin(cfg.fastani_bin)
        cmd = [
            fastani_bin,
            "-q",
            str(genome),
            "--rl",
            str(ref_list),
            "-o",
            str(ani_tsv),
            "-t",
            str(cfg.threads),
        ]
        sh(cmd, log_path)

        results: list[dict[str, Any]] = []
        for line in _read_text(ani_tsv).splitlines():
            line = line.strip()
            if not line:
                continue
            fields = line.split("\t") if "\t" in line else line.split()
            if len(fields) < 3:
                continue
            query, ref, ani_raw = fields[0], fields[1], fields[2]
            try:
                ani = float(ani_raw)
            except ValueError:
                continue
            mapped = None
            total = None
            if len(fields) >= 5:
                with contextlib.suppress(ValueError):
                    mapped = int(float(fields[3]))
                with contextlib.suppress(ValueError):
                    total = int(float(fields[4]))
            results.append(
                {
                    "species": Path(ref).parent.parent.name,
                    "ani": ani,
                    "ref": ref,
                    "query": query,
                    "mapped": mapped,
                    "total": total,
                }
            )

        if not results:
            raise RuntimeError(
                f"[fastani] no ANI result was produced (output: {ani_tsv}, log: {log_path})"
            )

        results.sort(key=lambda item: item["ani"], reverse=True)
        best = results[0]
        warning = _ani_warning(results, float(cfg.ani_threshold))

        (outdir / "ani_results.json").write_text(
            json.dumps(
                {"best": best, "all": results, "warning": warning},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        cb_safe(
            cb,
            STAGE_FASTANI,
            "done",
            {"best": best, "all": results, "warning": warning},
        )
        return str(best["species"]), float(best["ani"]), results


def stage_snippy(
    cfg: Config,
    genome: Path,
    outdir: Path,
    ref: Path,
    cb: Optional[Callback],
    sample_id: str = USER_SAMPLE_ID,
    log_dir: Optional[Path] = None,
) -> Path:
    """
    snippy 处理一个用户样本，输出目录固定为 <outdir>/<sample_id>。

    snippy --cpus N --outdir ... --ref ... --ctgs <genome>

    sample_id 默认 USER_SAMPLE（单样本），批量时用 USER_1 / USER_2 ...；
    这个目录名就是 newick 叶名。批量时 log_dir 传 samples/<i>，避免各样本日志互相覆盖。
    """
    outdir = Path(outdir)
    sample_dir = outdir / sample_id
    with _stage_scope(
        cb,
        STAGE_SNIPPY,
        Path(log_dir) if log_dir else outdir,
        {"sample": sample_id},
    ) as log_path:
        if not Path(ref).is_file():
            raise RuntimeError(f"[snippy] reference genome not found: {ref}")

        # 重跑同一个 work 目录时样本目录还在，snippy 会直接拒绝：
        # "Output folder ... already exists. Remove or use --force."（exit=2）
        # 这是我们自己在 work 目录里生成的目录，清掉重跑最干净。
        if sample_dir.is_dir():
            logger.info("removing leftover output directory from a previous run: %s", sample_dir)
            shutil.rmtree(sample_dir)

        cmd: list[str] = [
            cfg.snippy_bin,
            "--cpus",
            str(cfg.threads),
            "--outdir",
            str(sample_dir),
            "--ref",
            str(ref),
            "--ctgs",
            str(genome),
        ]

        sh(cmd, log_path)

        # 兼容不同 snippy 版本的 VCF 命名：<sample_id>.vcf / snps.vcf / 其他 *.vcf
        main_vcf = sample_dir / f"{sample_id}.vcf"
        legacy_vcf = sample_dir / "snps.vcf"
        found: Optional[Path] = None
        if main_vcf.is_file():
            found = main_vcf
        elif legacy_vcf.is_file():
            found = legacy_vcf
        elif sample_dir.is_dir():
            any_vcfs = sorted(sample_dir.glob("*.vcf"))
            if any_vcfs:
                found = any_vcfs[0]

        if found is None:
            raise RuntimeError(
                f"[snippy] no VCF found in {sample_dir} ({sample_id}.vcf / snps.vcf)"
                f"; check the log: {log_path}"
            )

        # 注意：保证目录里存在 <sample_id>.vcf 这个名字，snippy-core 才能按目录名识别样本
        if found != main_vcf:
            _link_or_copy(found, main_vcf)

        cb_safe(
            cb,
            STAGE_SNIPPY,
            "done",
            {"outdir": str(sample_dir), "vcf": str(main_vcf)},
        )
        return sample_dir


def stage_snippy_core(
    cfg: Config,
    snp_outs: "Path | list[Path]",
    species_dir: Path,
    outdir: Path,
    ref: Path,
    cb: Optional[Callback],
) -> Path:
    """
    snippy-core 合并历史样本 + 用户样本，生成 <outdir>/core/core.aln。

    历史样本 = <species_dir>/snippy_samples/ 下一级子目录。
    snp_outs 可以是单个目录（单样本）或目录列表（批量样本）。
    注意：必须显式传 --ref，不依赖样本目录里的 reference/ 推断。
    每个样本会被挑成一个输入文件并链接到 <outdir>/snippy_core_inputs/<sample>/，
    因此 db 目录里同时存在 snps.vcf / snps.raw.vcf 等多个 VCF 时也不会选错。
    """
    outdir = Path(outdir)
    species_dir = Path(species_dir)
    if isinstance(snp_outs, (list, tuple)):
        user_dirs = [Path(item) for item in snp_outs]
    else:
        user_dirs = [Path(snp_outs)]

    with _stage_scope(cb, STAGE_SNIPPY_CORE, outdir, {"species_dir": str(species_dir)}) as log_path:
        samples_root = species_dir / "snippy_samples"
        if not samples_root.is_dir():
            raise RuntimeError(
                f"[snippy-core] history sample directory not found: {samples_root}"
            )

        history_dirs = sorted(
            (child for child in samples_root.iterdir() if child.is_dir()),
            key=lambda child: child.name,
        )
        if len(history_dirs) < 2:
            raise RuntimeError(
                f"[snippy-core] not enough history samples: {samples_root} holds only "
                f"{len(history_dirs)} sample director(ies), at least 2 are required "
                "(the tree needs at least 2 history samples + your sample(s))"
            )

        core_dir = outdir / "core"
        core_dir.mkdir(parents=True, exist_ok=True)
        prefix = core_dir / "core"

        # 预检 + 归一化：snippy-core 失败时通常只 stderr 打一行、返回 exit=2，
        # 先自己把“参考不存在 / 样本目录没有输入文件”挑出来；
        # 同时把每个样本收敛成 staging 目录里的一个输入文件（VCF 优先），
        # 避免 db 目录里多个 *.vcf 时 snippy-core 选错文件。
        ref = Path(ref)
        if not ref.is_file():
            raise RuntimeError(f"[snippy-core] reference genome not found: {ref}")

        staging_root = outdir / "snippy_core_inputs"
        staging_root.mkdir(parents=True, exist_ok=True)
        staged_dirs, bad_samples = _stage_core_samples(
            [*history_dirs, *user_dirs], staging_root
        )
        if bad_samples:
            raise RuntimeError(
                "[snippy-core] these sample directories are unusable:\n  "
                + "\n  ".join(bad_samples)
                + "\nHistory samples must look like "
                "db/species/<species>/snippy_samples/<accession>/<accession>.vcf"
                " (renaming snippy's snps.vcf to <accession>.vcf is enough); the user sample "
                "directories are produced by the snippy stage (USER_SAMPLE.vcf / USER_01.vcf …)."
            )

        fai = Path(str(ref) + ".fai")
        if not fai.is_file():
            logger.warning(
                "[snippy-core] the reference has no faidx index %s; if the log reports an index "
                "error, run: samtools faidx %s",
                fai,
                ref,
            )

        cmd: list[str] = [
            cfg.snippy_core_bin,
            "--ref",
            str(ref),
            "--prefix",
            str(prefix),
        ]
        cmd += [str(child) for child in staged_dirs]
        sh(cmd, log_path)

        alignment = core_dir / "core.aln"
        if not alignment.is_file() or alignment.stat().st_size == 0:
            raise RuntimeError(
                f"[snippy-core] no non-empty alignment was produced: {alignment} (log: {log_path})"
            )

        n_samples = len(history_dirs) + len(user_dirs)  # 历史样本 + 用户样本
        cb_safe(
            cb,
            STAGE_SNIPPY_CORE,
            "done",
            {
                "alignment": str(alignment),
                "n_samples": n_samples,
                "user_samples": [item.name for item in user_dirs],
            },
        )
        return alignment


def stage_iqtree(
    cfg: Config,
    aln: Path,
    outdir: Path,
    cb: Optional[Callback],
) -> Path:
    """
    IQ-TREE 3 建树（内置 ModelFinder）：

        <iqtree_bin> -s <aln> -m <model> [-B <boot> [-bnni]] -T <iqtree_threads> --prefix <outdir>/iqtree/core

    - 默认 model=GTR+G：固定模型直接建树，跳过 ModelFinder；
    - 自动选模型时可用 cfg.iqtree_merit 指定 -merit BIC/AIC/AICC/DT（默认 BIC）；
    - cfg.iqtree_seed > 0 时追加 -seed，固定随机种子便于复现；
    - 默认 boot=1000（EVOTREE_IQTREE_BOOT / --iqtree-boot）：IQ-TREE 要求 >=1000，
      设 0 则完全不传 -B（最快，树上无支持率）；1~999 会被夹到 1000；
    - -T 用 cfg.iqtree_threads（默认 32），与 snippy 的 cfg.threads 解耦；
    - 需要自动选模型时传 MFP / TEST 系列；
    - auto model + UFBoot 时默认加 -bnni（IQ-TREE 官方推荐），可用 cfg.iqtree_bnni=False 关闭。

    注意：iqtree 可能跑很久，不设超时。
    输出为无根树，前端按无根树展示（如需有根树留给后续）。
    """
    outdir = Path(outdir)
    with _stage_scope(cb, STAGE_IQTREE, outdir, {"alignment": str(aln)}) as log_path:
        iqtree_dir = outdir / "iqtree"
        iqtree_dir.mkdir(parents=True, exist_ok=True)
        prefix = iqtree_dir / "core"

        iqtree_bin = _resolve_iqtree_bin(cfg.iqtree_bin)
        model = _normalize_iqtree_model(cfg.iqtree_model)
        auto_model = _is_auto_model(model)
        merit = _normalize_iqtree_merit(cfg.iqtree_merit)
        seed = int(cfg.iqtree_seed or 0)
        if seed < 0:
            seed = 0

        cmd: list[Any] = [iqtree_bin, "-s", str(aln), "-m", model]
        # -merit 只在 ModelFinder 自动选模型时有意义；固定模型时传了也会被忽略
        if auto_model:
            cmd += ["-merit", merit]
        # IQ-TREE 的 UFBoot 硬性要求 >= 1000 次，传更小的会以 exit=2 失败
        # （"#replicates must be >= 1000"）。所以 1~999 统一夹到 1000；
        # 想要快只能设 0，此时完全不传 -B（树上没有支持率）
        boot = int(cfg.iqtree_boot or 0)
        if 0 < boot < 1000:
            logger.warning(
                "iqtree UFBoot replicates %s is below the IQ-TREE minimum, using 1000 "
                "(set 0 to disable bootstrap entirely)",
                boot,
            )
            boot = 1000
        if boot > 0:
            cmd += ["-B", str(boot)]
            # 注意：ModelFinder + UFBoot 时官方建议 -bnni，降低模型不确定性对 bootstrap 的影响
            if auto_model and cfg.iqtree_bnni:
                cmd += ["-bnni"]
        # 固定随机种子：同一份比对 + 同一套参数可以复现支持率
        if seed > 0:
            cmd += ["-seed", str(seed)]
        # -T 与 snippy 的线程数解耦：snippy/bwa/samtools 用 cfg.threads，
        # IQ-TREE 用 cfg.iqtree_threads（<=0 时才回退）
        iqtree_threads = cfg.iqtree_threads if cfg.iqtree_threads and cfg.iqtree_threads > 0 else cfg.threads
        cmd += ["-T", str(iqtree_threads), "--prefix", str(prefix)]

        logger.info(
            "iqtree model strategy: %s (merit=%s, seed=%s)",
            "ModelFinder auto-selection (MFP)" if auto_model else f"fixed model {model}",
            merit if auto_model else "-",
            seed or "random",
        )

        sh(cmd, log_path)

        treefile = iqtree_dir / "core.treefile"
        if not treefile.is_file():
            raise RuntimeError(
                f"[iqtree] tree file was not produced: {treefile} (log: {log_path})"
            )

        newick = _read_text(treefile).strip()
        if not newick:
            raise RuntimeError(f"[iqtree] tree file is empty: {treefile} (log: {log_path})")

        # ModelFinder 的最佳模型写在 <prefix>.iqtree 报告里；日志里也有一份，作兜底。
        # 固定模型时不做解析（报告里可能是上一次或其它字段，避免误判）
        best_model = None
        if auto_model:
            best_model = _parse_best_model(iqtree_dir / "core.iqtree")
            if not best_model:
                best_model = _parse_best_model(log_path)
        used_model = best_model or model
        if auto_model and not best_model:
            logger.warning(
                "could not parse the best-fit model from %s; falling back to the requested value %s",
                iqtree_dir / "core.iqtree",
                model,
            )
        logger.info("iqtree model actually used: %s", used_model)

        cb_safe(
            cb,
            STAGE_IQTREE,
            "done",
            {
                "tree": newick,
                "model": used_model,
                "model_requested": model,
                "auto_model": auto_model,
                "merit": merit if auto_model else None,
                "seed": seed or None,
            },
        )
        return treefile


# ---------------------------------------------------------------------------
# 主编排
# ---------------------------------------------------------------------------


def run_pipeline(
    cfg: Config,
    genome_path: Path,
    callback: Optional[Callback] = None,
    sample_label: str = "",
) -> dict[str, Any]:
    """单个用户样本的入口：包装成一个 SampleSpec，转调 run_pipeline_multi。"""
    sample = SampleSpec(
        id=USER_SAMPLE_ID,
        path=Path(genome_path),
        label=sample_label,
    )
    return run_pipeline_multi(cfg, [sample], callback)


def run_pipeline_multi(
    cfg: Config,
    samples: list[SampleSpec],
    callback: Optional[Callback] = None,
) -> dict[str, Any]:
    """
    批量建树：每个样本先单独定种（mash + fastANI），再按物种分组；
    每个物种各建一棵树（逐样本 snippy -> snippy-core -> iqtree），
    结果页用页签在多个物种的树之间切换。只有一个物种时行为与旧版一致。

    返回结果 dict 并写入 <work_dir>/result.json。
    顶层字段（species / newick / user_samples）取第一个物种，保持旧接口兼容；
    新增 trees 列表保存每个物种的树与注释数据。
    失败时抛出 RuntimeError（消息带阶段名 / 命令 / 日志路径），并推一条 pipeline/error 事件。
    """
    cfg.db_dir = Path(cfg.db_dir)
    cfg.work_dir = Path(cfg.work_dir)
    cfg.work_dir.mkdir(parents=True, exist_ok=True)
    samples = list(samples)
    if not samples:
        raise RuntimeError("[pipeline] no user sample was provided")

    cb_safe(
        callback,
        STAGE_PIPELINE,
        "start",
        {
            "work_dir": str(cfg.work_dir),
            "samples": [
                {"id": item.id, "label": item.label or item.id, "file": Path(item.path).name}
                for item in samples
            ],
        },
    )

    try:
        total = len(samples)
        selected: list[dict[str, Any]] = []

        # 1) + 2) 每个样本单独做 mash 初筛和 fastani 精筛（定种）
        for index, sample in enumerate(samples, start=1):
            genome = Path(sample.path)
            if not genome.is_file():
                raise RuntimeError(f"[pipeline] input genome not found: {genome}")

            # 每个样本的中间文件放独立目录，避免 mash.tsv / ani.tsv / 日志互相覆盖
            sample_work = cfg.work_dir / "samples" / f"{index:02d}"
            sample_work.mkdir(parents=True, exist_ok=True)
            sample_cb = _sample_callback(callback, sample, index, total)

            candidates = stage_mash(cfg, genome, sample_work, sample_cb)
            species, ani, ani_results = stage_fastani(
                cfg, genome, sample_work, candidates, sample_cb
            )
            selected.append(
                {
                    "sample": sample,
                    "index": index,
                    "species": species,
                    "ani": float(ani),
                    "warning": _ani_warning(ani_results, float(cfg.ani_threshold)),
                    # 完整 ANI 列表留着给结果页画「ANI 归属图」
                    "ani_results": ani_results,
                }
            )

        # 按物种分组：不同物种各建一棵树，结果页用页签切换。
        # 组顺序按样本数从多到少、同数量按物种名，保证页签顺序稳定。
        groups: dict[str, list[dict[str, Any]]] = {}
        for item in selected:
            groups.setdefault(item["species"], []).append(item)
        ordered_groups = sorted(
            groups.items(), key=lambda pair: (-len(pair[1]), pair[0])
        )

        requested_model = _normalize_iqtree_model(cfg.iqtree_model)
        requested_merit = _normalize_iqtree_merit(cfg.iqtree_merit)
        requested_seed = max(0, int(cfg.iqtree_seed or 0))
        trees: list[dict[str, Any]] = []

        for group_index, (species, items) in enumerate(ordered_groups, start=1):
            # 关键路径解析规则：species_dir / ref
            species_dir = cfg.db_dir / "species" / species
            ref = species_dir / "ref" / "ref.fa"
            if not ref.is_file():
                raise RuntimeError(
                    f"[pipeline] reference genome missing for species {species}: {ref}"
                )

            # 每个物种的 snippy-core / iqtree 中间文件与日志各放独立目录
            tree_root = (
                cfg.work_dir / "trees" / f"{group_index:02d}_{_species_slug(species)}"
            )
            tree_root.mkdir(parents=True, exist_ok=True)

            # 3) 该物种的样本逐个 snippy（sample id 全局唯一，日志按原始批量序号存放）
            snp_dirs: list[Path] = []
            for item in items:
                sample = item["sample"]
                snp_dirs.append(
                    stage_snippy(
                        cfg,
                        Path(sample.path),
                        cfg.work_dir,
                        ref,
                        _sample_callback(callback, sample, item["index"], total),
                        sample_id=sample.id,
                        log_dir=cfg.work_dir / "samples" / f"{item['index']:02d}",
                    )
                )

            # 概览表用：每个样本的 SNP 数（stage_snippy 保证目录里有 <id>.vcf）
            for item, snp_dir in zip(items, snp_dirs):
                item["snps"] = _count_vcf_records(
                    Path(snp_dir) / f"{item['sample'].id}.vcf"
                )

            # 4) snippy-core 合并该物种的历史样本 + 该物种的全部用户样本
            alignment = stage_snippy_core(
                cfg, snp_dirs, species_dir, tree_root, ref, callback
            )

            # 5) iqtree 建树（默认 GTR+G 固定模型，不做 ModelFinder）
            treefile = stage_iqtree(cfg, alignment, tree_root, callback)
            newick = _read_text(treefile).strip()

            # 记录 IQ-TREE 实际使用的模型：自动选择时是 BIC 最优模型，固定模型时就是请求值
            used_model = requested_model
            if _is_auto_model(requested_model):
                used_model = (
                    _parse_best_model(tree_root / "iqtree" / "core.iqtree")
                    or requested_model
                )

            # 该物种各样本的 ANI 警告合并成一条，带上样本名以便定位
            warnings = [
                f"{item['sample'].label or item['sample'].id}: {item['warning']}"
                for item in items
                if item["warning"]
            ]

            trees.append(
                {
                    "species": species,
                    "ani": min(item["ani"] for item in items),
                    "warning": "; ".join(warnings),
                    "newick": newick,
                    "treefile": str(treefile),
                    "alignment": str(alignment),
                    "iqtree_model": used_model,
                    "iqtree_model_requested": requested_model,
                    "iqtree_merit": requested_merit,
                    "iqtree_seed": requested_seed or None,
                    "work_dir": str(tree_root),
                    # 建树页按树切换时用：这棵树里的用户样本
                    "user_sample": items[0]["sample"].id,
                    "user_samples": [
                        _user_sample_payload(item) for item in items
                    ],
                }
            )

        primary = trees[0]
        result: dict[str, Any] = {
            "status": "done",
            # 顶层字段取第一棵树，兼容旧版前端 / 接口
            "species": primary["species"],
            "ani": min(item["ani"] for item in selected),
            "warning": "; ".join(
                f"{tree['species']}: {tree['warning']}"
                for tree in trees
                if tree["warning"]
            ),
            # 旧字段：前端默认把 user_sample 这个叶当成“你的样本”
            "user_sample": samples[0].id,
            # 全部用户样本（跨物种）
            "user_samples": [
                _user_sample_payload(item) for item in selected
            ],
            "newick": primary["newick"],
            "treefile": primary["treefile"],
            "alignment": primary["alignment"],
            # 前端不展示也无妨；排查问题时能直接看出用的是哪个模型
            "iqtree_model": primary["iqtree_model"],
            "iqtree_model_requested": requested_model,
            "iqtree_merit": requested_merit,
            "iqtree_seed": requested_seed or None,
            "work_dir": str(cfg.work_dir),
            # 每个物种一棵树；建树页用页签切换
            "trees": trees,
        }
        (cfg.work_dir / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        logger.info(
            "pipeline finished: trees=%d samples=%d model=%s newick_lengths=%s",
            len(trees),
            len(samples),
            requested_model,
            ",".join(str(len(tree["newick"])) for tree in trees),
        )
        return result

    except Exception as exc:  # noqa: BLE001
        message = str(exc)
        cb_safe(callback, STAGE_PIPELINE, "error", {"error": message})
        logger.exception("pipeline failed: %s", message)
        if isinstance(exc, RuntimeError):
            raise
        raise RuntimeError(f"[pipeline] unexpected error: {message}") from exc


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Microbial genome typing + phylogenetic tree pipeline (mash/fastani/snippy/snippy-core/iqtree)"
    )
    parser.add_argument("--genome", required=True, type=Path, help="assembled genome FASTA (.gz allowed)")
    parser.add_argument("--db", type=Path, default=Path("db"), help="read-only database directory")
    parser.add_argument(
        "--work",
        type=Path,
        default=None,
        help="output directory for this job (default work/job_<timestamp>)",
    )
    parser.add_argument("--threads", type=int, default=8, help="number of threads")
    parser.add_argument("--mash-topn", type=int, default=20, help="number of candidate species kept from mash")
    parser.add_argument("--ani-threshold", type=float, default=95.0, help="ANI threshold (percentage)")
    parser.add_argument(
        "--iqtree-model",
        default="GTR+G",
        help="iqtree -m value: fixed model GTR+G (default); use MFP for ModelFinder auto-selection",
    )
    parser.add_argument(
        "--iqtree-boot",
        type=int,
        default=1000,
        help="iqtree UFBoot replicates (0 disables bootstrap; values 1-999 are raised to 1000)",
    )
    parser.add_argument(
        "--iqtree-merit",
        default="BIC",
        choices=["BIC", "AIC", "AICC", "DT"],
        help="ModelFinder criterion when --iqtree-model is automatic (default BIC)",
    )
    parser.add_argument(
        "--iqtree-seed",
        type=int,
        default=0,
        help="iqtree -seed value (0 = random, >0 = reproducible)",
    )
    parser.add_argument(
        "--iqtree-threads",
        type=int,
        default=32,
        help="iqtree -T value (default 32; independent from --threads used by snippy)",
    )
    parser.add_argument(
        "--iqtree-bin",
        default="iqtree3",
        help="IQ-TREE 3 executable (default iqtree3; falls back to iqtree2/iqtree)",
    )
    parser.add_argument(
        "--no-bnni",
        dest="iqtree_bnni",
        action="store_false",
        help="disable -bnni for ModelFinder + UFBoot (enabled by default)",
    )
    parser.add_argument("--mash-bin", default="mash", help="mash executable name")
    parser.add_argument(
        "--fastani-bin",
        default="fastANI",
        help="FastANI executable name (default fastANI; falls back to fastani)",
    )
    parser.add_argument("--snippy-bin", default="snippy", help="snippy executable name")
    parser.add_argument(
        "--snippy-core-bin", default="snippy-core", help="snippy-core executable name"
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = _parse_args(argv)
    work_dir = args.work or Path("work") / f"job_{datetime.now():%Y%m%d_%H%M%S}"

    cfg = Config(
        db_dir=args.db,
        work_dir=work_dir,
        threads=args.threads,
        mash_topn=args.mash_topn,
        ani_threshold=args.ani_threshold,
        iqtree_model=args.iqtree_model,
        iqtree_boot=args.iqtree_boot,
        iqtree_merit=args.iqtree_merit,
        iqtree_seed=args.iqtree_seed,
        iqtree_threads=args.iqtree_threads,
        iqtree_bin=args.iqtree_bin,
        iqtree_bnni=args.iqtree_bnni,
        mash_bin=args.mash_bin,
        fastani_bin=args.fastani_bin,
        snippy_bin=args.snippy_bin,
        snippy_core_bin=args.snippy_core_bin,
    )

    def console_callback(stage: str, status: str, data: dict[str, Any]) -> None:
        logger.info("EVENT %s/%s %s", stage, status, data)

    try:
        result = run_pipeline(cfg, args.genome, console_callback)
    except Exception as exc:  # noqa: BLE001
        print(f"\npipeline failed: {exc}", file=sys.stderr)
        return 1

    print("\n================ RESULT ================")
    print(f"Species     : {result['species']}")
    print(f"ANI         : {result['ani']:.2f}%")
    print(f"Warning     : {result['warning'] or 'none'}")
    print(f"User sample : {result['user_sample']}")
    print(f"Model       : {result.get('iqtree_model')} (requested: {result.get('iqtree_model_requested')})")
    print(f"Newick (first 200 chars): {result['newick'][:200]}")
    print(f"Tree file   : {result['treefile']}")
    print(f"Alignment   : {result['alignment']}")
    print(f"Work dir    : {result['work_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
