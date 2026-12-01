# Telegram MCP Server v2.0

> **100% 纯官方 MCP 协议** · 零封号风险的 AI 编程助手移动远程控制中枢
> 全面支持 **Antigravity Desktop App / `agy` CLI** · **Claude Code Desktop App / `claude` CLI** · **Claude Desktop** · **Codex Desktop App / `codex` CLI**

[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-2.0-purple)](https://modelcontextprotocol.io/)
[![ToS Safe](https://img.shields.io/badge/ToS-100%25%20Pure%20MCP-brightgreen)](#-安全与-tos-合规承诺)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[English](README.md) | 简体中文

---

## 🛡️ 安全与 ToS 合规承诺

2026 年以来，Google（Antigravity 服务条款第 6 条）、Anthropic（Claude Code 法律与合规政策）和 OpenAI 均收紧了**第三方软件/Agent 包装调用官方 CLI 或劫持 OAuth 消费个人订阅额度**的风控政策。

**Telegram MCP Server v2.0 从架构上坚持 100% 纯官方 MCP 原则：**
- ✅ **零 OAuth 触碰**：从不读取、代理、转发或存储任何 AI 厂商的登录凭据。
- ✅ **零第三方 CLI Wrapper / 零跨 Agent 编排**：绝不从后台擅自拉起 `agy` / `claude` / `codex` 子进程，也不允许一个 AI 调起另一个 AI。
- ✅ **100% 原生 MCP 协议**：所有会话均由你本人在官方 Desktop App 或官方终端中正常启动，本工具仅作为标准 MCP Server 在你的手机 Telegram 与官方会话之间传递汇报、审批、提问与指令。

> 💡 **想出门后随时开新任务？** 推荐的 100% 合规用法：出门前在 Antigravity App / Claude Code / Codex 官方客户端中多开 1–2 个空白待命会话并让它们进入远程控制模式，出门后在 Telegram 里用 `/sessions` 随时切换派活即可。

---

## 为什么重构 v2.0？

| 维度 | v0.2.x 旧架构 | v2.0 新时代重构 |
|---|---|---|
| **协议与传输** | 旧版 `mcp 1.x` 仅 stdio | 原生 **MCP 2.x (`MCPServer`)**，同时支持 `stdio` 与 `streamable-http` |
| **桌面 App 适配** | 仅终端 CLI，桌面端会话 ID 碰撞、cwd 错乱、60s 超时中断 | 自动识别 **Antigravity App/CLI、Claude Code App/CLI、Claude Desktop、Codex App/CLI**；支持 MCP `roots/list` + 显式注册工作区 + **15s 进度心跳保活 + 桌面端 50s 安全分段续等** |
| **多进程与 Bot 容灾** | 裸 JSON + 不安全文件锁；进程 1 关闭后 Bot 彻底失联 | **SQLite WAL 原子事务存储** + 跨平台 OS 文件锁 **Leader 自动故障转移** + 可选 **独立常驻 Daemon** |
| **响应延迟** | 30s → 120s 轮询，回复要等半分钟 | **0.5 秒级本地极速唤醒**（零 Telegram API 开销） |
| **交互体验** | 汇报和等待分离，AI 常忘等待；回复路由靠正则脆弱猜测 | 新增 **原子 `telegram_ask`**（提问/决策/审批一键发送+等待）+ **非阻塞 `telegram_check_inbox`** + **精确 `message_id` 左滑回复路由** |
| **安全性** | 无 Chat ID 鉴权、`/file` 存在路径穿越、Markdown 常 400 | 严格 **Chat/User 白名单鉴权** + `/file` `/ls` **工作区沙箱防穿越** + **HTML 安全转义 & 自动分片** |

---

## 核心能力一览

- 📢 **结构化汇报 (`telegram_report`)**：任务完成、进度更新、报错诊断 + 1–6 个一键动态建议按钮，超长文本自动分片。
- ❓ **原子询问与审批 (`telegram_ask`)**：单次工具调用完成“发送问题 / 方案决策 / 危险操作审批 + 等待用户点击或文字回复”，彻底告别 AI 问完不等待。
- 📨 **极速指令传递 (`telegram_wait` & `telegram_check_inbox`)**：0.5 秒本地唤醒、执行中非阻塞查收用户纠偏或停止信号、支持直接发手机截图/文件给 AI 查看。
- 🎛️ **交互式多会话看板 (`/sessions`)**：一屏总览本机所有 Antigravity / Claude Code / Codex 在线会话，支持一键切换锁定 (`/use`)、自定义简短别名 (`/rename`)、前缀/后缀简写路由、左滑任意历史消息精准回复、清空排队消息 (`/clear`)、自动离线检测与一键清理。
- 🔋 **可选常驻中枢守护进程 (`daemon`)**：保持唯一稳定 Bot 进程在后台运行，桌面端/终端窗口随意开关均零中断；加 `--http` 还可同时提供共享 MCP Streamable HTTP 端点。

---

## 快速开始

### 1. 安装

```bash
# 推荐：使用 uv 直接安装最新 v2.0（GitHub）
uv tool install --force git+https://github.com/archetyx/telegram-mcp-server.git

# 或使用 pip 从 GitHub 安装
pip install --upgrade git+https://github.com/archetyx/telegram-mcp-server.git

# 从本地克隆目录安装
uv tool install --force .
```

> ⚠️ 注意：PyPI 上若仍为旧版 `0.2.4`，请务必使用上方 GitHub 地址安装 `v2.0.0`，安装后运行 `telegram-mcp-server --version` 确认版本为 `v2.0.0`。

### 2. 一键交互配置（自动检测 6 大客户端）

```bash
telegram-mcp-server setup
```

交互式向导会自动完成：
1. 检测本机已安装的 **Antigravity (Desktop App / IDE / `agy` CLI)**、**Claude Code (CLI / Desktop App)**、**Claude Desktop**、**Codex (Desktop App / `codex` CLI)**
2. 验证 Telegram Bot Token 并自动检测你的 `CHAT_ID`
3. 写入统一安全配置 `~/.telegram-mcp/config.json`（权限 `0600`，项目级配置无需暴露 Token）
4. 自动安全合并各客户端的 MCP 配置文件并设置长超时
5. 可选一键安装配套 **`/tgbot`** 斜杠命令 Skill（自动写入 `~/.gemini/config/skills/tgbot/SKILL.md`、`~/.claude/skills/tgbot/SKILL.md`、`~/.claude/commands/tgbot.md`、`~/.codex/skills/tgbot/SKILL.md`、`~/.codex/prompts/tgbot.md`）

### 3. 一键使用：输入 `/tgbot` 即可！

配置完成后重启客户端，无需背诵任何长提示词，在对话框里直接输入：
- **`/tgbot`** — 一秒注册当前工作区、向手机发送带快捷按钮的就绪通知，并自动进入远程控制等待循环！
- **`/tgbot 分析当前项目并修复测试报错`** — 自动注册会话 → 执行任务 → 汇报结果并附建议按钮 → 等待你手机上的下一条指令！
- **`/tgbot once 分析当前项目`** — 非阻塞单次汇报模式：执行任务 → 汇报到手机后立即停止，**不进入 `telegram_wait` 占用桌面端主线程**！

（Codex 用户可使用 `/prompts:tgbot` 或 `$tgbot`；如已安装过但想补装 `/tgbot` 斜杠命令，直接运行 `telegram-mcp-server install-skill` 即可。）

### 4. 各客户端配置路径参考

| 客户端 | 全局配置文件 | 项目配置文件 |
|---|---|---|
| **Antigravity Desktop App / IDE / `agy` CLI** | `~/.gemini/config/mcp_config.json` | `.agents/mcp_config.json` |
| **Claude Code CLI / Desktop App** | `~/.claude.json` + `~/.claude/settings.json` | `.mcp.json` |
| **Claude Desktop (Chat/Cowork App)** | macOS `~/Library/Application Support/Claude/claude_desktop_config.json`<br>Windows `%APPDATA%\Claude\claude_desktop_config.json`<br>Linux `~/.config/Claude/claude_desktop_config.json` | — |
| **Codex Desktop App / `codex` CLI** | `~/.codex/config.toml` | `.codex/config.toml` |

也可以用各官方 CLI 命令快速添加（先运行一次 `setup` 保存 `~/.telegram-mcp/config.json` 后无需在命令行暴露 Token）：

```bash
# Antigravity CLI & Desktop App
agy mcp add telegram uvx telegram-mcp-server

# Claude Code CLI & Desktop App
claude mcp add --transport stdio telegram -- uvx telegram-mcp-server

# Codex CLI & Desktop App
codex mcp add telegram -- uvx telegram-mcp-server
```

### 4. 可选：启动独立常驻 Bot 守护进程

```bash
telegram-mcp-server daemon start

# 查看状态 / 日志 / 停止
telegram-mcp-server daemon status
telegram-mcp-server daemon logs
telegram-mcp-server daemon stop

# 也可同时开启共享 MCP Streamable HTTP 服务 (http://127.0.0.1:8765/mcp)
telegram-mcp-server daemon start --http --port 8765
```

> 不启动 `daemon` 也能完全正常工作：首个启动的 MCP 客户端会自动选举为 Bot Leader，该窗口关闭后其余在线窗口会在 2.5 秒内自动接管。

### 5. 环境体检

```bash
telegram-mcp-server doctor
```

---

## MCP 工具列表（8 个纯 MCP 核心工具 + 1 个 Prompt + 1 个 Resource）

| 工具名 | 作用 |
|---|---|
| `telegram_register_session` | 注册/更新会话名、别名与真实 `project_path`（推荐在 Desktop App 中首步调用） |
| `telegram_report` | 发送结构化汇报（`completed` / `progress` / `error` / `info`），支持 1–6 个一键操作按钮 |
| `telegram_ask` | ⭐ **原子提问/决策/审批**：发送选项按钮并等待回复，内置 15s MCP 进度心跳保活 |
| `telegram_wait` | 统一等待指令/回复（`unattended` / `reply`），0.5s 极速唤醒 + 24 小时超长常驻等待（Antigravity/Claude Code/Codex App 与 CLI 均默认 24h + 15s 进度心跳，Claude Desktop 50s 分段） |
| `telegram_check_inbox` | ⭐ **非阻塞查收件箱**：长任务中途随时检查用户是否发来纠偏或停止指令 |
| `telegram_send_code` | 发送带语法高亮的代码片段或 diff（超长自动转为文件附件） |
| `telegram_send_file` | 发送项目图片（照片预览）或任意文件（文档附件） |
| `telegram_session_info` | 上报当前会话上下文、Token 占用、运行时长与只读在线会话概览 |

- **MCP Prompt**：`tgbot`（`/tgbot` 一键启动远程控制闭环，支持 `once <task>` 非阻塞模式）
- **MCP Resource**：`telegram://sessions`（只读实时会话状态 JSON）

> 如需兼容 v0.2.x 旧工具名（`telegram_notify_with_actions`、`telegram_unattended_mode`），可设置环境变量 `TELEGRAM_LEGACY_TOOLS=1`。

---

## Telegram 手机端命令大全

### 🎛️ 多会话切换与管理
- `/sessions`（简写 `/s`）— 打开交互式多会话控制台（一键切换、看详情、清理离线）
- `/use <id|别名|off>`（别名 `/switch`、`/keep`）— 锁定/取消锁定当前对话会话
- `/to <id|别名> [消息]` — 向指定会话发消息并锁定（支持别名、前缀/后缀简写，如 `/to 7f2c 继续`）
- `/status [id]` — 查看会话客户端类型、目录、PID、队列数、最近汇报
- `/rename [id] <别名>` — 给会话起简短好记的别名（如 `api`、`web`）
- `/stop [id]` — 向会话投递停止当前任务信号
- `/clear [id]` — 清空该会话未读排队消息
- `/close <id>` — 发送退出信号并移除会话

### 📁 工作区文件与帮助
- `/ls [id] [子目录]` — 浏览当前会话项目目录（沙箱防越界）
- `/file [id] <路径> [download]` — 代码高亮查看或直接下载项目文件
- `/launch` — 查看官方客户端安全接入指引
- `/help` — 查看命令速查

### 💡 手机端高频技巧
- **左滑回复任意一条汇报或提问消息** → 精准投递到对应会话与对应问题！
- **直接发文字、截图或文件** → 自动路由到已锁定会话或唯一等待会话；多会话时弹出选择按钮。

---

## 环境变量与高级配置

所有配置均可在 `~/.telegram-mcp/config.json` 中设置，并可被同名环境变量覆盖：

| 环境变量 | 说明 | 默认值 |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Telegram Bot Token | 读取 `config.json` |
| `TELEGRAM_CHAT_ID` | 主接收 Chat ID | 读取 `config.json` |
| `TELEGRAM_ALLOWED_CHAT_IDS` | 允许控制的白名单 Chat/User ID（逗号分隔） | 同 `TELEGRAM_CHAT_ID` |
| `TELEGRAM_SESSION` | 强制指定当前进程会话 ID | 自动生成 `<client>-<proj>-<rand>` |
| `TELEGRAM_CLIENT` | 显式声明客户端类型（如 `antigravity-app`、`claude-desktop`） | 自动识别 |
| `TELEGRAM_WAIT_TIMEOUT` | 覆盖单次 `wait/ask` 分段等待秒数 | CLI `3600` / Desktop App `50` |
| `TELEGRAM_MCP_HOME` | 状态数据库、日志与配置目录 | `~/.telegram-mcp` |
| `TELEGRAM_LEGACY_TOOLS` | 设为 `1` 额外暴露 v0.2 旧工具别名 | `0` |

---

## 架构概览

```text
Phone (Telegram)
  ↕ Telegram Bot API (HTML-safe + chunking + inline keyboards)
Telegram Bot Hub (Single Elected Leader via atomic OS flock + failover / optional Daemon)
  ├── Shared SQLite WAL StateStore (~/.telegram-mcp/state.db)
  │     • sessions / messages / actions / message_routes / user_state
  └── Official MCP 2.x Clients (stdio or streamable-http — user-launched, 100% ToS-safe)
        • Antigravity Desktop App & agy CLI
        • Claude Code Desktop App & claude CLI & Claude Desktop
        • Codex Desktop App & codex CLI
```

---

## 开发与测试

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```

## 许可证

MIT License — 详见 [LICENSE](LICENSE)。
