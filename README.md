# 错题星航 · 错题周集与举一反三排版工作台（wrong-question-h5）

<p align="center">
  <img src="https://img.shields.io/badge/%E5%BE%AE%E4%BF%A1%E8%81%94%E7%B3%BB-guoduai01-07C160?style=for-the-badge&logo=wechat&logoColor=white" alt="微信号 guoduai01" />
  <a href="https://github.com/jasonmuxuan/wrong-question-h5/releases/latest">
    <img src="https://img.shields.io/github/v/release/jasonmuxuan/wrong-question-h5?label=%E6%9C%80%E6%96%B0%E7%89%88%E6%9C%AC&style=for-the-badge&color=2563EB" alt="最新版本" />
  </a>
</p>

面向 **家长 / 学生 / 老师** 三端 H5 采集、定时周期汇总、只切题选错、错题结构化与错因分析、教辅 PDF 拆题匹配、上课讲义组合排版、题卡（`.qcards` / `.json`）转换与 **WorkBuddy MCP** 接入的全流程工作台。

---

## 💬 联系作者 / 进群交流与技术支持

> [!IMPORTANT]
> ### 🔥 微信联系 / 进群交流 / 反馈建议
> ## 微信号：`guoduai01`（点击右侧复制按钮直接复制）
> 遇到安装部署、引擎配置、教辅拆题、公式排版或新版本使用问题，欢迎扫码或直接添加微信号 **`guoduai01`** 联系交流！

<div align="center">
  <img src="./assets/wechat-qr.jpg" alt="作者微信二维码（微信号：guoduai01）" width="240" />
  <br />
  <h3>👆 微信扫码添加 · 微信号：<code>guoduai01</code> 👆</h3>
</div>

---

## 🚀 最新更新（`v0.3.0`）

- **公式渲染全面升级（对齐题卡 KaTeX + mhchem 规范）**：前端与离线导出 HTML（上课讲义、错题重排卷、错题分析报告、出卷报告）全链路切换 **KaTeX + mhchem** 离线渲染（完整内联 20 个 `.woff2` 字体，零外网依赖、打印 PDF 无错位）；从 JSON 提取状态机到渲染层彻底根治 `begincases`、`racα2` / `-↑racα2` 及裸 `\frac` 露出源码问题；「转题卡」弹窗新增所见即所得「**题卡渲染预览**」标签页；教辅页提供「**修复历史公式**」一键清洗历史入库数据。
- **切题与教辅拆题精准度全面提升**：新增统一版面定位与坐标系纠偏引擎，支持整页级坐标归一化与 Gemini `[y,x,y,x]` 轴序反转检测、双栏教辅与 `【例5】`/`【变式2】` 精准识别、自动过滤知识点标题并分离【答案】/【解析】出题框、原生文字层 PDF 物理坐标保守回锚 + 双层扫描 OCR 伪文字层熔断、自动过滤纯文本/单公式假配图。
- **教辅题卡交互与重框闭环**：补全展示选择题 A/B/C/D 选项，区分「题目配图」与可折叠「原页切图对照」，新增可视化「**修框**」重裁弹窗（支持一键清除误切配图）与单页「**重拆P{n}**」（自动保护已有讲义引用防空白）。

---

## 核心能力（无自动批改）

1. **三端 H5 采集**：手机浏览器或扫码链接按「班级 / 学生 / 周期」上传一周错题照片或 PDF。
2. **定时 / 手动汇总**：支持设置每周定时汇总或一键触发切题。
3. **只切题 + 手动选错**：自动切出页面每道题的坐标框（支持手动拖拽增删改框），人工勾选真正的错题。
4. **结构化 + 错因分析**：只对选中错题提取题干/公式/选项/知识点并做错因诊断；同时区分「学生错因」与「纯解题答案解析」。
5. **教辅 PDF 拆题 + FTS5 搜题匹配**：上传教辅 PDF 拆题入库，按知识点与题干匹配举一反三变式题，支持 AI 变式。
6. **多格式导出 & 题卡转换（v1.4.6）**：
   - 导出自包含 A4 上课讲义 HTML、`.gddoc.md`、错因学情报告、命题者视角出卷报告；
   - 将 **错题原题、教辅题目、举一反三变式** 转换为 `question-card-extractor-chat` v1.4.6 规范的 `.qcards` (JSONL) / `.json` / 含图 `.zip`，内置 24 门课程知识点树匹配与转换历史记录。
7. **WorkBuddy / AI 客户端 MCP 接入**：内置 **12 个 MCP 工具**，同时提供 **Streamable HTTP**（`http://127.0.0.1:8770/mcp`）与 **stdio** 两种协议。

---

### 多份一起拆（`/books`）

勾选几份教辅或试卷（PDF、图片都行）一起拆，默认同时处理 8 页，可选 4 / 8 / 12，几份轮流推进。可以暂停、继续、取消、单页重试；超时和限流自动重试。引擎额度用完会自动暂停，等额度恢复后继续，或由老师换引擎，不会自动换。服务重启后任务停在“已暂停”，点继续从断点接着做。本机引擎（MinerU、Docling）同时只跑 1 页。

### 学生名册与归属（`/students`，周集切题的“认学生”）

名册记姓名、学号、电话，可从表格整列粘贴。切题时顺带读作业上的姓名和学号，比对在本机做：学号和姓名都对上，或没写学号且姓名全班唯一，才自动归属；其余由老师选。学生页列出错题，每道举一反三可标“没做 / 还不会 / 会了”。电话只存本机，不发给 AI，列表打码。

### 知识星云（`/nebula`）

错题按考查的知识点连成星云：一个学科一团，同一道题考到两个学科时用金色弧线相连。点红色错题标签可看错题，以及教辅里按知识点关联的举一反三题。AI 给出的跨学科关联先显示为虚线，老师确认后才变实线。

**从旧版本升级**：已有错题需要补建一次关联，否则会显示为“还没有对应知识点”。在 `backend` 目录运行：

```bash
python -m app.backfill_kps          # 试运行，只打印清单
python -m app.backfill_kps --apply  # 自动备份数据库后写入
```

## 一键在本地打开使用（Windows & macOS 通用）

> 你不需要自己安装 Node.js 或手动配置 Python，脚本会自动安装 `uv` 与独立 Python 3.12 环境。
> - 技术向安装步骤请看 **[安装与使用指南（INSTALL.md）](INSTALL.md)**
> - 零基础图文版请下载用浏览器打开 **[小白使用说明书（使用说明书-小白版.html）](使用说明书-小白版.html)**

### 方式 1：让 WorkBuddy 一句话帮你部署并操作（推荐）

打开 **WorkBuddy**，直接把仓库地址发给它：

> 帮我读取 `https://github.com/jasonmuxuan/wrong-question-h5` 里的 `SKILL.md`，把这个项目部署到本地并启动，同时接入它的 MCP 服务，之后我就可以直接让你读取错题和讲义数据。

或直接在 WorkBuddy 的 MCP 配置（macOS：`~/.workbuddy/mcp.json`；Windows：`%USERPROFILE%\.workbuddy\mcp.json`）中添加免 Clone 的 `uvx` 入口：

```json
{
  "mcpServers": {
    "wrong-question-h5": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/jasonmuxuan/wrong-question-h5", "wqh-mcp"]
    }
  }
}
```

### 方式 2：一行命令一键拉取、配置 MCP 并启动

- **macOS（Terminal）**：
  ```bash
  curl -fsSL https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.sh | bash
  ```
- **Windows（PowerShell）**：
  ```powershell
  irm https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.ps1 | iex
  ```

启动后浏览器会自动打开：`http://127.0.0.1:8770/handouts`
在「引擎定时」页面（`http://127.0.0.1:8770/settings`）可随时查看与复制 MCP 链接或一键切换 WorkBuddy 接入方式。

### 方式 3：免 Clone 极速体验（需已安装 `uv`）

```bash
uvx --from git+https://github.com/jasonmuxuan/wrong-question-h5 wqh-server --lan --port 8770
```

*(注：通过 `uvx` 直接运行时，个人数据库与文件默认保存在 `~/WrongQuestionH5/data`；若需本地离线 MinerU 4.3 模型支持，请用方式 2 clone 后在 `backend/` 下安装 `mineru`。)*

---

## 开发者本地源码运行

> 模块结构、接口、数据库、引擎、队列、云端收集箱同步协议、测试与发版清单，见 **[开发文档（DEVELOPMENT.md）](DEVELOPMENT.md)**。

```bash
# 后端
cd backend
uv sync
uv run python -m app --lan   # 默认端口 8770

# 前端热更新开发（可选，仓库已自带预构建 frontend/dist）
cd frontend
npm install && npm run dev   # http://localhost:5174（代理 /api -> 8770）
```

### 本地题库 Agent（pi）

在「引擎定时 → 本机算力自动读取与连接」中，可读取 `~/.tikuagent/agent` 的题库 Agent 模型与登录。选择支持图片的模型后点「设为默认算力」，同时用于切题、错题结构化和教辅拆题；「测试连通」会保存当前模型选择再执行真实请求。模型调用禁用工具、扩展、MCP 和技能，不复制 Key；失败会报错，不回退 Mock。默认命令为 `~/.local/bin/pi`，其他安装位置可调整 `data/settings.json` 的 `engines.tiku_agent.command`、`agent_dir`。

本机验收（2026-12-06）：发现 27 个模型，`gpt-6.2-sol` 真实连通通过；合成图片上传 → 切题 → 选错 → 正确答案与错因分析，以及合成 PDF 教辅拆题均通过。16 项回归测试、前端构建和独立只读审校通过。尚未逐一实测全部模型或真实学生批次。

---

<div align="center">
  <b>💬 需要帮助、反馈建议或进群交流？添加作者微信：<code>guoduai01</code></b>
</div>
