# 错题星航工作台（wrong-question-h5）安装与使用指南

支持 **macOS（M 芯片 / Intel）**、**Windows（x64）** 一键部署本地运行，并支持直接接入 **WorkBuddy**（通过 MCP 协议读取与导出错题、教辅题库、讲义和 `.qcards` 题卡）。

GitHub 仓库地址：<https://github.com/jasonmuxuan/wrong-question-h5>

---

## 方式一：直接让 WorkBuddy 帮你安装并操作（推荐，零命令操作）

如果你已经安装了 **WorkBuddy**，直接新建对话，把下面这段话发给 WorkBuddy：

> 请读取 `https://github.com/jasonmuxuan/wrong-question-h5` 中的 `SKILL.md` 和 `INSTALL.md`，帮我把这个项目部署到本地并启动在 8770 端口，同时把它的 MCP 服务写入我本机的 WorkBuddy 配置中。

完成后重启或刷新 WorkBuddy 的 MCP 连接，即可直接在对话里让 WorkBuddy 调用你的错题、教辅和讲义数据。

---

## 方式二：macOS 一键安装与启动

### 1. 打开终端执行一键命令

打开 macOS 自带的「终端（Terminal）」，粘贴以下整行命令并回车：

```bash
curl -fsSL https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.sh | bash
```

脚本会自动完成以下事情：
1. 检查是否安装 `uv`，未安装则自动安装；
2. 克隆仓库到 `~/wrong-question-h5`（如果目录已存在则自动 `git pull` 更新）；
3. 自动安装 Python 3.12 并配置 `backend/.venv` 依赖；
4. 若本机安装了 WorkBuddy（存在 `~/.workbuddy` 或 `/Applications/WorkBuddy.app`），自动把 `wrong-question-h5` 写入 `~/.workbuddy/mcp.json`；
5. 启动服务端（端口 `8770`）并自动打开浏览器进入 `http://127.0.0.1:8770/handouts`。

### 2. 日常再次启动 / 更新版本

- **直接再次执行上面的同一行命令**即可自动更新代码并重启服务；
- 或者在访达中进入 `~/wrong-question-h5`，双击 [启动错题周集H5.command](启动错题周集H5.command) 启动。

### 3. 可选：Apple Silicon（M 芯片）开启本地离线 MinerU

如果希望在完全不连云端、0 Token 的情况下做本地切题与教辅拆题（仅支持 Apple Silicon `arm64`）：

```bash
WQH_WITH_MINERU=1 curl -fsSL https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.sh | bash
```

---

## 方式三：Windows 一键安装与启动

### 1. 打开 PowerShell 执行一键命令

右键开始菜单打开 **Windows PowerShell**（或终端），粘贴以下命令并回车：

```powershell
irm https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.ps1 | iex
```

脚本会自动完成以下事情：
1. 检查并自动安装 `uv`；
2. 克隆仓库到 `%USERPROFILE%\wrong-question-h5`（若电脑未安装 Git，会自动下载 GitHub ZIP 包解压）；
3. 安装 Python 3.12 与后端虚拟环境 `backend\.venv`；
4. 若本机检测到 WorkBuddy（`%USERPROFILE%\.workbuddy` 或已安装 WorkBuddy），自动写入 MCP 配置；
5. 启动服务端并自动打开浏览器访问 `http://127.0.0.1:8770/handouts`。

> **提示**：如果 Windows 提示「在此系统上禁止运行脚本」，可先执行一次下面这句再重新运行安装命令：
> ```powershell
> Set-ExecutionPolicy -Scope CurrentUser RemoteSigned -Force
> ```

### 2. 可选：Windows 开启本地离线 MinerU

```powershell
$env:WQH_WITH_MINERU = "1"
irm https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.ps1 | iex
```

---

## 方式四：免 Clone 极速体验（适合已安装 `uv` 的电脑）

如果你电脑上已经有 `uv`，不拉源码也可以直接启动工作台：

```bash
uvx --from git+https://github.com/jasonmuxuan/wrong-question-h5 wqh-server --lan --port 8770
```

启动后访问 `http://127.0.0.1:8770/handouts`。此模式下个人数据库和上传文件默认保存在：
- macOS：`~/WrongQuestionH5/data`
- Windows：`%USERPROFILE%\WrongQuestionH5\data`

---

## WorkBuddy / AI 客户端 MCP 接入详情

本项目的 MCP 服务提供 **12 个工具**，同时支持 `stdio` 与 `streamableHttp` 两种模式。

### 配置文件位置
- **macOS**：`~/.workbuddy/mcp.json`
- **Windows**：`%USERPROFILE%\.workbuddy\mcp.json`

### 接入方式对比

1. **网页内一键配置（最直观）**：
   启动工作台后打开「引擎定时」页面（`http://127.0.0.1:8770/settings`），滑到底部 **「MCP 数据服务链接」** 卡片：
   - 可一键复制 Streamable HTTP 链接：`http://127.0.0.1:8770/mcp`
   - 可点击「一键以 HTTP 链接接入 WorkBuddy」或「切换 WorkBuddy 为 stdio 直连」自动写入配置文件。

2. **免 Clone 通用 `uvx` 配置**（Mac / Windows 写法完全一致）：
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

3. **Streamable HTTP 配置**（需保持工作台 `8770` 运行）：
   ```json
   {
     "mcpServers": {
       "wrong-question-h5": {
         "type": "streamableHttp",
         "url": "http://127.0.0.1:8770/mcp",
         "timeout": 30000
       }
     }
   }
   ```

### 接入后可以在 WorkBuddy 里这样提问
- “帮我查一下错题工作台现在一共有多少错题、教辅和讲义？”（调用 `wqh_overview`）
- “列出第 1 个周期的错题和错因分析，顺便看看原题图。”（调用 `wqh_list_wrong_items` / `wqh_get_wrong_item`）
- “去教辅题库里搜一下关于凸透镜成像（或化学发展史）的变式题。”（调用 `wqh_search_book_questions`）
- “把讲义 #1 转成 `.qcards` 和 `.json` 题卡格式，并保存到本地目录。”（调用 `wqh_export_qcards`）

---

## 首次使用必看：配置算力引擎

安装启动后，打开 `http://127.0.0.1:8770/settings`（顶部导航「引擎定时」）：
1. **切题 / 拆教辅引擎**：可填入 MinerU Cloud Token、连接本机 MinerU 服务，或直接使用多模态视觉 API；
2. **结构化 / 错因 / 题卡答案解析引擎**：支持一键粘贴 OpenAI 兼容 API（Base URL + Key + 模型名）、Gemini API，或自动连接本机 `codex` / `agy` CLI；
3. 配好后点击 **「测试连通」** 与 **「保存配置」** 即可开始上传图片或教辅 PDF。

---

## 常见问题（FAQ）

1. **8770 端口被占用了怎么办？**
   启动前设置环境变量 `WQH_PORT=8771` 即可换端口启动：
   - macOS：`WQH_PORT=8771 curl -fsSL https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.sh | bash`
   - Windows：`$env:WQH_PORT="8771"; irm https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.ps1 | iex`
2. **手机扫码打不开 H5 上传页？**
   请确保手机与电脑连接在**同一个 Wi-Fi 局域网**下，并允许系统防火墙 / macOS「本地网络」权限放行 Python 监听 `8770` 端口。
3. **自己的题库和错题数据存在哪里？如何备份？**
   - 脚本方式默认保存在 `~/wrong-question-h5/data/`（Windows 为 `%USERPROFILE%\wrong-question-h5\data\`），核心文件为 `app.db`、`settings.json` 与 `files/` 目录；
   - `uvx` 方式默认保存在 `~/WrongQuestionH5/data/`；
   - 备份或迁移时直接复制整个 `data/` 文件夹即可。
4. **Windows 下遇到 `uv` 下载 Python 或依赖较慢？**
   可临时设置 PyPI 镜像后再运行安装脚本：
   ```powershell
   $env:UV_DEFAULT_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
   irm https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.ps1 | iex
   ```
   *(macOS 同理可前置 `UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple`)*
