# EvoTree —— 微生物基因组分型与系统发育（演化）树分析

> 名称含义：**EvoTree** = **Evo**lutionary **Tree**。定位是“从组装基因组出发做物种判定、
> 核心基因组 SNP 比对并重建最大似然演化树”，不做微生物溯源（source tracking）。

LSmicro 主站里的一个工具模块（目录 `evotree/`），挂在 **`/tools/evotree`** 下，和主站共用同一个
Flask 进程与同一个域名；页面样式复用主站的 `tokens.css` + `head.css`，这里只保留本工具特有的布局。

上传一个或多个组装好的细菌基因组（FASTA，可 `.gz`；也可以把多个文件打成 `.zip`），
自动跑完五个阶段并在浏览器里出树：

```
mash 初筛 → fastANI 精筛 → snippy 变异检测 → snippy-core 合并比对 → IQ-TREE 3 建树
```

> 输入类型目前只支持组装基因组。paired reads（R1/R2）的入口已移除：
> mash / fastANI 定种需要 contig 级序列，直接喂 reads 得不到 ANI 结果。

参考库现状：**72 个物种、3,762 个通过统一质控的基因组**。每个物种选定 1 个参考基因组
（`refseq_category` 为 reference / representative 优先），其余作为历史样本；用户样本与
历史样本都比对到同一个 `ref.fa`，因此树上的距离与报告页的位点差异处在同一坐标系。
数据来源、筛选阈值、抽稀与参考选择规则见第 11 节。

前端分成三页：

- `/tools/evotree`（`templates/upload.html`）：批量上传 + 实时进度。任务完成后显示 `Open tree` 与 `Open report`
  两个按钮（同一排），由用户点击进入下一屏（不会自动跳转）；
- `/tools/evotree/tree?job=<job_id>`（`templates/tree.html`）：只负责渲染树。**树完全画出来之后**才展开侧栏
  （Summary / Node details / Filter nodes），避免用户看到半成品页面。批量样本落在多个物种时，
  画布上方出现物种页签，每个物种一棵树，点击页签整页切换。工具栏的 `Report · variants` 可跳到报告页；
- `/tools/evotree/report?job=<job_id>`（`templates/report.html`）：**可视化报告页**（不含树）。
  用 IGV.js 浏览用户样本相对参考基因组的差异：参考序列、BAM reads（有索引时）、VCF 变异三条轨道，
  可切换样本、按坐标跳转、下载 VCF / BAM。

树上**颜色 = 宿主（Host）**、**形状 = 采集地（Country）**；用户样本（批量时是多个）砖红色加粗。
建树页默认显示完整树（`All hosts` + 全部采集地）；侧栏以**宿主为第一层筛选**，取消宿主后对应的
国家选项会一起消失，采集地可在宿主范围内继续勾选；每次调整宿主，采集地勾选都会重置为全选。
图例按「宿主 → 采集地」分组展示当前可见节点。页面、进度、报错全部为英文；代码注释为中文。

**一次只跑一个分析**：任务进队列后由唯一的后台线程串行执行，排队中的任务在上传页显示 “Queued”。

---

## 1. 文件功能

| 文件 | 行数* | 负责什么 |
| --- | --- | --- |
| `__init__.py` | ~23 | 包说明：本工具对外只暴露 `routes.init_app(app)`，由主站 `web.py` 调用。 |
| `routes.py` | ~620 | **Web 层（蓝图）**。建 `Blueprint("evotree", url_prefix="/tools/evotree")`、页面 / 接口路由、批量 / zip / 旧单文件三种上传方式的落盘与校验、zip 安全解包、蓝图级异常 JSON、`init_app(app)` 挂载到主站。不包含业务逻辑。 |
| `config.py` | ~160 | **路径 / 环境变量 / 常量**。定义 `BASE_DIR / DB_DIR / UPLOAD_DIR / WORK_DIR / STATIC_DIR`，读取 `EVOTREE_*` 环境变量，单文件 / 单请求上限、`MAX_SAMPLES`、允许的文件后缀。并提供 `public_path()` / `public_text()`：把服务器绝对路径转成 `db/...`、`work/...`、`evotree/...` 的相对写法。 |
| `annotations.py` | ~800 | **注释（metadata）域**。读取 `db/species/<species>/metadata.tsv`、解析表头/分隔符/BOM、叶名与样本名宽松匹配、清洗用户样本名；用户上传的 `country / host` 也走国家别名与宿主大小写归一化。批量上传时把每个样本的 `label / country / host` 合进 `metadata`（key = newick 叶名），按 `db/ref_genome_list.tsv` 查参考基因组 accession，并组装注释诊断 `annotation`。 |
| `jobs.py` | ~442 | **任务调度与 SSE**。内存任务表 `JOBS`（事件列表 + Condition，只追加不消费，断线重连不丢事件）、`work/<job_id>/job_state.json` 任务快照（重启后已结束的 job 仍可查）、`start_job()` 入队、唯一 daemon 工作线程 `_worker_loop()` 串行跑 `run_job()`、`run_job()` 调 `pipeline.run_pipeline_multi()`、`iter_sse_events()` 拼 SSE 文本（`data: <json>` + 10s 心跳 `{"ping": true}`）。 |
| `newick.py` | ~95 | **Newick 工具**。从 newick 里提取叶名（跳过 `[&R]` 注释、分支长度、内部节点 bootstrap、引号名），供注释匹配与诊断使用。不依赖 BioPython。 |
| `pipeline.py` | ~1580 | **五阶段流水线**。mash → fastANI → snippy → snippy-core → IQ-TREE；批量模式下每个样本先单独定种，再**按物种分组**，每个物种各建一棵树（snippy-core / IQ-TREE 中间文件在 `trees/<NN>_<species>/`）。每个阶段独立函数、独立日志文件；可 `python pipeline.py ...` 单独跑。结果里附带每个样本的 SNP 数、完整 ANI 列表与每棵树的 `trees` 列表，供结果页的页签/概览表/ANI 归属图使用。 |
| `thin_species.py` | ~860 | **离线参考基因组抽稀脚本**（不参与 Web 服务）。按 VCF 的 SNP 距离聚类，把每物种样本降到 `--max`（默认 50）以内，优先保留不同 `country / host` 的代表；输出目录只含确实抽稀过的物种，并把 `metadata.tsv` 同步过滤成保留样本。 |
| `templates/upload.html` | ~190 | **上传 + 进度页**。`{% include "head.html" %}` 复用主站顶栏；批量文件 / `.zip` 包 / 可选 metadata、单样本注释；页首 `Continue an analysis` 可按 job ID 找回任务；进度区显示可复制的 Job ID。逻辑在 `static/js/upload.js`。 |
| `templates/tree.html` | ~175 | **建树页**。物种页签（多物种时）+ phylotree 交互树 + 图例 + 节点详情 + 分支折叠/展开 + 布局切换 + 按宿主/采集地筛选 + 导出 SVG/Newick；`?job=` 取结果，树渲染成功后才展开侧栏。逻辑在 `static/js/tree.js`。 |
| `static/js/upload.js` | ~825 | 上传页脚本。表单校验（zip 只能单独上传、只接受组装 FASTA）、`POST jobs`、Job ID 显示 / 复制 / 地址栏回写、按 job ID 查询任务、SSE 进度 + 轮询兜底（5s 起、逐次放大到 15s）、排队提示、完成后显示 `Open tree` / `Open report` 两个按钮。 |
| `static/js/tree.js` | ~1700 | 建树页脚本。读懂 `window.EVOTREE`（`apiBase` / `treeUrl` / `reportUrl` / `uploadUrl`），取 `jobs/<id>/result`；多物种时渲染页签并按树切换 Summary / 概览 / 图例 / 筛选 / 画布；单物种时回退到整份结果。含配色形状、默认显示全部节点、宿主→采集地图例、样本概览表 / ANI 归属图、点击分支折叠/展开、导出、`Report · variants` 入口，以及历史叶 Node details 的 `Compare variants`。 |
| `templates/report.html` | ~120 | **可视化报告页**。左侧概览 / 样本列表 / 参考信息 / 比较信息，右侧 IGV 浏览器 + 工具栏（Open tree、下载 VCF / BAM）。不含树组件，IGV 与微生物详情页同版本（3.0.2）。逻辑在 `static/js/report.js`。 |
| `static/js/report.js` | ~470 | 报告页脚本。取 `jobs/<id>/report-data`；按物种分组渲染样本列表；用 IGV 挂参考 FASTA、BAM（仅当 BAM + BAI 都存在）、VCF 三条轨道；`?compare=` 时再取 `jobs/<id>/compare`，叠加历史样本 VCF 和只含差异位点的 `Differences only` 轨道；切换样本时销毁旧实例再重建。 |
| `static/css/evotree.css` | ~1130 | 三页共用样式：左栏表单 + 右栏进度、树画布 + 侧栏、报告页两栏 + IGV 容器、可滚动图例、Job ID / 任务找回、进度条、树控件。**不含**设计令牌与基础排版（这些来自主站 `static/css/tokens.css` + `head.css`）。 |
| `screenshots/` | - | 报告页与入口按钮的示例截图（开发验证用，不影响运行）。 |
| `uploads/` | - | 上传的原始文件与解包结果，每个任务一个子目录 `uploads/<job_id>/`（旧单文件字段存成 `<job_id>.fa`）。 |
| `work/<job_id>/` | - | 每个任务的中间文件与阶段日志，可随时删。 |
| `README.md` | - | 本文件：总体情况、文件职责、部署与数据规范。 |

\* 行数为大致规模，便于快速判断文件大小。

### 与主站共享的部分

| 关注点 | 做法 |
| --- | --- |
| 样式令牌 | 模板先引 `{{ url_for('static', filename='css/tokens.css') }}`（主站），再引 `evotree.css`；`evotree.css` 里不再重复定义 `:root` / `*` reset / `body` 字体。 |
| 顶栏 | `{% include "head.html" %}`（主站片段），因此页面高度按顶栏 56px 计算：`#app { height: calc(100vh - 56px); }`。 |
| 缓存版本号 | 所有 `<link>` / `<script>` 都带 `?v={{ timestamp }}`（主站 `web.py` 的 context processor 注入）。 |
| 静态文件 | 由蓝图提供：`/tools/evotree/static/css/evotree.css`、`/tools/evotree/static/js/*.js`（`url_for('evotree.static', filename=...)`）。 |
| 路由前缀 | 页面里不写死 URL：`window.EVOTREE = { apiBase, treeUrl, reportUrl, uploadUrl }` 由模板注入，JS 统一读它，默认值兜底 `/tools/evotree/`。 |

### 一次分析的调用链

```
浏览器（templates/upload.html）
  │  ① POST /tools/evotree/jobs（multipart：package(.zip) 或 genomes[]、metadata、单样本注释）
  ▼
routes.py        校验 → 写 uploads/<job_id>/ → （zip 时）安全解包 → jobs.start_job()
  ▼
jobs.py          建任务记录（state=queued）→ 发 queue/waiting 事件 → 放进单线程队列
  ▼
jobs.py          工作线程取任务 → state=running → 发 queue/start 事件 → pipeline
  ▼
pipeline.py      每个样本 mash + fastANI 定种 → 逐样本 snippy → snippy-core → IQ-TREE
  │              每步通过 callback 发 SSE 事件（start / done / error，批量事件带 sample/index/total）
  ▼
jobs.py          annotations.build_result_payload()：补 metadata + annotation，路径脱敏
  ▼
浏览器           ② GET /tools/evotree/jobs/<id>/events（SSE，实时进度；断了自动轮询）
                 ③ 收到 done → 跳转 /tools/evotree/tree?job=<id>
                 ④ tree.html GET /tools/evotree/jobs/<id>/result → 渲染树 → 展开侧栏
```

---

## 2. 目录结构

```
evotree/                                  ← 本工具（挂在主站 /tools/evotree 下）
├── routes.py  config.py  jobs.py  annotations.py  newick.py  pipeline.py  thin_species.py
├── templates/
│   ├── upload.html                 上传 + 进度页
│   ├── tree.html                   建树页
│   └── report.html                 可视化报告页（IGV）
├── static/
│   ├── css/evotree.css                 三页共用样式（复用主站设计令牌）
│   └── js/
│       ├── upload.js               上传页脚本
│       ├── tree.js                 建树页脚本
│       └── report.js               报告页脚本
├── screenshots/                    示例截图（开发验证用）
├── uploads/<job_id>/               上传的原始文件 / 解包结果 / metadata（运行期目录）
├── work/<job_id>/                  中间文件 + 阶段日志（运行期目录）
└── README.md

db/                                  只读数据库（默认 evotree/db，没有则回退到与 evotree/ 同级的 db/）
├── refs.msh                         mash sketch（所有参考基因组）
├── ref_genome_list.tsv              物种 -> 参考基因组 accession（species / accession 两列）
└── species/<species>/
    ├── ref/ref.fa                   参考基因组（建议同时有 ref.fa.fai）
    ├── metadata.tsv                 （可选）历史样本注释：采集地 / 宿主
    └── snippy_samples/
        ├── <accession>/             必须成对存在：
        │   ├── <accession>.aligned.fa
        │   └── <accession>.vcf
        └── ...                      至少 2 个历史样本目录（加用户样本才够建树）
```

`db/ref_genome_list.tsv` 是参考基因组 accession 的唯一来源：

```tsv
species	accession
Escherichia_coli	GCF_000005845.2
Streptococcus_suis	GCF_000026745.1
```

物种名支持下划线或空格（比较时忽略大小写与分隔符）；建树完成、物种确定后，后端按这份清单
填充 `ref_accession`，用于 Summary 外链、参考叶的 Node details 和报告页的 NCBI 注释。
清单不存在时才回退到从 `ref/` 文件名识别 `GCF_*` / `GCA_*`；清单存在但物种没登记时，
页面只显示物种名，不显示跳转按钮。

`uploads/`、`work/` 是运行期产生的，部署时可放到独立数据盘并用 `EVOTREE_DB_DIR` 一类环境变量指定；
它们不在版本控制里，也不需要随代码发布。

参考样本过多时，可用 `thin_species.py` 离线抽稀，默认输出到与 `species/` 同级的 `species_2/`；
它只写被抽稀过的物种，`metadata.tsv` 同步裁剪，详见 5.3 节。

---

## 3. 环境依赖与启动

| 类型 | 依赖 |
| --- | --- |
| Python | 3.9+，仅需 `flask`（主站已有的依赖即可，本工具不引入新包） |
| 外部命令 | `mash`、`fastANI`（conda 里常是 `fastani`，会自动回退）、`snippy`、`snippy-core`、`iqtree3`（可回退 `iqtree2` / `iqtree`） |
| 可选 | `samtools`：参考基因组没有 `.fai` 时生成索引 |

前端 CDN 依赖（顺序固定，版本不能换）：`phylotree.css` → `d3 v3` → `underscore` → `phylotree.js 0.1.10`。
phylotree 1.x 内部用 d3 v6，和本项目（d3 v3 的 `d3.layout.phylotree`）不兼容，必须保持 0.1.10。

### 启动方式一：合并进主站（正式部署）

主站 `web.py` 已经注册好蓝图：

```python
from evotree.routes import init_app as init_evotree_app
...
init_evotree_app(app)      # 挂在 /tools/evotree
```

然后照常启动主站：

```bash
python web.py                                   # http://127.0.0.1:5000/tools/evotree
# 或
gunicorn -w 1 -b 0.0.0.0:5000 web:app           # 必须单 worker，见第 8 节
```

入口页：`/tools` 的 EvoTree 卡片 → `/tools/evotree`。

### 启动方式二：只跑本工具（本地调试）

```bash
cd evotree
python routes.py                    # http://127.0.0.1:8000/tools/evotree
# 或
flask --app routes:create_app run --host 0.0.0.0 --port 8000
```

两种方式的路由前缀完全一致（都是 `/tools/evotree`），只是调试模式没有主站的其它页面；
模板里的 `head.html`、`tokens.css`、`head.css` 仍从主站目录读取（`create_app()` 已把
app 的模板 / 静态目录指向 `evotree/` 的上一级），因此看到的样式与合并模式一致。

### 环境变量（都可选）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `EVOTREE_DB_DIR` | `evotree/db`，否则回退到与 `evotree/` 同级的 `db/` | 数据库目录 |
| `EVOTREE_THREADS` | `8` | 传给 mash / fastANI / snippy 的线程数（单个分析内部并行；分析之间仍是串行） |
| `EVOTREE_IQTREE_THREADS` | `32` | 只传给 IQ-TREE 的 `-T`；与上面解耦，便于「snippy 单线程防 OOM、建树吃满 CPU」。设为 ≤0 时回退到 `EVOTREE_THREADS` |
| `EVOTREE_IQTREE_BOOT` | `1000` | IQ-TREE UFBoot 次数。IQ-TREE 要求 ≥1000，传 1~999 会被自动夹到 1000；设 `0` 关闭 bootstrap（最快，但树上没有支持率） |
| `EVOTREE_FASTANI_BIN` | `fastANI` | FastANI 可执行名 |
| `EVOTREE_IQTREE_BIN` | `iqtree3` | IQ-TREE 可执行名（找不到回退 iqtree2/iqtree） |
| `EVOTREE_IQTREE_MODEL` | `GTR+G` | 固定模型 GTR+G（默认，跳过 ModelFinder）；设 `MFP` 恢复自动选模型 |
| `EVOTREE_IQTREE_BNNI` | `1` | MFP + UFBoot 时是否加 `-bnni`，设 `0` 关闭 |
| `EVOTREE_MAX_REQUEST_BYTES` | `2147483648`（2GB） | 一次上传请求（批量文件 / zip）的总上限 |
| `EVOTREE_MAX_SAMPLES` | `20` | 一次请求最多处理多少个样本 |

单个文件上限固定为 500MB（`config.MAX_UPLOAD_BYTES`）。调大上限时要同时改 nginx
（`client_max_body_size`）与主站的 `MAX_CONTENT_LENGTH`——本工具在 `init_app()` 里会自动把
`MAX_CONTENT_LENGTH` 抬到 `EVOTREE_MAX_REQUEST_BYTES + 8MB`，**nginx / 代理侧仍需自行放开**，
配置片段见 `项目总结/15_项目总结_v3.md`。

### CLI（不启 Web 直接跑）

```bash
python pipeline.py --genome sample.fasta --db ../db --work work/job1 --threads 8
```

常用参数：`--mash-topn`（默认 20）、`--ani-threshold`（默认 95.0）、`--iqtree-model`（默认 GTR+G）、
`--iqtree-boot`（默认 1000，0 关闭 bootstrap，1~999 会被夹到 1000）、`--iqtree-threads`（默认 32，只作用于 IQ-TREE）、`--no-bnni`，
以及 `--mash-bin / --fastani-bin / --snippy-bin / --snippy-core-bin / --iqtree-bin`。

---

## 4. metadata.tsv（历史样本注释）

放在 `db/species/<species>/metadata.tsv`（也支持 `.txt` / `.csv`）。

```tsv
sample	country	host
GCA_000167415.1	China	chicken
GCA_001305715.1	Germany	human
```

规则：

- **第一列必须等于树的叶名**，也就是 `snippy_samples/` 下的目录名；写成文件名
  （`GCA_x.fna`、`GCA_x.fna.gz`、`GCA_x.vcf`）也能匹配。
- 分隔符：Tab（推荐）、逗号（CSV）、连续空白（手写 / Excel 粘贴）都可以。
- 表头可选，中英文皆可（`sample/name/id/accession/assembly_accession`、
  `country/采集地`、`host/宿主`）；没有表头时按 `sample / country / host` 顺序。
- 同一张表里同时有 `id` 和 `assembly_accession` 时两列都会注册为样本 key，
  因此目录名写成任意一列都能匹配。
- 国家按内置别名表归一化（`USA` / `U.S.A.` / `us` → `United States`，
  `CHN` / `china` → `China`），宿主做大小写归一化（`cow` / `COW` → `Cow`，
  混合大小写的学名保持原样），避免同一类别被拆成多个图例。
- 可选 `species` 列，多物种共用一份注释时用来过滤；比较时忽略大小写与 `_ - .`。
- 匹配宽松：忽略大小写、版本号（`.1`）、扩展名、路径前缀，但要求**唯一命中**；
  只有样本名、`country` 与 `host` 都为空的行会被忽略。

查找顺序：`db/species/<species>/metadata.tsv` → 写法不同的同名物种目录（`E_coli` ↔ `E. coli`）
→ `db/metadata.tsv` → `db/species/*/` 下唯一的一份。

**用户上传的 metadata** 用同一套格式，但**文件名不固定**：只要扩展名是 `.tsv` / `.txt` / `.csv`
即可（`samples.tsv`、`annotation.csv`、中文名`.txt` 都能用），列仍然是 `sample, country, host`。
可以在上传页单独选择，也可以放进 `.zip` 包里。它只给本次上传的样本填 `country / host`，
按「展示名（文件名去扩展名）」和「原始文件名」各匹配一次；库里那份 `metadata.tsv` 仍用于历史参考样本。
用户填写的 `country / host` 也会走与数据库相同的归一化，因此手填 `cow` 不会和库里的 `Cow` 分成两类。

上传页的示例（第一列写上传文件的主名）：

```tsv
sample      country     host
sampleA     China       chicken
sampleB     USA         cattle
sampleC     Germany     pig
```

放进 zip 里时，表格可以和基因组文件平级放，例如：

```
bundle.zip
├── sampleA.fasta
├── sampleB.fasta
├── sampleC.fasta
└── metadata.tsv      # 名字随意，.tsv/.txt/.csv 都会被识别
```

zip 里出现多份 `.tsv/.txt/.csv` 时：名字里带 `metadata` 的唯一一份优先；
否则只允许一份候选，出现多份会报错让用户只保留一个，避免注释挂错样本。

### 注释没生效怎么查

页面上不再展示注释状态，排查看两处：

- **浏览器 Console**：`[evotree] metadata: N nodes, M annotated ...; annotation x/y matched from db/... (r rows)`
  ——能直接看出 `metadata.tsv` 的来源、命中数以及最终生效的宿主/采集地数量；
- **节点是否着色**：真正生效时树上的节点会有颜色（宿主）和形状（采集地），
  图例出现在画布右上角；没有注释的节点保持默认样式。

常见原因：文件没找到（应放在 `db/species/<species>/metadata.tsv`）；
文件读到了但第一列和叶名对不上（忽略大小写、版本号、扩展名后仍需唯一命中）。

服务端日志（只有服务器上看得到）还会给出绝对路径，例如
`loaded N annotation row(s) from /srv/.../metadata.tsv`。

---

## 5. 使用流程（Web）

页面分成两屏：`/tools/evotree` 上传 + 进度，`/tools/evotree/tree?job=<id>` 建树。

### 5.1 上传页（`/tools/evotree`）

1. 拖入或点击选择组装基因组文件（`.fa .fasta .fna`，可 `.gz`；`.fas` 仅支持未压缩），一个文件 = 一个样本。
   批量样本有两种方式：
   - **多选文件**：一个请求上传多个文件（`genomes` 字段）；
   - **打包成 `.zip`（推荐，更快）**：只上传一个 zip，服务端解包后按后缀识别样本，
     请求数从 N 降到 1。zip 里可以放任意名字的 `.tsv/.txt/.csv` 注释表，会被自动识别。
2. 可选注释（上传页表单下方有格式示例）：
   - `metadata file`：任意 `.tsv / .txt / .csv`（文件名不固定），列为 `sample, country, host`
     （中英文表头都认，规则见第 4 节）；第一列写上传文件的主名，按样本名或原始文件名匹配；
   - 单个样本还可直接填 `Sample name` / `Country` / `Host`（最长 100 字符）。
     批量时后端会忽略这三个字段，请用 metadata 文件。
3. 点 `Start analysis`：提交后进度区显示 **Job ID**（可一键复制），地址栏也会带上
   `?job=<id>`；下面是 5 个阶段与每个样本的 `i / n` 状态。
   如果前面已有任务在跑，会出现 `Queued · the tool runs one analysis at a time`，轮到自己后自动开始；
   SSE 断线会自动切换为轮询（5s 起、逐次放大到 15s），不会卡住。
4. 任务成功后进度区显示 `Open tree` 与 `Open report` 两个按钮（同一排）：
   - `Open tree` → `/tools/evotree/tree?job=<id>`，**树完全渲染完成之后**才展开侧栏
     （Summary / Node details / Filter nodes）；
   - `Open report` → `/tools/evotree/report?job=<id>`，IGV 差异浏览（新标签）。
   任务失败时留在上传页并显示错误。直接用 `?job=<id>` 打开已完成的任务时也不会自动跳转，同样由按钮进入。

**离开页面不会中断任务**：流水线在后台线程里跑，用户可以继续浏览主站其他页面。
回到 `/tools/evotree` 时：

- 地址栏还带 `?job=<id>`，或 `sessionStorage` 里还记着最近任务 → 自动恢复；
- 也可以把 Job ID（或含 `?job=` 的完整链接）粘到页首的 **Continue an analysis**：
  任务排队 / 运行中 → 显示实时进度；已完成 → 显示 `Open tree` / `Open report` 两个按钮；已失败 → 显示错误；
- 任务快照写在 `work/<job_id>/job_state.json`：**服务重启后，已结束（成功或失败）的 job
  仍能按 ID 查到状态、打开建树页**；重启时仍在运行的任务会提示 “server restarted …
  please submit it again”。查不到只说明 ID 有误，或 `work/` 下该任务的目录已被清理；
  部署仍需保持单 worker（`gunicorn -w 1`），多 worker 下运行中任务的实时进度会落到别的进程。

### 5.2 建树页（`/tools/evotree/tree?job=<id>`）

- **多物种页签**：批量样本被定成多个物种时，画布上方出现页签（一个物种一棵树，页签带样本数）；
  切换页签会同时切换 Summary、样本概览、配色形状、图例与筛选，树重新排版。只有一个物种时不显示页签；
- Summary 显示 species / ANI / Reference：ANI 取当前这棵树各样本的最小值；Reference 是参考基因组的
  assembly accession（点击去 NCBI），来自 `db/ref_genome_list.tsv`；
- **样本概览**：单样本时 Summary 多一行 SNP 数，并画出「ANI to candidate species」横向条形图
  （候选物种从高到低，低于 95% 种阈值的条用强调色标出）；多样本时改为
  `Sample / Species / ANI / SNPs` 表格，逐样本列出定种结果与 SNP 数（只列当前这棵树的样本）；
- 有 `warning`（例如 ANI 低于 95%）时，Summary 下方显示一行提示；
- 画布渲染树，节点颜色 / 形状按 metadata 生成，图例按「宿主 → 采集地」分组；
- **默认显示完整树**：宿主、采集地全选；侧栏以宿主为第一层筛选，国家列表随宿主动态生成，
  调整宿主会重置国家勾选（见下文「树的交互」）。用户样本始终显示，没有注释的节点不参与筛选；
- 树渲染成功后才显示侧栏，渲染失败只在画布上给出错误，不展示空侧栏。

### 树的交互

| 操作 | 效果 |
| --- | --- |
| 点击叶节点 | Node details 显示 Name / Accession / Country / Host / 分支长度。叶名或注释里带 `GCA_` / `GCF_` 组装号时，Accession 后提供 `LSmicro` 与 `NCBI` 两个按钮。**历史样本叶**底部多一个 `Compare variants`：新标签打开报告页，把该样本的 VCF 与用户样本并排加载到 IGV 里比较 |
| 点击内部节点（分支点） | 折叠该分支，后代叶节点隐藏，节点变成折叠标记；再点一次展开。节点旁有 7px 透明命中圈，方便点到分支点；切换筛选 / 布局 / 重绘会重置折叠状态 |
| `Layout` | 矩形 / 径向（radial）切换，颜色形状会重新应用；**切换后保留当前缩放与平移** |
| `Text / Node / Branch / Spread` | 分别调整叶标签字号、节点标记大小、树枝粗细、叶间距；**调整时保留当前缩放与平移** |
| `Reset view` | 重新排版并恢复初始视角（缩放、平移、滚动位置都归零） |
| `Download SVG` | 导出当前树图片 |
| `Download Newick` | 导出 `tree.nwk`（当前筛选后的树，所有用户样本叶名替换为各自样本名） |
| Filter nodes（侧栏） | **宿主优先**。`All hosts` 一键全选/取消全选，也可只勾其中几个；国家列表只列当前宿主范围内出现的国家，勾选即在该范围内继续收窄。**调整宿主会重置国家勾选**。**用户样本始终保留**；没有注释的节点不参与筛选。点 `Show all nodes` 恢复全选 |

界面只在筛选面板保留一行固定说明，布局、导出等操作不显示状态行，失败只写浏览器 Console。
Node details 里的 `LSmicro` 按钮指向主站 `/pathogens/accession/<assembly>`（有详情页时 302 过去，
否则回落到搜索页），`NCBI` 按钮指向 `https://www.ncbi.nlm.nih.gov/datasets/genome/<assembly>/`。

历史样本叶的 `Compare variants` 只在当前树里有用户样本时出现；参考叶和用户叶不显示。
点击后打开
`/tools/evotree/report?job=<id>&species=<species>&sample=<user_sample>&compare=<accession>`，
报告页会把用户 VCF 和该历史样本 VCF 作为两条变异轨道加载到同一个 IGV 参考上。

图例（右上角）按宿主分组：组头是颜色点 + 宿主名，组内缩进列出该宿主实际出现的采集地（形状）
及对应节点数；图例只统计当前树上可见的节点，内容随勾选变化，超出高度时可用滚轮在卡片内滚动。
宿主使用 5 种循环配色；采集地按「节点数从高到低」排序，**前 8 个国家各用一种独立形状**
（square / triangle-up / diamond / cross / triangle-down / circle / star / hexagon，后两种为
自定义 path），其余国家统一为空心圆并合并成一行 `Other countries (n)`（悬停可看国家名），
因此同一宿主下不会出现重复形状；用户样本固定砖红色；没有注释的节点不画标记。

筛选的实现方式（`static/js/tree.js`）：`All hosts` 控制全部宿主，单独取消宿主时它变成半选；
可见规则是「宿主已勾选，**且**采集地已勾选」（任一项为空注释则不参与该项）。国家选项由
`availableCountries()` 按当前宿主范围动态生成，宿主一变化就重建并重置为全选。
筛选时把 `result.newick` 解析成简单的树结构，
删掉不可见的叶节点、折叠只剩单子节点的内部节点（分支长度累加到子节点），
再序列化回 Newick 重绘。原始 `state.newick` 不变，所以随时能恢复完整树。

### 5.3 可视化报告页（`/tools/evotree/report?job=<id>`）

入口有两个，都带当前任务号：

- 上传页任务完成后的 `Open report` 按钮（与 `Open tree` 同一排）；
- 建树页工具栏的 `Report · variants` 按钮（新标签打开）。

页面不含树，只做差异浏览：

| 区域 | 内容 |
| --- | --- |
| 左侧 Summary | Job ID、物种、样本数、当前样本 SNP 数 |
| 左侧 Samples | 按物种分组的样本列表，点一行切换样本；切换会销毁旧 IGV 实例再重建 |
| 左侧 Reference | 参考 accession；注释来源说明（NCBI） |
| 左侧 Comparison | 仅在 `?compare=<accession>` 时出现：对照基因组、差异位点数、共享位点数、前 20 个差异位点，以及 `Download differences (TSV)` 全部差异位点下载 |
| 右侧工具栏 | `Open tree` 回建树页；`Download VCF` / `Download BAM` 下载当前样本的原始文件 |
| 右侧浏览器 | IGV.js 3.0.2：参考序列 + NCBI 基因注释（GFF3）+ BAM reads（BAM 与 BAI 同时存在时）+ VCF 变异；比较模式再加一条历史样本 VCF 轨道和一条只含差异位点的 `Differences only` 轨道（红 = 用户独有、蓝 = 对照独有、紫 = 等位基因不同）；顶部搜索框可直接输坐标（如 `NC_000913.3:1100-1500`） |

NCBI 注释的获取完全在浏览器里完成，后端不代理、不缓存：

1. 用参考 accession 调 `https://api.ncbi.nlm.nih.gov/datasets/v2/genome/accession/<acc>/dataset_report`
   取 `assembly_name`（6 秒超时）；
2. 按 `GCF/000/005/845` 规则拼出 `ftp.ncbi.nlm.nih.gov/genomes/all/.../*_genomic.gff.gz` 并下载；
3. 用浏览器内置 `DecompressionStream("gzip")` 解压，做成 Blob URL 交给 IGV 作为 feature 轨道；
4. 结果按 accession 缓存在内存里，切换样本不重复请求；任一环节失败（无外网、CORS、旧浏览器不支持
   `DecompressionStream`）只记录 console.info，其它轨道照常显示。

说明：

- IGV 与微生物详情页使用同一版本与同一套惯例（参考 FASTA 直接整份读入，不要求 `.fai`）；
- BAM 走 HTTP Range（`send_from_directory(..., conditional=True)`），不需要额外下载整份文件；
- 页面处于运行中任务时显示 “analysis is still running”，不报错；
- 支持可分享位点：`/tools/evotree/report?job=<id>&locus=NC_000913.3:1100-1500`
  第一次加载的样本会直接定位到该区间（切换样本后由用户自行导航）；
- 比较模式：`?compare=<historical_accession>&species=<species>&sample=<user_sample>`。
  后端读用户样本与历史样本各自相对同一参考的 VCF，按 `(chrom, pos, ref)` 合并：
  两边 ALT 相同算共享，只有一边有算该边独有，两边 ALT 不同算不同等位基因；
  页面展示差异/共享计数和前 20 个差异位点，IGV 同时加载两条 VCF 轨道；
  此外后端把差异位点合成一份 VCF（`compare/differences.vcf`）作为 `Differences only` 轨道，
  按 `user_only / neighbor_only / different` 三种颜色显示，并提供 `compare/differences.tsv`
  下载全部差异位点。
  VCF 里没有记录的位点按参考等位基因处理，低覆盖/未调用区域无法区分；
  历史样本 VCF 固定从 `db/species/<species>/snippy_samples/<accession>/` 读取，不复制到任务目录；
- 示例截图见 `screenshots/`：`report-overview.jpg`、`report-zoomed.jpg`、
  `tree-toolbar.jpg`、`upload-open-buttons.jpg`。

### 5.4 参考样本抽稀（`thin_species.py`）

某个物种的 `snippy_samples/` 太多时，用离线脚本按进化距离抽稀（不启动 Web 服务）：

```bash
# 先看方案，不写文件
python evotree/thin_species.py --db db --max 50 --dry-run

# 正式输出；默认 <db>/species_2，也可显式指定
python evotree/thin_species.py --db db --out db/species_2 --max 50

# 只处理某个物种 / 覆盖已有输出
python evotree/thin_species.py --db db --species Escherichia_coli --force
```

规则：

- **输入** `<db>/species/<species>/`，**输出** `<out>/<species>/`；`<db>/species` 全程只读；
- 只有可用样本数（同时存在 `<acc>.aligned.fa` 与 `<acc>.vcf`）超过 `--max` 的物种才会抽稀；
  未抽稀的物种不产生输出目录；
- 距离直接读 VCF：`两个样本变异位点的对称差 + 同一位点 ALT 不同的个数`，单位是 SNP；
  要求同一物种的 VCF 来自同一个参考基因组和同一套 snippy 参数；
- 先按 `--snp-threshold`（默认 20 SNP）做**完全链接聚类**；簇数仍大于 `--max` 时，
  自动抬高阈值到「簇数刚好 ≤ max」的最小距离；
- 每簇先保留 1 个代表（优先新增 `country / host` 组合，其次簇内中心样本）；
  剩余名额按「新增国家/宿主覆盖 > 与已选样本距离」补充，每簇最多 `--max-per-cluster`（默认 3），
  且至少保留 `--min-keep`（默认 2，snippy-core 的最低要求）；
- 保留样本的整个目录原样复制（含 BAM / GFF 等），删除样本**不复制**；
  `metadata.tsv` 会同步裁剪成只含保留样本；
- `<out>/thinning_report.tsv`：每个物种抽稀前后数量、阈值、簇数、国家/宿主覆盖；
  `<out>/thinning_removed.tsv`：每个被删样本的原因、所属簇、最近保留样本与距离。

输出目录只含被抽稀的物种。若要把它作为 EvoTree 的正式数据库，需要补齐其余物种
（或让 `<db>/species` 指向合并后的结果），并重新构建 sketch：

```bash
mash sketch -f -o db/refs.msh db/species/*/ref/ref.fa
```

常用参数：`--max`（默认 50）、`--snp-threshold`（默认 20）、`--max-per-cluster`（默认 3）、
`--min-keep`（默认 2）、`--species`（可重复）、`--dry-run`、`--force`。

---

## 6. HTTP 接口（全部带 `/tools/evotree` 前缀）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/tools/evotree` | 上传 + 进度页（`templates/upload.html`） |
| GET | `/tools/evotree/tree?job=<id>` | 建树页（`templates/tree.html`） |
| GET | `/tools/evotree/report?job=<id>` | 可视化报告页（`templates/report.html`，IGV）；可带 `&compare=<accession>&species=<species>&sample=<sid>` 进入比较模式 |
| POST | `/tools/evotree/jobs` | multipart 上传，立即返回 `{"job_id": "..."}` |
| GET | `/tools/evotree/jobs/<id>/events` | SSE 进度流 |
| GET | `/tools/evotree/jobs/<id>/result` | 结果；未完成时返回 `{"error": "pending", "stages": {...}}` |
| GET | `/tools/evotree/jobs/<id>/report-data` | 报告页元数据：样本、参考、VCF / BAM 地址；未完成时 `{"pending": true}` |
| GET | `/tools/evotree/jobs/<id>/compare` | 用户样本 vs 历史样本的 VCF 差异：`species` / `sample` / `accession` 三个查询参数；返回差异/共享计数 + 前 200 个位点 + 合成 VCF / TSV 地址 |
| GET | `/tools/evotree/jobs/<id>/compare/differences.vcf` | 只含差异位点的合成 VCF（IGV `Differences only` 轨道），参数同上 |
| GET | `/tools/evotree/jobs/<id>/compare/differences.tsv` | 全部差异位点 TSV 下载（chrom / pos / ref / user / neighbor / kind），参数同上 |
| GET | `/tools/evotree/jobs/<id>/reference/<species>/ref.fa` | 参考 FASTA（只读，IGV 加载） |
| GET | `/tools/evotree/jobs/<id>/samples/<sid>/variants.vcf` | 该样本相对参考的变异（snippy VCF） |
| GET | `/tools/evotree/jobs/<id>/neighbors/<species>/<accession>/variants.vcf` | 历史样本相对参考的 VCF（只读，比较模式的对照轨道） |
| GET | `/tools/evotree/jobs/<id>/samples/<sid>/alignment.bam` | 比对 BAM（支持 HTTP Range） |
| GET | `/tools/evotree/jobs/<id>/samples/<sid>/alignment.bam.bai` | BAM 索引 |
| GET | `/tools/evotree/static/<path>` | 蓝图自带静态文件（`css/evotree.css`、`js/*.js`） |

报告页的数据来源与边界：

- 样本目录固定为 `work/<job_id>/<sample_id>/`；VCF 优先 `<sample_id>.vcf`，回退 `snps.vcf` / 任意 `*.vcf`；
- 比较模式的历史样本 VCF 固定为 `db/species/<species>/snippy_samples/<accession>/<accession>.vcf`（回退 `snps.vcf`）；
- BAM 优先 `snps.bam`，索引 `snps.bam.bai`；两者都在才会出现 reads 轨道；
- 参考序列固定 `db/species/<species>/ref/ref.fa`；文件不存在时报告页仍可下载 VCF / BAM，只是不画浏览器；
- `job_id` 用 `^[0-9a-f]{32}$`、样本名与物种名用 `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$` 校验后才拼路径。

`POST /tools/evotree/jobs` 的 multipart 字段（三种上传方式任选其一）：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `package` | 方式一 | 一个 `.zip`，服务端解包；必须是唯一的上传文件 |
| `genomes` | 方式二（可重复） | 批量文件，一个组装基因组 = 一个样本（非 FASTA 后缀一律拒绝） |
| `genome` | 方式三（兼容旧版） | 单文件 |
| `metadata` | 否 | 任意 `.tsv / .txt / .csv`（文件名随意）；zip 内的注释表也会识别，显式上传优先 |
| `sample_name` | 否 | 单个样本的显示名；多样本时忽略 |
| `country` / `host` | 否 | 单个样本的注释；多样本时忽略 |

zip 解包规则（`routes.py::_extract_package`）：

- 只取文件名（basename），`../` 路径穿越会退化成普通文件名；不用 `ZipFile.extract`；
- 跳过目录、隐藏文件、`__MACOSX` 以及 README / 图片等无关文件；
- 重名文件直接报错；解压总大小超过 `EVOTREE_MAX_REQUEST_BYTES` 时拒绝；
- `metadata.tsv/.txt/.csv`（名字随意）会被识别并在样本上填 `country / host`；
- 包里有多份注释表时：名字带 `metadata` 的唯一一份优先，否则只允许一份，多份直接报错。

样本命名：单个样本的 snippy 目录 / newick 叶名沿用 `USER_SAMPLE`，
批量时依次为 `USER_01`、`USER_02`…（顺序按文件名排序）。树上的显示名来自样本名，
批量时来自文件名的去扩展名部分（或 metadata 里的样本名）。

任务状态查询（上传页找回任务用）：

```
GET /tools/evotree/jobs/<job_id>
→ {"job_id":"...","state":"queued|running|done|error|finished",
   "finished":false,"error":null,"stages":{"mash":"done",...},"created":...}
```

`state=done` 表示结果已就绪，前端直接跳到建树页；`queued/running` 则继续走 SSE；
`error` 带错误信息。只返回状态，不返回树数据。

SSE 事件：

```
{"stage":"queue","status":"waiting","data":{"message":"...","position":N}}   ← 排队（每次只有一个任务在跑）
{"stage":"queue","status":"start","data":{"message":"Analysis started"}}     ← 开始执行
{"stage":"mash|fastani|snippy|snippy-core|iqtree","status":"start|done|error","data":{...}}
{"ping":true}                                             ← 10s 无事件时的心跳（数据帧）
{"done":true,"result":{...}|null,"error":"..."|null}     ← 最后一条
```

批量时 `data` 里还会带 `sample / index / total`（第几个样本 / 共几个），
上传页用它显示「第 i / n 个」。

结果字段：`status / species / ani / warning / newick / treefile / alignment / work_dir /
iqtree_model / iqtree_model_requested / ref_accession / user_sample / user_samples / metadata / annotation`。
其中 `treefile / alignment / work_dir` 已脱敏为 `work/<job_id>/...`；
`metadata` 的 key 就是 Newick 叶名（用户样本的 key 为 `USER_SAMPLE` 或 `USER_01…`），
值为 `{isUser, isReference, label, Country, Host, accession}`：参考叶带 `isReference` 与
`ref_genome_list.tsv` 里登记的参考 `accession`，用户样本带 `isUser`；
`ref_accession` 是参考基因组的 assembly accession（清单里没有该物种时字段缺省）；
`user_samples` 是批量样本的 `id / label / species / ani / snps / ani_all`：`snps` 是该样本
snippy VCF 的数据行数，`ani_all` 是它对全部候选物种的 ANI 列表（`{species, ani}`，降序），
供结果页的概览表与 ANI 归属图使用；`annotation` 是注释诊断（见第 4 节）。

`trees` 是多物种批量的核心：每个物种一项，字段与顶层同构（`species / ani / warning / newick /
user_sample / user_samples / metadata / annotation / ref_accession`），另外带该树的
`snippy-core` / IQ-TREE 路径与模型。顶层 `species / newick / metadata` 取第一棵树，保持旧接口兼容；
只有一个物种时 `trees` 只有一项。

---

## 7. 输出目录

五个阶段共用同一个 `work/<job_id>/`，日志按阶段命名，互不覆盖。
批量时每个样本的定种中间文件与日志放在 `samples/<NN>/`：

```
work/<job_id>/
├── samples/01/  mash.log  mash.tsv  fastANI.log  ani.tsv  ani_results.json
├── samples/02/  ...                （每个样本一份，避免互相覆盖）
├── snippy.log  USER_SAMPLE/ 或 USER_01/ USER_02/ …
├── snippy_core.log  core/core.aln  core/core.*  snippy_core_inputs/
├── iqtree.log  iqtree/core.treefile  iqtree/core.iqtree  iqtree/core.*
└── result.json      最终结果（CLI 模式）
```

---

## 8. 安全与部署注意

- **不在页面上暴露服务器目录**：`config.public_path()` / `public_text()` 会把绝对路径转成
  `db/...`、`work/...`、`evotree/...`，注释诊断、结果路径、报错信息都走这套；真实绝对路径只出现在服务端日志。
- **上传校验**：单文件 500MB、单请求 `EVOTREE_MAX_REQUEST_BYTES`（默认 2GB）、
  一次最多 `EVOTREE_MAX_SAMPLES`（默认 20）个样本；后缀只接受组装基因组 FASTA（可 `.gz`）与 `.zip`。
- **zip 安全解包**：只取 basename（不信任包内路径）、拒绝目录穿越、跳过隐藏文件与 `__MACOSX`、
  累计解压大小超限即拒绝、重名报错，不用 `ZipFile.extract`。
- **必须单进程**：运行中的任务表 `JOBS` 与工作线程都在进程内存里。gunicorn 只能 `-w 1`
  （多 worker 会让 SSE 与 `/result` 落到不同进程而拿不到运行中的任务；已结束的任务有
  磁盘快照兜底）；Flask 自带服务器要保持 `use_reloader=False`，否则子进程会让任务表分裂。
- **单线程执行**：同一时刻只跑一个分析（避免多个 IQ-TREE 抢占 CPU）。并发访问的第二个用户
  会看到 “Queued”，但**不会**被拒绝。
- **代理配置**：上传上限、SSE 不缓冲、长超时三项必须在 nginx / 反向代理上配好，
  片段见 `项目总结/15_项目总结_v3.md`（要点：`client_max_body_size 2g` 或更大、
  `proxy_buffering off` 且 `X-Accel-Buffering: no`、`proxy_read_timeout ≥ 600s`）。
- 任务状态与最终结果落盘在 `work/<job_id>/job_state.json`（只在登记 / 开始 / 结束写三次），
  进程重启后已结束的 job 仍可按 ID 找回；`uploads/`、`work/` 不自动清理，需定期手动删
  （一个任务一个目录，方便按任务清理，注意删掉后对应 job ID 也就查不到了）。
- 不做认证、不落数据库，属于内网 / 单机工具；对外暴露时建议放在主站已有的访问控制之后。

---

## 9. README 里记录的需求状态

| 需求 | 状态 | 说明 |
| --- | --- | --- |
| 合并进主站、只合并 URL | ✅ 已实现 | 目录 `evotree/`，蓝图挂在 `/tools/evotree`，页面 / 接口 / 静态文件统一前缀；主站 `/tools` 有入口卡片 |
| html / css 与主站一致 | ✅ 已实现 | 模板 `{% include "head.html" %}`；`evotree.css` 不自带 `:root` / reset，令牌来自主站 `tokens.css` |
| 工具单线程 | ✅ 已实现 | `jobs.py` 单 worker 队列；排队时前端显示 “Queued”，SSE 有 `queue/waiting` 事件 |
| 报错 / 诊断不列出服务器目录 | ✅ 已实现 | `config.public_path()` / `public_text()`，只回传 `db/...`、`work/...`、`evotree/...` |
| 按国家或宿主选择性显示节点，且始终保留用户节点 | ✅ 已实现 | 侧栏 `Filter nodes`：宿主为第一层（`All hosts` 全选/取消），国家列表随宿主动态生成并在宿主变化时重置；宿主且国家命中才显示，裁剪 newick 重绘，用户样本永不隐藏 |
| 图例与筛选联动、按宿主关联采集地 | ✅ 已实现 | 图例按「宿主 → 采集地」分组，只统计当前可见节点，显示数量，可滚轮滚动；前 8 个国家独立形状，其余合并为 `Other countries (n)` |
| Node details 组装号外链 | ✅ 已实现 | `GCA_` / `GCF_` 叶名或 `accession` 注释后提供 LSmicro + NCBI 两个按钮；参考叶使用 `ref_accession` |
| 参考样本过多时抽稀 | ✅ 已实现 | 离线脚本 `thin_species.py`；按 VCF SNP 距离聚类，优先覆盖 country/host，输出 `species_2/` 并同步裁剪 metadata |
| 用户批量上传数据与元数据 | ✅ 已实现 | `POST jobs` 的 `genomes[]` / `package` + `metadata`；一次可跑多个样本，`USER_01…` 依次命名 |
| 批量样本跨物种时按物种分开展示 | ✅ 已实现 | 后端按 fastANI 定种结果分组，每个物种各建一棵树（`trees` 列表）；前端在画布上方生成物种页签，切换时整页数据（Summary / 概览 / 图例 / 筛选 / 树）同步切换；单物种不显示页签 |
| 提交后返回 Job ID，离开页面后可按 ID 找回 | ✅ 已实现 | 进度区显示可复制的 Job ID，地址栏带 `?job=`；上传页 `Continue an analysis` 查询任务：运行中显示进度，已完成跳树页，失败显示错误 |
| 结果页展示定种依据与样本概况 | ✅ 已实现 | 单样本：Summary 增加 SNP 数与候选物种 ANI 条形图（<95% 用强调色）；批量：`Sample / Species / ANI / SNPs` 表格；数据来自 `user_samples.snps / ani_all` |
| 上传与进度单独成页 | ✅ 已实现 | `/tools/evotree` 上传 + 进度；`/tools/evotree/tree?job=<id>` 只展示树，渲染完成后才展开侧栏 |
| 可下钻的分析细节 / 基因浏览器 | ✅ 已实现 | `/tools/evotree/report?job=<id>`：IGV.js 浏览参考序列、BAM reads、VCF 变异，可切样本与坐标跳转；建树页历史叶的 `Compare variants` 可打开比较模式，把用户样本与最近历史样本的 VCF 并排加载，展示差异位点计数与 `Differences only` 轨道，并支持差异位点 TSV 下载。后续可加：静态 HTML 导出 |
| 压缩包上传（改善传输速度） | ✅ 已实现 | 上传 `.zip`（服务端安全解包），请求数从 N 降到 1；zip 内可带 metadata |
| 用户自建演化树（自带参考基因组 + 序列） | ❌ 不做 | 服务器算力与磁盘有限，维持“固定数据库 + 用户样本”的方案 |
| paired reads（R1/R2）输入 | ⏸ 暂时移除 | mash / fastANI 定种需要 contig 级序列，直接喂 reads 得不到 ANI；入口与代码路径已删除，后续如要做需先加组装步骤 |

---

## 10. 常见问题

| 现象 | 排查方向 |
| --- | --- |
| 访问 `/tools/evotree` 是 404 | 主站 `web.py` 里 `init_evotree_app(app)` 是否执行；蓝图前缀是否为 `/tools/evotree` |
| 页面样式错乱（字体、顶栏、按钮） | 模板是否先引主站 `tokens.css` + `head.css`，并 `{% include "head.html" %}`；`evotree.css` 是否只含本工具布局 |
| 树的控件没反应 / 树画不出来 | CDN 不通时 Console 会有一条 `tree component (d3 v3 + phylotree) did not load`；检查浏览器能否访问 `cdn.jsdelivr.net` / `d3js.org` |
| 进度一直 pending | 服务端是否重启过（改代码后要重启）；看服务端日志与 `work/<job_id>/*.log` |
| 一直停在 “Queued” | 前一个任务还在跑（单线程串行）；看 `work/` 下是否有正在增长的日志 |
| 树没出现但接口有结果 | 浏览器 Console 看 `Tree layout failed` / `No nodes after rendering` |
| 节点没有颜色 / 形状 | 浏览器 Console 的 `[evotree] metadata ... annotation x/y matched` 行；确认 `metadata.tsv` 第一列等于叶名 |
| 同一宿主出现 `Cow` / `cow` 两个标签 | 当前版本前后端都会做大小写归一化；仍有旧结果时强刷浏览器缓存（`tree.js` 带版本号） |
| Node details 组装号后没有按钮 | 叶名需匹配 `GCA_` / `GCF_`，或 `metadata` 里带 `accession`；参考叶需要在 `db/ref_genome_list.tsv` 里登记该物种的 accession |
| 图例滚轮没反应 | 旧版 `evotree.css` 的图例是 `pointer-events: none`；更新后应可滚动，强刷缓存即可 |
| 筛选后树变空 | 正常情况下用户样本会保留；若不正常看 Console 的 `node filter failed` |
| `unsupported file type` / `no file uploaded` | 只接受组装基因组 FASTA（`.fa/.fasta/.fna` 可 `.gz`，`.fas` 未压缩）或一个 `.zip`；zip 不能和其他文件一起上传 |
| `duplicate file name in the package` | zip 内有两个同名文件（常见于多个目录）；合并成一个或改名后重新打包 |
| `the package contains more than one annotation table` | zip 里放了多份 `.tsv/.csv/.txt`；只保留一份（推荐命名 `metadata.tsv`） |
| 上传大 zip 报 413 | nginx `client_max_body_size` 与 `EVOTREE_MAX_REQUEST_BYTES` 是否都放开（见 `项目总结/15_项目总结_v3.md`） |
| SSE 进度不动 / 一次性蹦到最后 | 代理把响应缓冲了：`proxy_buffering off` + `X-Accel-Buffering: no` |
| `executable not found` | 命令不在 PATH，或用 `EVOTREE_*_BIN` / CLI 参数指定 |
| `not enough history samples` | `snippy_samples/` 至少需要 2 个历史样本目录（加上用户样本才够建树） |
| `these sample directories are unusable` | 每个样本目录需同时有 `<name>.aligned.fa` 与 `<name>.vcf` |
| 参考基因组 faidx 报错 | `samtools faidx db/species/<species>/ref/ref.fa` |

---

## 11. 参考数据库的构建与数据筛选

EvoTree 的参考库不是运行时从 NCBI 现拉的，而是**离线构建、随服务只读挂载**的 `db/`：
每个物种一个参考基因组（`ref/ref.fa`）、一组历史样本（`snippy_samples/<accession>/`）
和一份可选的 `metadata.tsv`。用户上传后只做“定种 + 比对 + 与历史样本合并建树”，
不会改动参考库。

### 11.1 规模与产物

| 项 | 值 |
| --- | --- |
| 覆盖物种 | 72 个 |
| 最终高质量基因组 | 3,762 条 |
| 进入 checkm2 的候选 | 3,977 条（一批 616 + 二批 3,361；二批另剔除 87 条亚种） |
| 每物种参考基因组 | 1 个，`db/species/<species>/ref/ref.fa`（建议带 `.fai`） |
| 每物种历史样本 | `snippy_samples/<accession>/<accession>.aligned.fa` + `<accession>.vcf` |
| 全库 mash sketch | `db/refs.msh` |
| 物种 → 参考 accession | `db/ref_genome_list.tsv`（唯一来源） |

两批的范围：一批由 `TARGET_SPECIES` 指定 5 个物种；二批为 `species NOT IN`（排除原 9 种）
的其余物种。对应离线脚本为数据准备仓库的 01（取数 / NCBI 匹配 / 质控）、03（放宽档）、
06 与 10（checkm2 分档）、13 与 14（参考选择）、17（汇总），不随 Web 服务发布。

### 11.2 取数与 NCBI 匹配

| 阶段 | 条件 / 规则 |
| --- | --- |
| 物种范围 | 一批：`TARGET_SPECIES`；二批：`species NOT IN`（原 9 种） |
| accession | 必须非空，并按 `assembly_accession` 去重 |
| 附带字段 | 一批只读 `isolation_country`；二批另加 `host_common_name` |
| 物种名排除（二批） | 含 `... bacterium`、`sp.`、`unclassified`、`uncultured`、`Candidatus`、`symbiont` 的名字 |
| 物种规模门槛（二批初筛） | 该物种在库中记录数 ≥ 10 |
| NCBI 匹配 | 必须在 `assembly_summary` 中命中，`found_in_ncbi = True`；查不到整行丢弃 |
| 指标缺失 | `MISSING_AS_FAIL = True`，关键组装指标缺失按质控失败计 |

### 11.3 参考拆分与初步质控

`refseq_category ∈ {reference genome, representative genome}` 的记录**直接保留，不参与质控**；
其余进入严格档质控：

| 条件 | 阈值 |
| --- | --- |
| 组装级别 | `Complete Genome` / `Chromosome` / `Scaffold`（排除 `Contig`） |
| 基因组大小（绝对） | 100,000 – 20,000,000 bp |
| 基因组大小（相对） | 与同物种中位数偏离 ≤ IQR×3，组内 n≥3 才生效；否则用 `MAX_REL_DEVIATION = 0.5` 兜底 |
| contig 数 | ≤ 500 |
| contig N50 | ≥ 20,000 bp |
| gap 比例 | `total_gap_length / genome_size ≤ 0.10` |

一批的小物种另跑放宽档（`Contig` 也接受）：contig 数 ≤ 2,000、N50 ≥ 5,000
（缺失时用 `scaffold_n50`）、gap ≤ 0.25、相对大小放宽到 IQR×5，组内 n<3 时用
“中位数 ±100%”。

### 11.4 去重、物种清理与 checkm2

- 去重键 `assembly_accession`，优先级 `reference`(0) > `pass`(1) > `fail`(2)。
- 名称含 `subsp.` 的亚种目录剔除（5 个目录 / 87 条）；`... bacterium`、`Genus sp.` 等
  未定种剔除（8 个目录 / 241 条）。
- checkm2 只把 **high_strict** 作为最终参考：

| 档位 | 条件 | 是否使用 |
| --- | --- | --- |
| `high_strict` | Completeness ≥ 95 且 Contamination ≤ 2 | ✅ 两批统一使用 |
| `high` | C ≥ 90 且 K ≤ 5 | 备选 |
| `medium` | C ≥ 50 且 K ≤ 10 | 备选（usable） |
| `low` | 其余 | ❌ |
| `unknown` | C / K 缺失 | ❌ |

汇总后的“高质量”口径：

```
found_in_ncbi=True
  →（reference / representative，或通过 11.3 的严格 / 放宽质控）
  → 物种筛选 + assembly_accession 去重
  → Completeness ≥ 95 且 Contamination ≤ 2
  → 排除 subsp. / 未定种
  → 最终 3,762 条 / 72 物种
```

### 11.5 数量控制（仅抽稀，不改质量）

| 场景 | 规则 |
| --- | --- |
| 一批 5 物种 | 国家 × 宿主双维贪心 → 每物种 100 条 |
| 二批 ≥ 100 条 | 覆盖优先 + 均衡贪心 → 每物种 100 条（`ref_100`） |
| 二批 51–100 条 | SNP 距离单链接聚类（阈值 20 SNP，每簇留 1，`min_keep=10`）→ ≤ 50 |
| ≤ 50 条 | 原样保留 |

### 11.6 每物种参考基因组的选择

1. 首选 `refseq_category = reference genome`；
2. 没有 reference 时用 `representative genome`；
3. 两者都没有时（如 *M. tuberculosis* variant *bovis*），用 mash 距离做单链接聚类
   （阈值 0.001），再取平均距离最小的 medoid；该物种实际选定 `GCF_001078615.1`。

选定结果写入 `db/ref_genome_list.tsv`，后续树页、报告页、Node details 外链都以它为准。

### 11.7 基因组结果预处理（离线）

1. 从 NCBI 下载每个物种的参考基因组 → `db/species/<species>/ref/ref.fa`，并建 `.fai`；
2. 从主库抽取每个通过筛选基因组的宿主（`host_common_name`）与采集国家
   （`isolation_country`）→ `metadata.tsv`；
3. 用 snippy 把每个历史样本比对到该物种参考，按物种保存
   `snippy_samples/<accession>/<accession>.{aligned.fa,vcf}`；
4. 用 mash 对参考基因组建 sketch → `db/refs.msh`，供运行时初筛。

### 11.8 在线分析流程

1. 用户上传组装级别在 contig 及以上的基因组（FASTA，可 `.gz`）及元数据；
2. mash 初筛 + fastANI 精筛，确定物种并选择候选参考；
3. snippy 将用户样本比对到该物种参考，得到完整 SNP / indel 报告；
4. snippy-core 把用户样本与 `snippy_samples/` 的历史样本合并成核心基因组多序列比对，
   IQ-TREE 建最大似然树；
5. 批量样本跨物种时按物种分组，每个物种各建一棵树；产物为 `core.aln`、`core.treefile`
   与各阶段日志。

### 11.9 可视化

- **树**：分支长度、bootstrap、宿主 / 采集地注释、accession 外链；按宿主 → 采集地筛选、
  矩形 / 径向布局、导出 SVG / Newick。
- **基因浏览器**：参考序列、NCBI GFF3、BAM reads、VCF 变异；从历史叶节点进入比较模式后，
  同一参考上叠加用户与历史样本两条 VCF，并提供 `Differences only` 轨道与差异位点 TSV。

### 11.10 数据边界

- 参考库固定，不支持用户自建参考或自建树；用户样本只“加入”现有库，不改写库内容。
- 物种由 fastANI 判定；与库内所有参考 ANI 都过低时不会出树。
- 历史样本必须同时有 `aligned.fa` 与 `vcf` 才能参与建树 / 比较；缺 VCF 的样本不能作为
  比较对照。
- 元数据缺失只影响树的颜色 / 形状与筛选，不影响定种、比对与建树。
