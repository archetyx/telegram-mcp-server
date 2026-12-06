# Telegram MCP Server

> **把你的手机 Telegram 变成 Antigravity / Claude Code / Codex 的私人安全移动终端**
> 100% 纯官方 MCP 协议 · 强制个人 User ID 私聊锁死 · 全格式富媒体交付 · 零死循环确定性交互

[![PyPI](https://img.shields.io/pypi/v/telegram-mcp-server?color=blue&label=PyPI)](https://pypi.org/project/telegram-mcp-server/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/MCP-2.0-purple)](https://modelcontextprotocol.io/)
[![Security](https://img.shields.io/badge/Auth-Private%20User%20ID%20Locked-critical)](#-五层纵深安全设计为什么开发者可以放心用)
[![ToS Safe](https://img.shields.io/badge/ToS-100%25%20Pure%20MCP-brightgreen)](#-五层纵深安全设计为什么开发者可以放心用)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

简体中文 | [English](README.md)

---

## 💡 为什么需要这个项目？

用 **Antigravity Desktop App / `agy` CLI**、**Claude Code** 或 **Codex** 写代码非常爽，但它们**大多绑死在电脑屏幕前（尤其 Antigravity 目前暂无官方移动端）**。作为开发者，你一定遇到过这些时刻：

- **☕ 想离开工位喘口气**：让 AI 跑大型重构、全量测试或数据分析，去接杯咖啡、吃个午饭或通勤路上，不知道它跑完了没有、有没有报错。
- **🧭 AI 卡在中途等你拍板**：任务跑到一半遇到架构分歧或数据库迁移确认，你不在电脑前，回来发现白白停滞了半小时。
- **📊 交付物不止是纯文字**：AI 生成了 UI 前后对比截图、预览网址、代码 Diff、架构说明 `.md`，甚至导出了 Word (`.docx`) / Excel (`.xlsx`) / PPT (`.pptx`) / PDF 报告，你想在手机上直接过目并给一句反馈。
- **🛡️ 极度看重账号与代码安全**：市面上一些远程控制工具靠“提取 OAuth Token”或“套壳后台拉起官方 CLI”实现，不仅容易触发大厂风控封号，还存在凭据与机密文件外泄隐患。

**Telegram MCP Server** 的定位非常纯粹：**一座不越权、不废话、高保真的双向 I/O 移动通信桥**。它不替你和 AI 做任何多余决定，只把官方客户端与你私人 Telegram 之间的 **「富媒体显示 ↔ 选择拍板 ↔ 指令/图片/文件回传」** 连接做到像原生移动 App 一样顺滑可靠。

---

## 📱 真实场景与手机端实际效果

### 场景 1：任务中途遇到分歧 → 手机一键单选 / 多选 / 审批拍板

当 Antigravity 在执行过程中需要你做决定时，调用 `telegram_ask`，你的手机立即收到排版清晰的交互卡片（短按钮自动双列并排，长选项自动在正文生成完整编号说明，绝不被手机窄屏 `...` 截断）：

```text
🧭 [auth · agy-app-auth-8f2a] 🚀 需要决策
检测到 users 表存在历史字段，请选择本次迁移策略：

1. ✅ 增量兼容迁移 — 保留旧列并新增索引，零停机风险（推荐）
2. ⚠️ 重建干净表结构 — 导出备份后重建 Schema，需短暂锁表

👆 点击按钮选择，或直接左滑回复自定义意见
┌────────────────────┬────────────────────┐
│  ✅ 1. 增量兼容迁移  │  ⚠️ 2. 重建表结构   │
├────────────────────┴────────────────────┤
│         🌐 查看当前 Schema 预览          │
└─────────────────────────────────────────┘
```

- **单手一点，0.5 秒极速唤醒**：点击按钮后，原消息完美保留粗体/代码排版与网页预览链接，并在底部标记 `✅ 已选择: 增量兼容迁移`，AI 在 0.5 秒内收到结果继续执行。
- **原生支持多选题 (`multi_select=True`)**：当需要勾选多个模块/平台时，按钮变成实时可切换的 `[☑️ Web 前端]` `[⬜ iOS 接口]` 勾选框，选好点 `[✅ 确认提交]` 一次性回传。
- **随时自由补充**：不想点预设选项？直接左滑该消息打字回复你的新方案即可。

---

### 场景 2：任务阶段 / 完成交付 → 摘要、折叠长日志、对比截图相册与 Office 文档一站直达

AI 完成任务后调用 `telegram_report`，所有产物成组推送到手机，告别刷屏与乱码星号：

```text
🖼️ [滑动对比相册: login_before.png | login_after.png]
📎 [auth] benchmark_2026.xlsx (142.8 KB)   ← 手机 Telegram 内直接点开预览表格

✅ [auth · agy-app-auth-8f2a] 🚀 完成
认证与限流模块重构完成
• 通过 `32/32` 集成测试（点击蓝字代码即可一键复制命令/路径）
• 接口 P99 延迟从 180ms 降至 42ms

📝 详情（点击展开）
┌─────────────────────────────────────────┐
│ 变更文件：src/auth/jwt.py, middleware.py │
│ 压测明细与边界条件说明...          [展开 ▼]│
└─────────────────────────────────────────┘
┌────────────────────┬────────────────────┐
│  🌐 打开预览环境    │   📄 查看 PR 链接   │
└────────────────────┴────────────────────┘
```

---

### 场景 3：多窗口并发开发不串台 & 手机发多图给 AI 改 Bug

- **多会话面板 (`/sessions`)**：电脑上同时开着前端、后端甚至同一个仓库的两个 Antigravity 标签页？在手机输入 `/sessions` 一屏看清每个会话的实时状态（`⏸️ 等待回复` / `▶️ 执行中` / `💤 空闲待命`），一键切换锁定。
- **精准左滑路由**：无论历史消息是文字、代码、某张截图还是某个 Excel 附件，**左滑那条消息直接回复**，指令就会 100% 精准投递回对应的会话与对应的问题。
- **手机连发多张截图不漏图**：在手机测试页面发现问题，一次勾选 3 张报错截图发给 Bot，桥会自动将相册聚合成单条完整的多附件上下文交给 AI，绝不会“刚收到第 1 张图就抢跑”。

---

## ⚡ 3 分钟快速安装与使用

### 第 1 步：快捷安装

目前已全面支持 **PyPI 官方源快捷安装** 与 **一键脚本 / GitHub 源码安装**：

```bash
# 方式 A：使用 uv 安装全局命令（最推荐，环境隔离且速度最快）
uv tool install -U telegram-mcp-server

# 方式 B：使用 pip / pipx 快捷安装
pip install -U telegram-mcp-server
# 或: pipx install telegram-mcp-server

# 方式 C：无需预装全局包，直接用 uvx 即时运行配置向导
uvx telegram-mcp-server@latest setup

# 方式 D：一行命令脚本安装（自动检测 uv / pip）
curl -fsSL https://raw.githubusercontent.com/archetyx/telegram-mcp-server/main/install.sh | bash
```

> 💡 如需尝鲜尚未发版的 GitHub `main` 分支最新提交，可运行：
> `uv tool install --force git+https://github.com/archetyx/telegram-mcp-server.git`

---

### 第 2 步：运行安全交互配置向导（仅需一次）

```bash
telegram-mcp-server setup
```

配置向导会在 1 分钟内引导你完成四件事：
1. **自动识别本机客户端**：支持 **Antigravity (Desktop App / IDE / `agy` CLI)**、**Claude Code (CLI / Desktop App)**、**Claude Desktop**、**Codex (Desktop App / `codex` CLI)**。
2. **创建并校验个人私密 Bot**：
   - 在 Telegram 打开 `@BotFather` 发送 `/newbot` 创建**你个人独占的私密 Bot**（切勿将 Token 发到任何群聊或公开仓库）。
   - 建议顺手在 `@BotFather` 发送 `/setjoingroups` → 选择你的 Bot → **`Disable`**（向导会自动检测该开关并在未关闭时给出安全提醒）。
3. **强制绑定你本人的数字 Telegram `USER_ID`**：
   - 为杜绝陌生人搜到你的 Bot 发消息或误入群聊泄露代码，**必须手动输入你的正整数个人 `USER_ID`**（如果不知道自己的数字 ID，先用手机私聊你的 Bot 发一句话，然后在向导中输入 `?` 即可查询参考）。
4. **安全落盘与安装 `/tgbot` 斜杠命令**：
   - Token 与授权 User ID 仅写入权限为 `0600`（仅当前系统用户可读）的 `~/.telegram-mcp/config.json`，各客户端的 `mcp_config.json` **默认不写入任何明文密钥**。
   - 一键安装配套 `/tgbot` Skill，重启客户端即可生效。

---

### 第 3 步：两种日常使用姿势（在客户端对话框直接输入）

配置完成后重启 Antigravity（或 Claude Code / Codex），根据你当时的场景任选其一：

| 使用指令 | 模式说明 | 适用场景与特点 |
| :--- | :--- | :--- |
| **`/tgbot once <任务描述>`** | **伴随通知 + 选择题模式**<br>*（推荐日常主力使用）* | AI 正常执行任务 → 中途遇不确定决策自动发选择题到手机等你拍板 → 完成后将摘要/截图/文档推到手机 → **立即正常结束，不锁死桌面聊天框，100% 零死循环！** |
| **`/tgbot`** 或 **`/tgbot <任务>`** | **离座连续移动控制模式** | 注册当前工作区并进入远程待命循环；你在外面随时用手机派发新任务、传截图、点下一步建议按钮；想结束时发一句 **`退出`** / **`好的，退出吧`** 或点击 **`[⏹️ 结束远程等待]`** 秒退。 |

> Codex 用户可使用 `/prompts:tgbot` 或 `$tgbot`。随时可在终端运行 `telegram-mcp-server doctor` 进行安全与连通性全面体检。

---

## 🧰 核心能力与命令速查

### 5 个精炼正交的官方 MCP 工具

v2 对原有琐碎工具进行了合并重设计，让大模型零纠结、100% 选对工具：

| MCP 工具名 | 核心能力 |
| :--- | :--- |
| `telegram_register_session` | 绑定/更新会话真实工作目录 `project_path` 与简短别名 `alias`（解决桌面 App 工作目录为 `/` 的问题，并支持同仓库多开 Tab 独立隔离） |
| `telegram_report` | **一站式富媒体输出汇报**：支持 Markdown 正文（自动转安全 Telegram HTML）、长 `details` 自动折叠卡片、语法高亮 `code`、`files`（多图自动合成滑动相册 + `.md`/`.docx`/`.xlsx`/`.pptx`/`.pdf` 附件）及 `url` 网页按钮 / 下一步动作按钮 |
| `telegram_ask` | **原子提问 / 单选 / 多选 / 审批**：支持 2–8 个选项、`multi_select=True` 多选勾选框、`kind="approval"` 一键审批、随题附带参考截图/文档与预览链接，并阻塞等待唯一回答 |
| `telegram_wait` | 连续移动指令等待：0.5 秒本地极速唤醒、多图微批合并、自然退出语义识别与空转超时熔断 |
| `telegram_check_inbox` | 非阻塞查收件箱：在长耗时任务步骤间隙检查手机端是否发来补充提示或停止信号 |

*(注：如需兼容旧版独立工具名 `telegram_send_code`、`telegram_send_file`、`telegram_session_info`，可设置环境变量 `TELEGRAM_LEGACY_TOOLS=1`。)*

### 手机 Telegram 端常用命令

- `/sessions`（简写 `/s`）— 打开交互式多会话控制台（切换锁定、看详情、清理离线会话）
- `/use <id|别名|off>` / `/to <id|别名> [消息]` — 锁定当前对话会话，或定向发消息（支持别名与前缀/后缀简写）
- `/ls [id] [子目录]` — **按钮式安全文件浏览**（自动隐藏 `.env*` 等敏感文件，直接点击文件夹进退、点击文件预览或下载）
- `/file [id] <相对路径> [download]` — 预览代码文本或下载项目内的文档/构建产物
- `/exit [id]` / `/stop [id]` / `/clear [id]` / `/rename [id] <新别名>` / `/close <id>`

---

## 🏗️ 架构与核心工程原理设计

为什么很多简单的 Telegram 脚本一到真实多窗口、挂代理、长对话场景下就会出现 **“关一个窗口 Bot 就死掉”、“选择题答非所问”、“陷入无限自旋死循环”**？本项目从底层状态机与存储层做了针对性设计：

```mermaid
flowchart TB
    Phone["📱 开发者个人 Telegram (仅限绑定 User ID 的 1对1 私聊)"]
    API["Telegram Bot API (连接池复用 + 429/网络瞬断指数退避重试)"]

    subgraph Host["💻 开发者本机 (~/.telegram-mcp/ · 权限 0700/0600)"]
        Leader["Bot 轮询中枢 (跨平台 OS flock 原子选主 · 2.5s 自动故障转移 / 可选常驻 Daemon)"]
        Guard["安全护栏层 (User ID 强校验 · 机密文件黑名单防逃逸 · 日志/异常 Token 脱敏)"]
        DB[("SQLite WAL 共享状态库 state.db\nsessions | messages | question_polls | actions | message_routes")]
    end

    subgraph Clients["🚀 官方 AI 编程客户端 (用户正常启动 · 100% 纯 MCP 协议)"]
        C1["Antigravity Desktop App / IDE / agy CLI"]
        C2["Claude Code App / CLI & Claude Desktop"]
        C3["Codex Desktop App / codex CLI"]
    end

    Phone <-->|"Markdown->HTML · 折叠块 · 相册 · 单选/多选"| API
    API <--> Leader
    Leader <--> Guard <--> DB
    DB <-->|"0.5s 本地极速唤醒 + 15s MCP 进度心跳"| C1
    DB <--> C2
    DB <--> C3
```

### 1. 多窗口高可用与 0.5 秒极速响应（SQLite WAL + OS 级 Leader 自动选主）
- Telegram 官方限制同一个 Bot Token 同一时刻只能有一个长轮询连接（否则报 `HTTP 409 Conflict`）。
- 当你在电脑上同时打开 3 个 Antigravity / Claude Code 窗口时，首个进程通过操作系统内核级文件锁（POSIX `flock` / Windows `msvcrt`）自动成为 **Bot Leader** 负责收发 Telegram 消息并写入本地 **SQLite WAL** 数据库；其余窗口自动进入零开销 Standby 模式。
- 一旦你关掉第 1 个窗口，操作系统内核立即释放文件锁，其余任意在线窗口在 **2.5 秒内无缝接管 Bot 轮询**（也支持运行 `telegram-mcp-server daemon start` 启动独立后台常驻守护进程）。
- MCP 工具等待回复时仅轮询本地 SQLite（**零 Telegram API 请求开销**），手机点下按钮后 **0.5 秒内** 即可唤醒 AI，同时每 15 秒向客户端发送标准 MCP `report_progress` 心跳，确保长等待不被桌面客户端判定超时断开。

### 2. 因果对位机制：彻底消灭“选择题答案错位”与“多图抢跑”
- **问题因果锁 (`question_id` + `asked_at`)**：旧类工具常把几分钟前残留的未读点击误当成刚发出的选择题答案，引发一连串“答非所问”。本项目的 `telegram_ask` 为每次提问生成唯一 `question_id` 与发出时间戳 `asked_at`，只消费精确绑定该 `question_id` 的按钮点击/左滑回复，或在 `asked_at` 之后新发出的直接回复，历史残留消息绝不串台。
- **双端防抖聚合**：手机端一次选多张图片发送时，Bot 按 `media_group_id` 自动聚合相册；MCP 端唤醒时执行微批排空（Coalescing Drain），把瞬间连发的“文字说明 + 多张截图”打包成一条完整上下文返回。

### 3. 确定性防死循环状态机
- **诚实状态流转**：严格区分 `waiting`（正在阻塞等用户回复）、`running`（正在执行工具）、`idle`（本轮已结束空闲）。单次汇报完成后立即归位 `idle`，绝不伪装成“永久运行中”欺骗用户点击失效按钮。
- **自然退出与熔断**：精确区分自然退出短语（如 `"退出"`、`"好的，退出吧"`、`"ok 不用等了"`）与包含“退出”字样的正常开发需求（如 `"修复退出登录页面的报错"`），配合消息自带的 `[⏹️ 结束远程等待]` 按钮与超时自动回落 `idle` 熔断器，彻底杜绝大模型无限空转调工具。

---

## 🛡️ 五层纵深安全设计：为什么开发者可以放心用？

1. **100% 官方合规零封号**：纯标准 MCP Server，零 OAuth 读取、零 CLI 子进程包装、零跨 Agent 编排。
2. **强制个人正整数 `USER_ID` 私聊锁死**：底层同时校验 `chat.type == "private"` + `user_id` 白名单 + `chat_id` 白名单，硬性拒绝一切负数群组/频道 ID；即便他人搜到你的 Bot 用户名点 `Start`，也不会得到任何响应或信息回显。
3. **超级机密文件硬拦截护栏（防间接 Prompt Injection 窃密）**：无论通过 `telegram_report(files=...)`、`telegram_ask(files=...)` 还是手机端 `/file`、`/ls`，底层在**符号链接解析前后**双重拦截以下高危路径（同时正常放行项目代码、截图与 Office/PDF/MD 文档）：
   - 机密目录：`~/.ssh`、`~/.aws`、`~/.gnupg`、`~/.kube`、`~/.azure`、`~/.config/gcloud`、`~/.config/gh`、`~/.telegram-mcp`、`.git/`
   - 机密文件：`.env` / `.env.*`（仅放行 `.env.example` 等空模板）、`*.pem`、`*.key`、`*.p12`、`*.pfx`、`*.kdbx`、`id_rsa*`、`id_ed25519*`、`*service-account*.json`、`*client_secret*.json`、`.npmrc`、`.pypirc`、`.netrc`
4. **单点 `0600` 存密，客户端配置零密钥暴露**：Bot Token 仅保存在 `0700/0600` 权限的 `~/.telegram-mcp/config.json`，不会重复明文写入 `~/.gemini/config/mcp_config.json` 或 `~/.claude.json`，避免同步 Dotfiles 时意外泄密。
5. **日志轮转与全链路 Token 脱敏**：压制 `httpx` 明文请求 URL 日志，挂载全局正则脱敏过滤器（`bot***REDACTED***`）与 2MB 滚动日志限流，即使网络断联抛错也绝不把 Token 带入大模型上下文。

---

## ⚙️ 各客户端配置文件与环境变量参考

| 客户端 | 全局 MCP 配置路径 | 项目级配置路径 |
| :--- | :--- | :--- |
| **Antigravity Desktop App / IDE / `agy` CLI** | `~/.gemini/config/mcp_config.json` | `.agents/mcp_config.json` |
| **Claude Code CLI / Desktop App** | `~/.claude.json`（含 `~/.claude/settings.json` 超时配置） | `.mcp.json` |
| **Claude Desktop** | macOS `~/Library/Application Support/Claude/claude_desktop_config.json`<br>Windows `%APPDATA%\Claude\claude_desktop_config.json`<br>Linux `~/.config/Claude/claude_desktop_config.json` | — |
| **Codex Desktop App / `codex` CLI** | `~/.codex/config.toml` | `.codex/config.toml` |

常用可选环境变量（均可在 `~/.telegram-mcp/config.json` 中配置）：
- `TELEGRAM_BOT_TOKEN` / `TELEGRAM_USER_ID`：Bot 凭据与授权个人数字 User ID
- `TELEGRAM_WAIT_TIMEOUT`：覆盖单次等待最大秒数（默认 Antigravity / Claude Code / Codex 为 `86400` 秒即 24h，Claude Desktop 为 `50` 秒）
- `TELEGRAM_MCP_HOME`：自定义状态库与配置目录（默认 `~/.telegram-mcp`）
- `TELEGRAM_LEGACY_TOOLS=1`：开启旧版独立工具兼容别名

---

## 🧪 本地开发与测试

```bash
git clone https://github.com/archetyx/telegram-mcp-server.git
cd telegram-mcp-server
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```

## 许可证

MIT License — 详见 [LICENSE](LICENSE)。
