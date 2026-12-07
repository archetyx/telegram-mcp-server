# Telegram MCP Server

连接桌面 AI 编程会话与个人私密 Telegram 的纯官方 MCP 2.0 移动交互桥——主要面向**暂无官方移动端的 Antigravity 用户**（Desktop App / IDE / `agy` CLI），同时也非常适合**使用第三方/自建 API（无法使用官方订阅云端移动同步）的 Claude Code CLI、Claude Desktop 与 Codex 开发者**。

[![CI](https://github.com/archetyx/telegram-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/archetyx/telegram-mcp-server/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/telegram-mcp-server?color=blue&label=PyPI)](https://pypi.org/project/telegram-mcp-server/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-2.0-purple)](https://modelcontextprotocol.io/)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![LINUX DO](https://img.shields.io/badge/LINUX-DO-FFB003.svg?logo=data:image/svg%2bxml;base64,DQo8c3ZnIHhtbG5zPSJodHRwOi8vd3d3LnczLm9yZy8yMDAwL3N2ZyIgd2lkdGg9IjEwMCIgaGVpZ2h0PSIxMDAiPjxwYXRoIGQ9Ik00Ni44Mi0uMDU1aDYuMjVxMjMuOTY5IDIuMDYyIDM4IDIxLjQyNmM1LjI1OCA3LjY3NiA4LjIxNSAxNi4xNTYgOC44NzUgMjUuNDV2Ni4yNXEtMi4wNjQgMjMuOTY4LTIxLjQzIDM4LTExLjUxMiA3Ljg4NS0yNS40NDUgOC44NzRoLTYuMjVxLTIzLjk3LTIuMDY0LTM4LjAwNC0yMS40M1EuOTcxIDY3LjA1Ni0uMDU0IDUzLjE4di02LjQ3M0MxLjM2MiAzMC43ODEgOC41MDMgMTguMTQ4IDIxLjM3IDguODE3IDI5LjA0NyAzLjU2MiAzNy41MjcuNjA0IDQ2LjgyMS0uMDU2IiBzdHlsZT0ic3Ryb2tlOm5vbmU7ZmlsbC1ydWxlOmV2ZW5vZGQ7ZmlsbDojZWNlY2VjO2ZpbGwtb3BhY2l0eToxIi8+PHBhdGggZD0iTTQ3LjI2NiAyLjk1N3EyMi41My0uNjUgMzcuNzc3IDE1LjczOGE0OS43IDQ5LjcgMCAwIDEgNi44NjcgMTAuMTU3cS00MS45NjQuMjIyLTgzLjkzIDAgOS43NS0xOC42MTYgMzAuMDI0LTI0LjM4N2E2MSA2MSAwIDAgMSA5LjI2Mi0xLjUwOCIgc3R5bGU9InN0cm9rZTpub25lO2ZpbGwtcnVsZTpldmVub2RkO2ZpbGw6IzE5MTkxOTtmaWxsLW9wYWNpdHk6MSIvPjxwYXRoIGQ9Ik03Ljk4IDcwLjkyNmMyNy45NzctLjAzNSA1NS45NTQgMCA4My45My4xMTNRODMuNDI2IDg3LjQ3MyA2Ni4xMyA5NC4wODZxLTE4LjgxIDYuNTQ0LTM2LjgzMi0xLjg5OC0xNC4yMDMtNy4wOS0yMS4zMTctMjEuMjYyIiBzdHlsZT0ic3Ryb2tlOm5vbmU7ZmlsbC1ydWxlOmV2ZW5vZGQ7ZmlsbDojZjlhZjAwO2ZpbGwtb3BhY2l0eToxIi8+PC9zdmc+)](https://linux.do)

[English](README.md) | 简体中文

## 核心特性

- **全格式富媒体输出**：支持 Markdown 摘要（自动转 Telegram HTML，手机单点复制 `code`）、`<blockquote expandable>` 可折叠长日志、代码高亮、URL 预览按钮、多图滑动相册及 `.md`/`.docx`/`.xlsx`/`.pptx`/`.pdf` 文件交付。
- **中途选择与审批**：任务遇分歧时向手机发送单选按钮、`multi_select` 多选勾选框或审批卡片，点击或左滑回复后 **0.5 秒** 本地唤醒继续执行。
- **多窗口隔离与自动容灾**：支持多仓库及同仓库多标签并发；基于 SQLite WAL + OS 文件锁实现单实例轮询与 2.5 秒自动故障接管，任意图文/附件均支持左滑精准路由。
- **确定性零死循环**：`(question_id, asked_at)` 因果对位防止历史残留消息串味；真实区分 `waiting` / `running` / `idle` 状态并内置超时熔断，杜绝无限空转调工具。
- **安全与私密性第一**：100% 纯官方 MCP（零 OAuth 读取、零 CLI 套壳，无封号风险）；强制绑定个人正整数 `USER_ID`（仅限 1对1 私聊，拒绝群聊与陌生账号）；内置机密文件防外泄护栏。

---

## 快速开始

### 1. 安装

```bash
# 推荐：uv 全局安装
uv tool install -U telegram-mcp-server

# 或使用 pip / pipx
pip install -U telegram-mcp-server

# 或免安装直接运行配置向导
uvx --refresh telegram-mcp-server setup
```

### 2. 安全配置（仅首次运行一次）

```bash
telegram-mcp-server setup
```

1. 在 Telegram `@BotFather` 执行 `/newbot` 创建**个人专属私密 Bot**，并执行 `/setjoingroups` → `Disable` 关闭入群权限。
2. 输入 Bot Token 与**你本人的正整数 Telegram `USER_ID`**（如不清楚，先私聊你的 Bot 发一句话，再在向导中输入 `?` 查询）。
3. 向导会将凭据保存在 `0600` 权限的 `~/.telegram-mcp/config.json`（客户端配置文件不写入明文 Token），自动合并客户端配置并安装 `/tgbot` 斜杠命令。

### 3. 使用方法

重启客户端后，在对话框直接输入：

- **`/tgbot once <任务>`** — **单次伴随模式（日常默认推荐）**：AI 正常执行任务 → 中途需拍板时通过 `telegram_ask` 发选择题到手机 → 完成后通过 `telegram_report` 推送摘要/文件并直接结束，**不占用桌面主线程、零死循环**。
- **`/tgbot [任务]`** — **连续远程交互模式**：汇报后进入 `telegram_wait` 待命，可在手机持续派发新指令或发报错截图；发送 `退出` 或点击 **`[⏹️ 结束远程等待]`** 立即释放。

*（Codex 用户使用 `/prompts:tgbot` 或 `$tgbot`；随时可运行 `telegram-mcp-server doctor` 检查安全与连接状态。）*

---

## MCP 工具与手机端命令

### 5 个正交 MCP 工具

| 工具名 | 作用 |
| :--- | :--- |
| `telegram_register_session` | 绑定真实工作目录 `project_path` 与简短别名 `alias`（支持同仓库多开 Tab 隔离） |
| `telegram_report` | 一站式输出 Markdown 摘要、可折叠长 `details`、`code`、`files`（图片相册 / Office / PDF / MD）及 `url` / 回调按钮 |
| `telegram_ask` | 发送单选、`multi_select=True` 多选或 `kind="approval"` 审批（可附带参考 `files` / `urls`）并等待唯一回答 |
| `telegram_wait` | 等待下一条手机指令（0.5s 本地唤醒、连发多图相册自动聚合、自然退出识别与超时熔断） |
| `telegram_check_inbox` | 长任务执行中途非阻塞查收手机端补充提示或附件 |

> 如需兼容旧版独立工具名（`telegram_send_code`、`telegram_send_file`、`telegram_session_info`），设置 `TELEGRAM_LEGACY_TOOLS=1`。

### Telegram 手机端命令

| 命令 | 说明 |
| :--- | :--- |
| `/sessions` (`/s`) | 打开多会话交互面板（切换锁定、查看详情、清理离线） |
| `/use <id\|别名\|off>` | 锁定或取消锁定当前默认对话会话 |
| `/to <id\|别名> [消息]` | 定向发送消息并切换到该会话（支持前后缀简写） |
| `/ls [id] [目录]` | 按钮式浏览工作区目录与文件（自动隐藏敏感文件） |
| `/file [id] <路径>` | 预览代码或下载工作区文件（末尾加 `download` 强制作为附件发送） |
| `/exit` · `/stop` · `/clear` | 退出远程等待、发送停止信号、清空未读队列 |
| `/rename [id] <别名>` · `/close <id>` | 设置会话短别名、关闭并移除会话 |

> **技巧**：在 Telegram 中**左滑任意一条**汇报、提问、图片或文档消息回复，可直接精准路由回对应会话与对应问题。

---

## 安全机制与原理架构

```mermaid
flowchart LR
    TG["Telegram 手机端 (个人 User ID 私聊)"] <--> API["Telegram Bot API"]
    API <--> Hub["Bot Leader (OS 文件锁) + 安全护栏"]
    Hub <--> DB[("SQLite WAL (state.db)")]
    DB <-->|"0.5s 轮询 + 15s 心跳"| MCP["Antigravity · Claude · Codex"]
```

- **纯正官方 MCP 合规**：不触碰任何厂商 OAuth 凭据，绝不从后台拉起 `agy` / `claude` / `codex` 子进程。
- **1对1 私聊强绑定**：运行时同时校验 `chat.type == "private"` 与白名单正整数 `USER_ID`，负数群组/频道 ID 与陌生人消息一律静默丢弃。
- **敏感凭据防外泄**：符号链接感知黑名单硬拦截 `~/.ssh`、`~/.aws`、`~/.gnupg`、`~/.telegram-mcp`、`.git/`、`.env*`（放行 `.env.example`）、`*.pem`、`*.key`、`id_rsa*`、`*service-account*.json`；日志与异常全链路自动脱敏 Bot Token。
- **高可用本地状态中枢**：多进程共享 SQLite WAL 存储，通过操作系统原子文件锁选举唯一活跃 Bot 轮询进程；主窗口关闭后其余窗口 2.5 秒内自动接管（也可通过 `telegram-mcp-server daemon start` 运行独立后台守护进程）。

---

## 配置参考与卸载清理

| 客户端 | 全局配置路径 | 项目配置路径 |
| :--- | :--- | :--- |
| **Antigravity (Desktop App / IDE / `agy` CLI)** | `~/.gemini/config/mcp_config.json` | `.agents/mcp_config.json` |
| **Claude Code (`claude` CLI / IDE)** | `~/.claude.json` + `~/.claude/settings.json` | `.mcp.json` |
| **Claude Desktop** | `~/Library/Application Support/Claude/claude_desktop_config.json` *(macOS)*<br>`%APPDATA%\Claude\claude_desktop_config.json` *(Windows)* | — |
| **Codex (Desktop App / `codex` CLI)** | `~/.codex/config.toml` | `.codex/config.toml` |

可选配置项（`~/.telegram-mcp/config.json` 或同名环境变量）：`TELEGRAM_BOT_TOKEN`、`TELEGRAM_USER_ID`、`TELEGRAM_PROXY`（如 `http://127.0.0.1:7890`，解决桌面 GUI 客户端不继承终端代理问题）、`TELEGRAM_WAIT_TIMEOUT`（CLI/App 默认 `86400` 秒，Claude Desktop 默认 `50` 秒）、`TELEGRAM_MCP_HOME`、`TELEGRAM_LEGACY_TOOLS`。

### 卸载清理

卸载包前先运行 `uninstall` 自动移除各客户端 `mcp_config.json` 中的 `telegram` 条目、`/tgbot` Skill 及本地状态目录，避免客户端启动报 MCP 连接错误：

```bash
telegram-mcp-server uninstall --purge
uv tool uninstall telegram-mcp-server   # 或: pip uninstall telegram-mcp-server
```

## 本地开发

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```

## 许可证

[MIT](LICENSE)
