#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
jobs.py —— 分析任务的注册、单线程执行与 SSE 事件推送

职责
    - JOBS：内存任务表（事件列表 + Condition + 结果 + 错误 + 状态）
    - start_job()：登记任务、放进队列（同一时间只跑一个分析）
    - run_job()：调用 pipeline.run_pipeline_multi，把进度和最终结果写回任务表
    - iter_sse_events()：把任务事件转成 SSE 文本（数据: json + 心跳注释行）

任务快照（跨重启可查）
    每个任务在 work/<job_id>/job_state.json 留一份快照（状态 + 阶段 + 最终结果），
    只在「登记 / 开始 / 结束」时写，不参与进度循环，开销可以忽略。
    get_job() 先查内存，查不到再读快照：进程重启后已完成的 job ID 仍能查状态、
    取结果、打开建树页。若快照显示任务尚未结束，说明进程在运行中途退出，
    直接当作失败返回（提示重新提交），避免前端挂着一条永远不会完成的 SSE。

为什么用「事件列表 + Condition」而不是 queue.Queue 存事件
    queue.Queue 是消费即销毁：浏览器 / 代理一旦重连，旧连接已经消费掉的事件
    （包括最后的 done）就永久丢失，前端会一直停在最后一个阶段。
    这里事件只追加不消费，SSE 生成器和 /result 轮询各自按下标重放，
    断线重连、多开标签页、轮询都不会丢事件。

线程模型（单线程执行）
    主站只跑一个进程（gunicorn -w 1）。任务队列里有一个固定的 daemon 工作线程，
    按提交顺序逐个跑 pipeline：同一时刻只有一个样本组在跑，避免多个 IQ-TREE
    同时挤占 CPU，也让任务表天然位于同一进程内存里，SSE 不需要跨进程共享状态。
    排队中的任务会先收到一条 queue/waiting 事件，前端据此显示“排队中”。

    Flask 每个请求一个线程；任务事件只在工作线程里同步追加（追加 + notify），
    不涉及 await/async。
"""

from __future__ import annotations

import contextlib
import json
import logging
import queue
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterator

try:  # 常规启动方式：在 evotree 目录执行 python routes.py / flask --app routes:create_app run
    from annotations import build_result_payload
    from config import (
        DB_DIR,
        FASTANI_BIN,
        IQTREE_BNNI,
        IQTREE_BIN,
        IQTREE_BOOT,
        IQTREE_MERIT,
        IQTREE_MODEL,
        IQTREE_SEED,
        IQTREE_THREADS,
        MAX_ACTIVE_JOBS,
        THREADS,
        WORK_DIR,
        is_demo_job,
        public_text,
    )
    from pipeline import Config, SampleSpec, run_pipeline_multi
except ImportError:  # 作为包导入时（主站 web.py / flask --app evotree.routes:create_app run）
    from .annotations import build_result_payload  # type: ignore[no-redef]
    from .config import (  # type: ignore[no-redef]
        DB_DIR,
        FASTANI_BIN,
        IQTREE_BNNI,
        IQTREE_BIN,
        IQTREE_BOOT,
        IQTREE_MERIT,
        IQTREE_MODEL,
        IQTREE_SEED,
        IQTREE_THREADS,
        MAX_ACTIVE_JOBS,
        THREADS,
        WORK_DIR,
        is_demo_job,
        public_text,
    )
    from .pipeline import Config, SampleSpec, run_pipeline_multi  # type: ignore[no-redef]

logger = logging.getLogger("evotree.jobs")

# ---------------------------------------------------------------------------
# 任务表
# ---------------------------------------------------------------------------

# {job_id: {"events": [...], "cond": Condition, "result": dict|None,
#           "error": str|None, "finished": bool, "samples": [...], "state": ...}}
JOBS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()

# 单线程执行队列：元素是 (job_id, samples, options)
_TASK_QUEUE: "queue.Queue[tuple[str, list[dict[str, Any]], dict[str, Any]]]" = queue.Queue()
_WORKER_LOCK = threading.Lock()
_WORKER: threading.Thread | None = None

# 任务快照：job_id 只能是 uuid4().hex，用它做目录名，顺带挡住路径穿越
_JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_STATE_FILENAME = "job_state.json"


def _state_path(job_id: str) -> Path:
    return WORK_DIR / job_id / _STATE_FILENAME


def save_job_snapshot(job: dict[str, Any]) -> None:
    """
    把任务的最新状态写到 work/<job_id>/job_state.json（先写 .part 再替换，避免半截文件）。

    只在登记 / 开始 / 结束三个节点调用；写盘失败只记日志，不影响分析本身。
    """
    job_id = str(job.get("job_id") or "")
    if not _JOB_ID_RE.match(job_id):
        return
    payload = {
        "job_id": job_id,
        "created": job.get("created"),
        "state": job.get("state"),
        "finished": bool(job.get("finished")),
        "error": job.get("error"),
        "result": job.get("result"),
        "options": job.get("options") or {},
        "stages": job_progress(job),
    }
    path = _state_path(job_id)
    tmp = path.with_name(path.name + ".part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except (OSError, TypeError, ValueError):
        logger.warning("failed to persist job %s", job_id, exc_info=True)
        with contextlib.suppress(OSError):
            tmp.unlink()


def _restore_job(job_id: str) -> dict[str, Any] | None:
    """
    从磁盘快照还原一个「只读任务」：状态、阶段、最终结果都在，但没有活动的事件流。

    - 快照已完成：拼出阶段事件 + done 事件，/result 与 SSE 都能直接复用它；
    - 快照未完成：说明进程在分析中途退出了，统一报「重启中断」，不返回假进度。
    """
    if not _JOB_ID_RE.match(job_id):
        return None
    path = _state_path(job_id)
    if not path.is_file():
        return None
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("failed to read job snapshot %s", job_id, exc_info=True)
        return None
    if str(snapshot.get("job_id") or "") != job_id:
        return None

    result = snapshot.get("result")
    error = snapshot.get("error")
    finished = bool(snapshot.get("finished"))

    if finished:
        events = [
            {"stage": str(stage), "status": str(status), "data": {"restored": True}}
            for stage, status in (snapshot.get("stages") or {}).items()
        ]
    else:
        # 进程重启把运行中的任务丢了：明确告知，避免前端一直等 SSE
        result = None
        error = "The server restarted while this analysis was running; please submit it again"
        finished = True
        events = []

    events.append({"done": True, "result": result, "error": error})

    return {
        "job_id": job_id,
        "events": events,
        "cond": threading.Condition(),
        "result": result,
        "error": error,
        "finished": finished,
        "state": "done" if result is not None else ("error" if error else "finished"),
        "created": snapshot.get("created"),
        "samples": [],
        "options": snapshot.get("options") or {},
        "work_dir": str(WORK_DIR / job_id),
        "restored": True,
    }


def get_job(job_id: str) -> dict[str, Any] | None:
    """按 job_id 取任务：先查内存，查不到再读磁盘快照（跨重启可查）；都没有返回 None。"""
    job = JOBS.get(str(job_id or ""))
    if job is not None:
        return job
    return _restore_job(str(job_id or ""))


def active_job_count() -> int:
    """排队中 + 运行中的任务数，用于限制同时提交的任务总量。"""
    with JOBS_LOCK:
        return sum(1 for job in JOBS.values() if not job.get("finished"))


def prune_finished(max_age_seconds: float) -> int:
    """
    从内存任务表里移除超过保留时长的已完成任务，避免 JOBS 无限增长。

    只删内存条目；work/<job_id>/job_state.json 快照仍在，get_job() 仍能恢复查询。
    """
    now = time.time()
    with JOBS_LOCK:
        stale = [
            job_id
            for job_id, job in JOBS.items()
            if job.get("finished")
            and not is_demo_job(job_id)
            and now - float(job.get("created") or now) > max_age_seconds
        ]
        for job_id in stale:
            JOBS.pop(job_id, None)
    return len(stale)


def normalize_stage(stage: str) -> str:
    """
    把阶段名统一成前端步骤条用的小写名。

    pipeline 里 FastANI 的官方写法是 "fastANI"，前端 data-stage 是小写 "fastani"；
    不做归一化会导致 fastani 这一步永远停在“待处理”。
    """
    return str(stage or "").strip().lower()


def job_progress(job: dict[str, Any]) -> dict[str, str]:
    """按事件列表归纳每个阶段的最新状态（轮询兜底用，payload 很小）。"""
    progress: dict[str, str] = {}
    for event in job["events"]:
        stage = event.get("stage")
        status = event.get("status")
        if stage and status:
            progress[str(stage)] = str(status)
    return progress


def publish(job: dict[str, Any], event: dict[str, Any]) -> None:
    """从后台线程追加事件；SSE 生成器和 /result 轮询各自按下标重放。"""
    try:
        with job["cond"]:
            job["events"].append(event)
            job["cond"].notify_all()
    except Exception:  # noqa: BLE001 - 推送失败不能影响主流程
        logger.exception("failed to enqueue event: %s", event)


# ---------------------------------------------------------------------------
# 任务执行
# ---------------------------------------------------------------------------


def _public_event_data(data: dict[str, Any] | None) -> dict[str, Any]:
    """报错信息里的服务器绝对路径替换成相对写法，其他字段原样返回。"""
    clean: dict[str, Any] = {}
    for key, value in (data or {}).items():
        clean[key] = public_text(value) if isinstance(value, str) else value
    return clean


def run_job(
    job_id: str,
    samples: list[dict[str, Any]],
    options: dict[str, Any] | None = None,
) -> None:
    """工作线程入口：跑 pipeline，把进度 / 结果写回 JOBS。"""
    job = JOBS.get(job_id)
    if job is None:
        return

    options = options or {}
    job["state"] = "running"
    save_job_snapshot(job)
    publish(job, {"stage": "queue", "status": "start", "data": {"message": "Analysis started"}})

    cfg = Config(
        db_dir=DB_DIR,
        work_dir=WORK_DIR / job_id,
        threads=THREADS,
        fastani_bin=FASTANI_BIN,
        iqtree_bin=IQTREE_BIN,
        iqtree_model=str(options.get("tree_model") or IQTREE_MODEL),
        iqtree_merit=str(options.get("merit") or IQTREE_MERIT),
        iqtree_seed=int(options.get("seed") or IQTREE_SEED),
        iqtree_bnni=IQTREE_BNNI,
        iqtree_boot=IQTREE_BOOT,        # EVOTREE_IQTREE_BOOT，默认 1000
        iqtree_threads=IQTREE_THREADS,  # EVOTREE_IQTREE_THREADS，默认 32（与 snippy 线程解耦）
    )

    def callback(stage: str, status: str, data: dict[str, Any]) -> None:
        stage_key = normalize_stage(stage)
        if stage_key == "pipeline" and status == "error":
            job["pipeline_error_sent"] = True
        publish(
            job,
            {
                "stage": stage_key,
                "status": status,
                "data": _public_event_data(data),
            },
        )

    # 每个上传的样本一个 SampleSpec；id 会变成 snippy 目录名 = newick 叶名
    specs = [
        SampleSpec(
            id=str(item["id"]),
            path=Path(item["path"]),
            label=str(item.get("label") or ""),
        )
        for item in samples
    ]

    try:
        result = run_pipeline_multi(cfg, specs, callback)
        # 统一在这里补齐 metadata：SSE 的 done 事件和 /result 都直接用它，
        # 避免两处分别构造导致前端拿到的字段不一致。
        job["result"] = build_result_payload(result, job.get("samples") or [])
        logger.info("job %s finished: species=%s", job_id, result.get("species"))
    except Exception as exc:  # noqa: BLE001 - 任何失败都要变成明确 JSON
        job["error"] = public_text(str(exc))
        logger.exception("job %s failed: %s", job_id, exc)
        # pipeline 自己会发一条 pipeline/error；这里兜底，保证失败时先 error 再 done
        if not job.get("pipeline_error_sent"):
            publish(
                job,
                {
                    "stage": "pipeline",
                    "status": "error",
                    "data": {"error": job["error"]},
                },
            )
    finally:
        # done 事件直接带上最终结果：这样前端不依赖额外的 /result 请求，
        # 即使服务器是单线程（SSE 占住了唯一的工作线程）、
        # 或被 nginx 缓冲导致 /result 排队，也能凭这条事件把树渲染出来。
        publish(
            job,
            {
                "done": True,
                "result": job.get("result"),
                "error": job.get("error"),
            },
        )
        with job["cond"]:
            job["finished"] = True
            job["cond"].notify_all()
        # 最终快照：结果 / 报错都写盘，服务重启后 job ID 仍能查到并打开建树页
        save_job_snapshot(job)


def _ensure_worker() -> None:
    """按需启动唯一的任务工作线程（daemon，Flask 退出时不会卡住）。"""
    global _WORKER
    with _WORKER_LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_worker_loop, name="evotree-worker", daemon=True)
        _WORKER.start()


def _worker_loop() -> None:
    """单线程执行：按提交顺序逐个跑任务，一个任务失败不影响后面的任务。"""
    while True:
        job_id, samples, options = _TASK_QUEUE.get()
        try:
            run_job(job_id, samples, options)
        except Exception:  # noqa: BLE001 - 工作线程必须活下去
            logger.exception("worker failed while running job %s", job_id)
        finally:
            _TASK_QUEUE.task_done()


def start_job(
    job_id: str,
    samples: list[dict[str, Any]],
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    登记任务并放进单线程队列；返回任务字典。

    samples 里每项至少要有 id / path，另外可带 label / country / host：
        {"id": "USER_01", "path": "...", "label": "sampleA",
         "country": "China", "host": "chicken"}
    options 是高级选项（tree_model / merit / seed），缺省时用服务器默认值。
    """
    job: dict[str, Any] = {
        "job_id": job_id,
        # 事件只追加不消费：SSE 重连 / 轮询 / 多开标签页都能读到完整历史
        "events": [],
        "cond": threading.Condition(),
        "result": None,
        "error": None,
        "finished": False,
        "state": "queued",          # queued -> running -> finished
        "created": time.time(),
        "samples": samples,
        "options": options or {},
        "work_dir": str(WORK_DIR / job_id),
    }
    with JOBS_LOCK:
        JOBS[job_id] = job

    # 先落一份「排队中」快照：即使进程随后重启，也能查到该 job 存在过
    save_job_snapshot(job)

    # 前面还有任务在跑时，先告诉前端“排队中”（事件重放也能看到）
    position = _TASK_QUEUE.qsize() + 1
    publish(
        job,
        {
            "stage": "queue",
            "status": "waiting",
            "data": {
                "message": "Queued; the tool runs one analysis at a time",
                "position": position,
            },
        },
    )
    _TASK_QUEUE.put((job_id, samples, job["options"]))
    _ensure_worker()
    return job


# ---------------------------------------------------------------------------
# SSE
# ---------------------------------------------------------------------------


def iter_sse_events(job: dict[str, Any]) -> Iterator[str]:
    """
    SSE 文本生成器。

    Flask 没有 sse-starlette，必须自己拼接：
        数据帧  "data: <json>\\n\\n"
        心跳    'data: {"ping": true}\\n\\n'（用数据帧，前端 onmessage 能收到）
        建连    ": connected\\n\\n"

    事件格式：
        {"stage": ..., "status": "start|done|error", "data": {...}}
        {"ping": true}                                              （心跳，前端据此判断连接存活）
        {"done": true, "result": {...}|null, "error": "..."|null}   （最后一条）
    """
    events: list[dict[str, Any]] = job["events"]
    try:
        # 先发一条注释，让浏览器立刻进入 open 状态
        yield ": connected\n\n"
        index = 0
        last_ping = time.time()
        while True:
            batch: list[dict[str, Any]] = []
            with job["cond"]:
                if index >= len(events) and not job["finished"]:
                    # 等新事件；超时后回到循环发心跳
                    job["cond"].wait(timeout=0.5)
                if index < len(events):
                    batch = events[index:]
                    index = len(events)
                elif job["finished"]:
                    return

            if batch:
                for event in batch:
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
                    if event.get("done"):
                        return
                last_ping = time.time()
            elif time.time() - last_ping >= 10:
                # 10s 没有新事件就发心跳。注意用 data 帧而不是 ": ping" 注释：
                # 注释行不会触发浏览器的 onmessage，前端会误判「连接空闲」而切到轮询。
                yield 'data: {"ping": true}\n\n'
                last_ping = time.time()
    except (GeneratorExit, BrokenPipeError, ConnectionResetError):
        # 客户端断开：Flask 关闭生成器时抛 GeneratorExit，安静结束即可
        logger.info("SSE client disconnected | job=%s", job.get("job_id"))
        return
