---
name: wrong-question-h5
description: >
  部署、启动并操作「错题周集与举一反三排版工作台（wrong-question-h5）」（支持 macOS 与 Windows）。
  当用户把本仓库 GitHub 地址发给 WorkBuddy / AI 助手要求本地启动、接入 MCP、或调用已处理好的错题/教辅/讲义/题卡(.qcards/.json)数据时使用。
---

# wrong-question-h5 · WorkBuddy / AI 助手接入指南

## 1. 一键安装与启动（跨平台 macOS / Windows）

### 方式 A：免 Clone 直接通过 `uvx` 运行
需要本机已安装 [`uv`](https://docs.astral.sh/uv/)（若未安装请先安装 `uv`）：

```bash
# 启动 Web 工作台与 Streamable HTTP MCP（默认数据目录 ~/WrongQuestionH5/data）
uvx --from git+https://github.com/jasonmuxuan/wrong-question-h5 wqh-server --lan --port 8770
```

### 方式 B：Clone 到本地运行（推荐，便于持久化与离线 MinerU）
- **macOS**：
  ```bash
  curl -fsSL https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.sh | bash
  ```
- **Windows (PowerShell)**：
  ```powershell
  irm https://raw.githubusercontent.com/jasonmuxuan/wrong-question-h5/main/install_and_run.ps1 | iex
  ```

启动后 Web 界面地址：`http://127.0.0.1:8770/handouts`
算力与 MCP 配置页：`http://127.0.0.1:8770/settings`

## 2. 接入 WorkBuddy MCP

WorkBuddy 配置文件路径：
- macOS：`~/.workbuddy/mcp.json`
- Windows：`%USERPROFILE%\.workbuddy\mcp.json`

### 模式 1：免 Clone `uvx` 接入（推荐分享，Windows/Mac 通用）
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

### 模式 2：Streamable HTTP 接入（当 8770 服务已启动时）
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

### 模式 3：本地 `.venv` stdio 直连（install_and_run 脚本会自动写入）
```json
{
  "mcpServers": {
    "wrong-question-h5": {
      "command": "<INSTALL_DIR>/backend/.venv/bin/python",
      "args": ["-m", "app.mcp_server"],
      "env": {
        "PYTHONPATH": "<INSTALL_DIR>/backend",
        "WQH_DATA_DIR": "<INSTALL_DIR>/data"
      }
    }
  }
}
```
*(Windows 下 Python 路径为 `<INSTALL_DIR>\backend\.venv\Scripts\python.exe`)*

## 3. 可用 MCP 工具清单（12 个）

| 工具名 | 用途 |
| ------ | ---- |
| `wqh_overview` | 查看班级、周期、已结构化错题、教辅题库、讲义总数与最近记录 |
| `wqh_list_cycles` | 列出班级、学生与采集周期统计 |
| `wqh_list_wrong_items` | 按周期/知识点/错因/关键词查询错题 |
| `wqh_get_wrong_item` | 获取单道错题详情（可选返回裁剪原图） |
| `wqh_list_books` | 列出已导入教辅 PDF 与目录 |
| `wqh_search_book_questions` | FTS5 全文检索教辅题库 |
| `wqh_match_book_questions` | 为指定错题自动匹配教辅变式题 |
| `wqh_list_handouts` | 列出已生成讲义 |
| `wqh_get_handout` | 获取讲义完整结构化题目明细 |
| `wqh_export_handout` | 导出讲义（`markdown` / `gddoc_md` / `handout_html` / `mistake_report_html` / `exam_report_html`） |
| `wqh_get_question_image` | 读取错题或教辅裁剪图/配图（返回标准 MCP image） |
| `wqh_export_qcards` | 转换为 `question-card-extractor-chat` v1.4.6 规范的 `.qcards` / `.json`，支持 `enrich: true` 生成纯解题答案解析并匹配 24 门课程知识点树 |
