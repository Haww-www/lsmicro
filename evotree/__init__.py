#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
EvoTree —— 微生物基因组分型与系统发育（演化）树分析（LSmicro 主站的内置工具）

这个包只对外暴露一个入口：`init_app(app)`，由主站 web.py 调用，
把蓝图挂到 /tools/evotree 下（页面 / 接口 / 静态文件都带这个前缀）。

    from evotree.routes import init_app as init_evotree_app
    init_evotree_app(app)

包内模块：
    routes.py       蓝图与路由、上传落盘、异常 JSON
    jobs.py         内存任务表 + 任务快照、单线程任务队列、SSE
    pipeline.py     五阶段流水线
    annotations.py  metadata 解析与结果组装
    newick.py       Newick 叶名提取
    config.py       路径 / 环境变量 / 常量 / 路径脱敏
    thin_species.py 离线参考样本抽稀（不参与 Web 服务）
    templates/      页面模板（复用主站 head.html）
    static/         本工具专用 css / js

单独调试（只跑本工具）：cd evotree && python routes.py
"""
