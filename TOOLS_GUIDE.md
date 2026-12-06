# 🧰 MCP 核心工具指南 (v2.0 精简富媒体架构)

v2.0 将交互原语收敛为 **5 个职责正交的核心工具**（旧版冗余单用途工具已归入 `TELEGRAM_LEGACY_TOOLS=1` 兼容层）：

| 工具名 | 职责 | 典型场景 |
| :--- | :--- | :--- |
| `telegram_register_session` | 注册工作目录 `project_path` 与简短别名 `alias` | Desktop App 会话启动首步调用；同一仓库多开 Tab 时传入不同 `alias` 隔离 |
| `telegram_report` | **一站式富媒体单向汇报** | 发送 Markdown 摘要、可折叠长 `details`、语法高亮 `code`、截图/Office/PDF/MD `files` 及预览 `url` 按钮 |
| `telegram_ask` | **原子提问 / 单选 / 多选 / 审批** | 发送选择题（支持 `multi_select=True` 多选勾选框）或审批请求，可随题附带截图/文档 `files` 与 `urls` 并等待唯一回答 |
| `telegram_wait` | 连续移动指令等待 | 仅在连续远程控制模式下调用；内置多图微批聚合与自然退出识别 |
| `telegram_check_inbox` | 非阻塞查收件箱 | 长任务执行中途检查用户是否发来补充提示或停止信号 |

---

## 典型调用示例

### 1. 一站式发送摘要 + 截图相册/Excel + 预览网页按钮 (`telegram_report`)

```python
telegram_report(
    event="completed",
    summary="**认证模块重构完成**\n- 通过 `24/24` 单元测试\n- 生成接口压测报表",
    details="详细变更日志...(超长自动折叠为可展开卡片)",
    files=["artifacts/ui_before.png", "artifacts/ui_after.png", "reports/benchmark.xlsx"],
    actions=[
        {"emoji": "🌐", "text": "打开预览环境", "url": "https://staging.example.com"},
    ],
)
```

> ⚠️ **防死循环铁律**：如果本轮汇报后直接结束（不调用 `telegram_wait`），请只挂 `url` 网页按钮，**不要挂 `action` 回调按钮**。

### 2. 中途发送单选 / 多选 / 审批题 (`telegram_ask`)

```python
# 多选题示例 (multi_select=True)
answer = telegram_ask(
    question="检测到以下 3 个模块存在废弃调用，本次一并清理哪些？",
    kind="decision",
    multi_select=True,
    options=[
        {"emoji": "🔐", "text": "Auth 登录模块", "value": "auth"},
        {"emoji": "💳", "text": "Billing 支付模块", "value": "billing"},
        {"emoji": "📊", "text": "Admin 报表模块", "value": "admin"},
    ],
)
```
