# 错题星航 · 开发文档

面向要改这个项目代码的人。使用和安装请看 [README.md](README.md)、[INSTALL.md](INSTALL.md)；AI 客户端接入请看 [SKILL.md](SKILL.md)。

- 仓库名：`wrong-question-h5`，产品名：错题星航（错题周集与举一反三排版工作台）
- 后端版本：`0.2.0`（`backend/app/config.py` 的 `VERSION`，与两个 `pyproject.toml` 保持一致）
- 题卡规范：`question-card-extractor-chat` v1.4.6

---

## 1. 总体结构

```
wrong-question-h5/
├── backend/            FastAPI 后端 + MCP Server（Python ≥ 3.11，uv 管理）
│   ├── app/            全部业务代码
│   │   ├── engines/    AI / 版面解析引擎适配层
│   │   └── assets/     内置知识点树（knowledge-points/*.md）
│   └── tests/          pytest 回归测试
├── frontend/           React 18 + Vite + Tailwind 单页应用
│   ├── src/            源码
│   └── dist/           预构建产物（入库，后端直接挂载）
├── 云端收集箱/          独立部署的云端家长收图服务（Docker + Caddy）
├── macos-app/          Mac 版 .app / .dmg 打包（Swift 外壳 + 内置 Python）
├── data/               运行时数据（不入库）
├── pyproject.toml      根打包配置：uvx 入口 wqh-server / wqh-mcp
├── install_and_run.sh  macOS 一键安装脚本
└── install_and_run.ps1 Windows 一键安装脚本
```

运行时只有**一个进程**：uvicorn 跑 `app.main:app`，同时提供

| 地址 | 内容 |
|---|---|
| `/api/*` | 业务 REST 接口 |
| `/mcp` | MCP Streamable HTTP 端点 |
| `/*` | 挂载 `frontend/dist` 的 SPA（含家长端 `/h5/:token`） |

后台线程：调度器（`scheduler.py`，每 30 秒一轮）、旧任务线程池（`jobs.py`）、并行处理队列（`workqueue.py`）。

### 核心业务流程

```
家长/学生/老师上传（本机 H5 或云端收集箱）
      │  uploads → pages（PDF 拆页、图片规范化）
      ▼
周期汇总 / 定时触发 → 切题（workqueue: cut_pages）→ question_cuts
      ▼
老师手动勾选错题 → 结构化 + 错因分析（workqueue: structure_wrong）→ wrong_items / wrong_item_kps
      ▼
教辅 PDF 拆题（workqueue: book_parse / books_batch_parse）→ book_questions + FTS5
      ▼
错题 ↔ 教辅匹配（matching.py）→ 组合讲义 handouts / handout_items
      ▼
导出：A4 讲义 HTML、.gddoc.md、错因报告、出卷报告、.qcards/.json/.zip；MCP 对外提供只读数据
```

设计原则：**不做自动批改**。AI 只切题、读题、分析老师勾选的错题；学生归属等拿不准的判断一律交给老师。

---

## 2. 本地开发

### 2.1 后端

```bash
cd backend
uv sync                         # 创建 backend/.venv，含 dev 组的 pytest
uv run python -m app --lan      # 默认端口 8770
```

命令行参数（`app/__main__.py`）：`--lan`、`--port`。

> 注意：`WQH_LAN` 默认是 `1`，所以**不加 `--lan` 也会监听 0.0.0.0**（局域网可访问）。只想本机访问时，要设 `WQH_LAN=0`：
>
> ```bash
> WQH_LAN=0 uv run python -m app
> ```

可选本地 MinerU：`uv pip install "mineru>=4.3.0"`（根 `pyproject.toml` 的 `mineru` extra）。

### 2.2 前端

```bash
cd frontend
npm install
npm run dev      # http://localhost:5174，/api 代理到 127.0.0.1:8770
npm run build    # tsc -b 类型检查 + vite build → frontend/dist
```

**`frontend/dist` 是入库的**：后端和 `uvx` 安装都直接用它。改完前端源码必须 `npm run build` 并把 `dist` 一起提交，否则用户拿到的还是旧界面。构建会换掉带哈希的文件名，旧文件被删除、新文件需要 `git add`。

### 2.3 一键启动

`启动错题周集H5.command`（macOS 双击）：先停掉占用 8770 的旧进程，再用 `backend/.venv` 启动并打开浏览器。

### 2.4 多机开发注意

本目录通过 Syncthing 在多台电脑间同步，`.stignore` 排除了 `.venv`、`node_modules`、`/wrong-question-h5/data`、数据库等。所以：

- 每台电脑要各自 `uv sync`、`npm install`；
- 每台电脑的 `data/`（数据库、设置、密钥）互相独立；
- `settings.json` 里的本机路径（如 `engines.tiku_agent.command`）只对写入它的那台电脑有效。

---

## 3. 配置

### 3.1 数据目录

`config.py` 决定数据目录（`DATA_DIR`）：

1. 环境变量 `WQH_DATA_DIR`；
2. 源码运行时为仓库下的 `data/`；
3. `uvx` 安装运行时为 `~/WrongQuestionH5/data`。

目录内容：

| 路径 | 内容 |
|---|---|
| `app.db` | SQLite（WAL 模式） |
| `settings.json` | 运行时设置（含明文密钥，**切勿提交或外发**） |
| `files/uploads` `pages` `cuts` `books` `crops` | 原始上传、拆页图、切题图、教辅、裁剪图 |
| `cache/` | 临时缓存 |
| `server.log` | 服务日志 |

`data/` 已在 `.gitignore` 中排除。

### 3.2 环境变量

| 变量 | 作用 |
|---|---|
| `WQH_DATA_DIR` | 数据目录 |
| `WQH_PORT` | 端口，默认 8770 |
| `WQH_LAN` | 默认 `1`：监听 0.0.0.0，并在接口中展示局域网地址；设为 `0` 时只监听 127.0.0.1 |
| `WQH_FRONTEND_DIST` | 前端产物目录 |
| `WQH_DEFAULT_CUT_ENGINE` / `WQH_DEFAULT_PARSE_ENGINE` | 默认切题 / 解析引擎 |
| `WQH_MINERU_API_TOKEN` | MinerU 云端 Token |
| `WQH_GEMINI_API_KEY` / `_BASE_URL` / `_MODEL` | Gemini API |
| `WQH_OPENAI_API_KEY` / `_BASE_URL` / `_MODEL` | OpenAI 兼容 API |
| `WQH_CLOUD_INBOX_URL` / `WQH_CLOUD_INBOX_SECRET` | 云端收集箱地址与同步密钥 |

环境变量只在 `settings.json` 对应项为空时生效（`_apply_env_defaults`）。

### 3.3 settings.json

默认值见 `config.py` 的 `DEFAULT_SETTINGS`，读写规则：

- `load_settings()` 每次从磁盘读取并与默认值合并，改动即时生效；
- `save_settings(patch)` 深度合并后写回，带线程锁；
- **密钥字段**（各引擎的 `api_key`、`api_token`，以及 `cloud_inbox.sync_secret`）：
  - 对外一律经 `public_settings()` 打码，变成 `xxx_set` / `xxx_masked`；
  - 前端提交空字符串表示“不修改”，提交 `null` 表示“清空”；
- `PUT /api/settings` 只接受白名单字段（`routes_system.py` 的 `allowed`），新增设置项要同时加进白名单；
- URL 类字段经 `_sanitize_http_url` 校验，必须以 `http://` 或 `https://` 开头。

主要设置项：`default_cut_engine`、`default_parse_engine`、`match_threshold`、`concurrency`（旧线程池）、`queue_concurrency`（并行队列，4/8/12）、`render_dpi`、`custom_error_tags`、`public_base_url`、`cloud_inbox`、`weekly_schedule`、`engines.*`。

---

## 4. 后端模块

| 模块 | 职责 |
|---|---|
| `main.py` | 创建 FastAPI、注册路由、挂载 SPA、启动时初始化数据库并恢复队列和调度器 |
| `config.py` | 路径、环境变量、设置读写与打码 |
| `db.py` | 建表 `SCHEMA`、列迁移 `MIGRATIONS`、线程安全连接与 `q` / `q1` / `insert` / `update` / `execute` |
| `routes_collect.py` | 班级、周期、采集链接、H5 上传、拆页、切题、勾选错题；`_ingest_files` 是所有上传入口共用的入库函数 |
| `routes_students.py` / `students.py` | 学生名册、作业姓名识别与归属（匹配在本机做） |
| `routes_wrong.py` | 错题结构化与错因分析 |
| `routes_books.py` | 教辅上传、目录、按页拆题、FTS5 题目检索 |
| `routes_handouts.py` | 错题→教辅匹配、讲义组合、各种导出 |
| `matching.py` | 知识点归一、FTS5 检索、匹配打分 |
| `routes_graph.py` / `kpgraph.py` / `backfill_kps.py` | 知识星云（错题↔知识点图谱），以及旧数据补建关联 |
| `routes_qcards.py` / `qcards.py` | 题卡转换（.qcards / .json / .zip）、24 门课程知识点树匹配 |
| `export.py` / `reports.py` / `charts.py` / `mathfmt.py` | 讲义 HTML、学情与出卷报告、离线 SVG 图表、离线公式排版 |
| `routes_queue.py` / `workqueue.py` | 并行处理队列及其控制接口 |
| `jobs.py` | 旧的后台任务线程池（周期汇总等单任务），支持取消、进度、启动恢复 |
| `scheduler.py` | 每周定时汇总、周期到期检查、云端收集箱自动拉取 |
| `telemetry.py` | 算力与 Token 消耗统计 |
| `routes_system.py` | 健康检查、系统信息、设置、引擎测试与发现、文件下载、演示数据 |
| `routes_cloud.py` / `cloud_sync.py` | 云端收集箱：连通测试、接入码、邀请码开通、推送 / 撤销链接、拉取提交 |
| `routes_mcp.py` / `mcp_server.py` | MCP（HTTP 与 stdio 两种协议共用一套工具实现） |
| `pdfutil.py` | PDF 页数、渲染、裁剪与图片规范化 |

### 4.1 接口一览

全部挂在 `/api` 下（MCP 例外）。

| 分组 | 主要接口 |
|---|---|
| 系统 | `GET /health`、`GET /system/info`、`GET/PUT /settings`、`/engines*`、`/telemetry/*`、`/dictionaries*`、`/jobs*`、`GET /files/{rel_path}`、`POST /demo/seed` |
| 采集 | `/classes`、`/cycles`、`/collect-links`（增删改查）、`GET/POST /h5/{token}`（家长端）、`POST /cycles/{id}/uploads`（老师端）、`/cycles/{id}/pages`、`/cycles/{id}/summarize`、`/cycles/{id}/cut`、`/pages/{pid}/cuts`、`/cuts/{id}`、`/cycles/{id}/cuts/batch-select` |
| 学生 | `/students`（含 `/bulk`）、`/cycles/{id}/assignments`、`/cycles/{id}/read-names`、`/students/{sid}/wrong-items`、`/wrong-items/{wid}/practice-records` |
| 错题 | `POST /cycles/{id}/structure-wrong`、`/wrong-items`、`/wrong-items/{wid}/reanalyze` |
| 知识星云 | `/knowledge-graph`、`/knowledge-points`、`/wrong-items/{wid}/kps`、`/wrong-items/{wid}/practice` |
| 教辅 | `/books`、`/books/{bid}/toc*`、`/books/{bid}/parse`、`/books/batch-parse`、`/books/{bid}/parse-batches`、`/book-questions` |
| 讲义 | `/handouts/compose`、`/handouts/{hid}`、`/handouts/{hid}/rematch`、`/reorder`、`/export.html`、`/export.gddoc.md`、`/mistake-report.html`、`/exam-report.html`、`/handout-items/{iid}`、`/ai-variants/{vid}` |
| 题卡 | `/qcards/courses`、`/qcards/lookup`、`/qcards/convert`、`/qcards/enrich`、`/qcards/download`、`/qcards/history*` |
| 队列 | `GET/PATCH /queue`、`POST /queue/{jid}/pause` `resume` `cancel` `retry` |
| 云端收集箱 | `/cloud-inbox/status`、`/test`、`/apply-code`、`/register-invite`、`/pull`、`/links/{lid}/push` |
| MCP | `GET/POST/DELETE /mcp`、`GET /api/mcp/info`、`POST /api/mcp/workbuddy-install` |

> **安全提示**：除家长端 `/api/h5/{token}*` 校验 token 外，其余接口**没有鉴权**。服务默认就监听 0.0.0.0（见 §2.1），同一局域网的任何人都能调用，包括修改设置和云端配置。在不可信网络（如学校公共 Wi-Fi）请用 `WQH_LAN=0` 启动，也不要把 8770 端口直接暴露到公网。家长需要在外网提交时，用云端收集箱。

---

## 5. 数据库

SQLite，WAL 模式，`db.py` 中 `SCHEMA` 用 `CREATE TABLE IF NOT EXISTS` 建表。

| 领域 | 表 |
|---|---|
| 采集 | `classes`、`students`、`cycles`、`collect_links`、`deleted_cloud_tokens`、`uploads`、`pages` |
| 切题与错题 | `question_cuts`、`wrong_items`、`wrong_item_kps`、`student_practice` |
| 教辅 | `books`、`book_toc`、`book_pages`、`book_parse_batches`、`book_questions`、`book_questions_fts`（FTS5） |
| 讲义与导出 | `handouts`、`handout_items`、`ai_variant_history`、`qcard_exports` |
| 任务与统计 | `jobs`、`work_units`、`engine_runs` |

### 5.1 改表规则

- **新表**：加到 `SCHEMA`，必须用 `IF NOT EXISTS`；
- **给已有表加列**：在 `MIGRATIONS` 末尾追加 `(表, 列, 声明)`，`init()` 启动时自动 `ALTER TABLE`。不要改 `SCHEMA` 里已有表的定义：老数据库不会重新建表，新列只能靠 `MIGRATIONS` 补上；
- **索引**：写在 `init()` 里，用 `CREATE ... IF NOT EXISTS`；
- **数据回填**：参考 `backfill_kps.py`，默认试运行，`--apply` 时先备份再写入；
- 动手前先备份 `data/app.db`（可参考 `data/backup-*` 目录的做法）。

### 5.2 重要字段

- `uploads.external_id`：云端提交的幂等键，格式 `cloud:{提交id}:{文件id}`，有部分唯一索引 `ux_uploads_ext`；
- `collect_links`：`student_id` / `student_name`（专属链接）、`show_roster`（是否展示花名册）、`is_cloud` / `cloud_url`（是否已推送云端）；
- `deleted_cloud_tokens`：本机删除过的云端链接 token，拉取时据此丢弃残留提交（见 §8）。

---

## 6. 引擎

`engines/__init__.py` 的 `get_engine(name, purpose)` 按名字创建引擎；`purpose` 为 `"cut"`（切题）或 `"parse"`（解析），未指定名字时分别取 `default_cut_engine` / `default_parse_engine`。

| 名称 | 实现 | 说明 |
|---|---|---|
| `mock` | `mock.py` | 无需 Key，结果确定，用于测试和演示 |
| `docling` | `docling_engine.py` | 本地开源版面解析，0 Token |
| `mineru_local` / `mineru_cloud` | `remote.py` | MinerU 本地 API / 云端 v4 |
| `gemini_api` / `openai_compat` | `remote.py` | 视觉大模型 API |
| `codex_cli` / `antigravity_cli` | `remote.py` | 调用本机 CLI |
| `tiku_agent` | `tiku.py` | 通过 `pi` CLI 复用题库 Agent 的模型和登录，不复制凭证 |

接口定义在 `engines/base.py` 的 `QuestionPipelineAdapter`：

```
configured() / test()
detect_question_cuts(image, subject)          # 切题坐标
read_student(image)                           # 读作业上的姓名学号
structure_and_diagnose(cut_image, subject)    # 错题结构化 + 错因
read_toc(images) / parse_book_page(image, subject, page_text)
generate_variant / generate_setter_report / generate_qcard_solutions
```

视觉大模型类引擎继承 `VLMBaseEngine`，只需实现 `_call(prompt, images) -> str`。

**新增引擎**：

1. 实现类；
2. 在 `get_engine` 中注册；
3. 在 `list_engines` 和 `DEFAULT_SETTINGS["engines"]` 中补上默认配置；
4. 前端设置页加表单；
5. 有密钥字段时，字段名用 `api_key` 或 `api_token`，这样会自动打码。

错误约定：抛 `EngineError`；额度用尽抛 `QuotaExceeded`，或让错误信息能被 `workqueue.is_quota` 识别。**引擎失败时直接报错，不要悄悄回退到 Mock。**

---

## 7. 并行处理队列（workqueue）

切题、错题分析、教辅拆题、作业姓名识别共用一个队列。一页或一题是一条 `work_units` 记录，所属任务记在 `jobs`。

- 注册处理器：`workqueue.HANDLERS["<kind>"] = workqueue.Handler(purpose, label, run, finish, failed)`，例子见 `routes_collect.py`（`cut_pages`、`read_names`）、`routes_wrong.py`（`structure_wrong`）、`routes_books.py`（`book_parse`、`books_batch_parse`）；
- 提交：`workqueue.submit(kind, ref_type, ref_id, units, engine, payload)`；
- 并发数由 `queue_concurrency` 决定，上限 12。多个文件轮流取页，一起推进；
- `LOCAL_ENGINES`（`mineru_local`、`docling`）同时只跑一页，避免抢内存；
- 超时和限流自动重试，最多 3 次，等待时间按次数翻倍；
- 额度用尽时，同一引擎的所有任务整体暂停，不会自动换引擎；
- 服务重启后，未完成的记录退回等待，任务显示“已暂停”，由老师点继续（`recover()`）。

---

## 8. 云端收集箱

### 8.1 组成

- **云端服务** `云端收集箱/app.py`：单独部署，版本 1.2.0，有自己的 `inbox.db`。按 `teacher_id` 隔离数据，每位老师一个同步密钥。部署和管理见 [云端收集箱/部署说明.md](云端收集箱/部署说明.md)，环境变量见 `.env.example`（`SYNC_SECRET`、`MAX_FILE_MB`、`MAX_FILES_PER_UPLOAD`、`RATE_LIMIT_PER_MIN`、`RETAIN_PULLED_DAYS`）；
- **本机客户端** `cloud_sync.py`，以及路由 `routes_cloud.py`。

### 8.2 同步协议

所有请求都带 `X-Sync-Secret` 请求头。

| 云端接口 | 用途 |
|---|---|
| `GET /api/sync/ping` | 连通测试，返回老师名、链接数、待拉取数 |
| `POST /api/sync/links` | 推送 / 更新采集链接（停用、改标签、改花名册也走这里） |
| `POST /api/sync/links/{token}/revoke` | 撤销链接 |
| `GET /api/sync/submissions?status=pending&after_id=&limit=` | 按 id 游标分页列出待拉取提交 |
| `GET /api/sync/submissions/{sid}/files/{fid}` | 下载文件 |
| `POST /api/sync/submissions/ack` | 回执，云端标记为已拉取，7 天后清理原图 |
| `POST /api/auth/redeem-invite` | 老师用邀请码自助开通（无需密钥） |

### 8.3 拉取规则（`pull_pending_submissions`）

- 同一时间只允许一次拉取（`_pull_lock`），每轮最多翻 10 页；
- 幂等：每个文件按 `external_id = cloud:{sid}:{fid}` 去重，已入库的跳过。一条提交的所有文件都入库成功才回执；有失败的下次只补拉缺的文件；
- 学生归属以本机为准：专属链接用本地链接上的学生；否则只认属于本班的学生 id；
- 本机找不到链接或周期时：
  - token 在 `deleted_cloud_tokens` 中（本机删除过）→ 回执并丢弃；
  - 否则（可能属于共用同一密钥的另一台电脑）→ 跳过，不回执，也不算失败；
- 调度器每 30 秒检查一次，满足间隔 `pull_interval_sec`（最少 30 秒）才拉取，失败也会按间隔退避。

### 8.4 修改约定

- 删除云端链接或删除周期时，先调用 `_remember_deleted_cloud_token`，再调用 `revoke_cloud_link`；
- `revoke_cloud_link` 在未配置、网络失败或云端报错时抛 `CloudSyncError`。调用方捕获后通过响应里的 `warning` / `warnings` 告诉老师，不要静默吞掉；
- 测试连通时，如果地址和已保存的不同，必须同时提供新密钥，防止把真实密钥发到别的地址（`routes_cloud.py` 的 `/test`）；
- 云端和本机都有上传限制（单次 12 个文件、单个 15MB、每分钟 30 次），改动时两边保持一致。

---

## 9. 家长端 H5

- 页面：`frontend/src/pages/H5CollectPage.tsx`，路由 `/h5/:token`。本机链接和云端链接共用这个页面；
- `GET /api/h5/{token}` 只返回最少信息：只有 `show_roster` 开启时才返回花名册，不返回其他同学的上传记录；
- 上传入口 `POST /api/h5/{token}/uploads` 做的事：
  - 校验链接是否有效、是否过期；
  - 限流，检查文件数量和大小；
  - 专属链接强制使用链接上的学生，展示花名册时只认本班学生；
  - 不自动给陌生姓名建档（`auto_create_student=False`）；
- 返回 `{ok, pages_count, skipped, errors}`。文件全部无法识别时返回 422，前端提示具体原因；部分失败时列出失败的文件名。

---

## 10. MCP

- 工具定义和实现在 `mcp_server.py`，共 12 个，均以 `wqh_` 开头，清单见 [SKILL.md](SKILL.md)；
- stdio 模式：`python -m app.mcp_server`，或用入口 `wqh-mcp`；
- HTTP 模式：`routes_mcp.py` 在 `/mcp` 上复用同一套工具；
- 新增工具：在工具列表中加 schema 并实现分发，同步更新 SKILL.md、README 的工具数量，并在 `tests/test_mcp.py` 里补用例；
- MCP 以只读为主，不要通过 MCP 暴露设置或密钥。

---

## 11. 前端

- 入口 `src/main.tsx`，路由在 `src/App.tsx`：

| 路由 | 页面 |
|---|---|
| `/` | 周集切题（CycleWorkspacePage） |
| `/collect` | 老师端采集（H5CollectPage） |
| `/h5/:token` | 家长 / 学生端采集（H5CollectPage，不带侧栏） |
| `/books` | 教辅拆题（BooksPage） |
| `/students`、`/students/:id` | 学生名册与详情 |
| `/handouts`、`/handouts/:id` | 讲义组合（HandoutComposePage） |
| `/nebula` | 知识星云（懒加载，`components/nebula/`） |
| `/settings` | 引擎、定时、云端收集箱、MCP 设置 |

- 数据请求：`src/api/client.ts` 提供 `apiGet`、`apiPost`、`apiPatch`、`apiPut`、`apiDelete`、`uploadWithProgress`、`toast`；类型在 `src/api/types.ts`。服务端状态用 TanStack Query 管理；
- 出错提示：`apiXxx` 默认自动弹出错误提示（传 `silent=true` 关闭）。`uploadWithProgress` 失败时会 reject，调用方要自己 `catch` 并 `toast`；
- 样式用 Tailwind，配置在 `tailwind.config.js`；图标用 `lucide-react`，二维码用 `qrcode.react`。

---

## 12. 测试

```bash
cd backend
uv run pytest -q
```

| 文件 | 覆盖 |
|---|---|
| `test_flow.py` | 主流程端到端：上传 → 切题 → 选错 → 结构化 → 教辅拆题 → 匹配 → 讲义 → 导出；多本拆题 |
| `test_cut_jobs.py` / `test_queue.py` | 切题任务与并行队列（重试、暂停、额度、恢复） |
| `test_students.py` | 名册与作业归属 |
| `test_graph.py` | 知识星云 |
| `test_qcards.py` | 题卡转换 |
| `test_mcp.py` | MCP 工具 |
| `test_tiku.py` | 题库 Agent 引擎 |
| `test_cloud.py` | 云端收集箱与家长上传：拉取幂等、部分失败补拉、已删除 / 未知 token、专属链接归属、撤销失败告警、测试连通不泄露密钥、上传数量 / 大小 / 限流 / 过期校验 |

- 测试用 `WQH_DATA_DIR` 指向临时目录，使用 Mock 引擎，不会动真实数据，也不调用外部服务；
- 所有测试文件在同一进程里共用一个临时数据目录（第一个被导入的测试模块决定），每个测试用自己的 fixture 清理相关表；
- `test_cloud.py` 用 `httpx.MockTransport` 在内存中模拟云端（`FakeCloud`），通过 monkeypatch `httpx.Client` 注入。新增同步接口时，在 `FakeCloud.handler` 里补对应路径；
- `main.py` 导入时就会启动调度器线程，涉及云端的测试要关掉 `cloud_inbox.auto_pull`，避免后台自动拉取与测试抢数据；
- 提交前至少跑一遍：`uv run pytest -q`，以及 `cd frontend && npm run build`（其中的 `tsc -b` 就是类型检查）。

---

## 13. 打包与发布

| 渠道 | 方式 |
|---|---|
| `uvx` | 根 `pyproject.toml` 用 hatchling 把 `backend/app` 打成 `app` 包，并把 `frontend/dist` 打进 `app/assets/frontend_dist`。入口：`wqh-server`、`wqh-mcp` |
| 一键脚本 | `install_and_run.sh` / `.ps1`：安装 uv，克隆仓库，`uv sync`，写入 WorkBuddy MCP 配置并启动 |
| Mac 版 | `macos-app/build_dmg_arm64.sh`：内置 CPython 3.12、精简 `.venv` 和 MinerU 小模型组，生成 `.app` 和 `.dmg`。可用环境变量 `MINERU_TORCH_SRC`、`STRIP_DOCLING_CACHE` 调整 |
| 云端收集箱 | 上传到服务器后执行 `./deploy.sh`（Docker Compose + Caddy 自动申请 HTTPS） |

**发版检查清单**

1. `uv run pytest -q` 全部通过；
2. `npm run build`，提交新的 `frontend/dist`（含新增和删除的哈希文件）；
3. 三处版本号保持一致：`config.py` 的 `VERSION`、根目录和 `backend/` 的 `pyproject.toml`，以及 `build_dmg_arm64.sh` 的 `APP_VERSION`；
4. 改了表结构：确认已经走 `MIGRATIONS`，并用一份旧数据库试启动一次；
5. 改了接口或工具：同步更新 README、SKILL.md 和本文件；
6. 确认 `data/`、`.env`、`settings.json` 和任何密钥都没有被加入提交。

---

## 14. 代码约定

- Python 文件开头写 `from __future__ import annotations`；模块首行 docstring 用一句中文说明职责；
- 面向用户的报错用中文，抛 `HTTPException(状态码, "说明")`；
- 路由文件只做参数校验和组装，可复用的逻辑放到对应的业务模块；
- 可能产生循环导入的地方，在函数内部延迟导入（如 `routes_collect` 中的 `from . import cloud_sync`）；
- 隐私：学生电话只存本机，不发给 AI，列表中打码；家长端默认不展示花名册；密钥只以打码形式返回给前端；
- 本仓库的 Git 历史使用 Conventional Commits（`feat:`、`docs:` 等）。
