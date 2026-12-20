# ============================================================
# LSmicro Flask 应用入口
# 配置常量 → config.py；共享 engine → db.py；限流 → limiter.py；
# 工具函数 → utils.py；各路由 → routes/*
# ============================================================
import os
import time

import config  # noqa: F401  先加载 .env（必须在其他模块读环境变量之前）
from flask import Flask, request
from werkzeug.middleware.proxy_fix import ProxyFix

from routes.pages import bp as pages_bp
from routes.api import bp as api_bp
from routes.downloads import bp as downloads_bp
from routes.genome import bp as genome_bp
from routes.amr_viz import bp as amr_viz_bp
from routes.vf_viz import bp as vf_viz_bp
from routes.dti_viz import bp as dti_viz_bp

# EvoTree（微生物基因组分型 + 系统发育树）：独立目录 evotree/，自带模板与静态资源，
# 以蓝图形式挂在 /tools/evotree 下（页面 / 接口 / 静态文件都带这个前缀）。
# init_app 还会把合并后的请求体上限调到 EvoTree 需要的 2GB（nginx 侧见 项目总结/15_项目总结_v3.md）。
from evotree.routes import init_app as init_evotree_app


app = Flask(__name__)

# 反向代理：nginx 通过 X-Forwarded-For / X-Forwarded-Proto 传入真实客户端 IP 与协议
# （ProxyFix 只认这套标准头，不处理 nginx 的 X-Real-IP）。
# 不启用 ProxyFix 时 request.remote_addr 恒为 127.0.0.1，限流会被全站共享、
# 日志里也拿不到真实来源。直接对外暴露（不经代理）时把 TRUST_PROXY 设为 0，
# 避免客户端伪造该头绕过限流。
if os.getenv("TRUST_PROXY", "1") == "1":
    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=1,
        x_proto=1,
    )


@app.after_request
def _security_headers(response):
    """
    统一补充基础安全响应头。

    这里只加不影响现有页面的头；完整的 CSP 需要先消除模板里的内联脚本与
    外部 CDN 依赖，故暂用 frame-ancestors 兜住点击劫持。
    """
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    if request.is_secure:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


# 静态资源不强缓存：等价于原先 debug=True 时的行为。
# 否则修改 CSS/JS/图片后，浏览器会因 12 小时强缓存继续用旧文件，
# 导致页面（如首页统计信息之后的板块）看起来"没显示"。
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

# 模板里用了 ?v={{ timestamp }} 做缓存版本号，但此前没有注入 timestamp，
# 导致渲染成空字符串 ?v= ，缓存刷新失效。这里补上。
@app.context_processor
def _inject_globals():
    return {"timestamp": str(os.getenv("APP_VERSION", int(time.time())))}


app.register_blueprint(pages_bp)
app.register_blueprint(api_bp)
app.register_blueprint(downloads_bp)
app.register_blueprint(genome_bp)
app.register_blueprint(amr_viz_bp)
app.register_blueprint(vf_viz_bp)
app.register_blueprint(dti_viz_bp)

# EvoTree 工具：/tools/evotree（上传+进度）、/tools/evotree/tree、/tools/evotree/jobs/...、/tools/evotree/static/...
init_evotree_app(app)


if __name__ == '__main__':
    # EvoTree 的任务表 JOBS 与 SSE 都在进程内存里（单线程执行，见 evotree/jobs.py），
    # 因此关掉 reloader：否则 debug 模式会再起一个子进程，任务表和 SSE 会分裂。
    debug = os.getenv("FLASK_DEBUG", "0") == "1"
    app.run(debug=debug, port=int(os.getenv("PORT", "5000")), use_reloader=False)