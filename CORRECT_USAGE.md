# ✅ 正确使用范式与防死循环规范 (v2.0)

## 核心原则

1. **纯粹私密双向桥**：本服务只连接当前 AI 编程会话与你**已绑定个人 `USER_ID` 的 1对1 私密 Telegram 聊天**，绝不可用于群发或群组聊天。
2. **机密文件自动拦截**：`files=[...]` 支持发送截图、`.md`、`.docx`、`.xlsx`、`.pptx`、`.pdf` 及常规代码文件，但底层安全护栏会自动拦截 `~/.ssh`、`~/.aws`、`~/.telegram-mcp`、`.env*`、`*.pem`、`*.key` 等高危密钥文件。
3. **两种清晰模式，绝不混用导致死循环**：
   - **模式 A（单次伴随模式 `/tgbot once <任务>`）**：
     `telegram_register_session` → 正常执行任务（遇分歧用 `telegram_ask`）→ `telegram_report`（不带回调 `action` 按钮）→ **直接结束本轮对话**。
   - **模式 B（连续移动控制 `/tgbot [任务]`）**：
     `telegram_register_session` → 执行并 `telegram_report`（附带下一步建议 `actions`）→ `telegram_wait(mode="unattended")` → 当收到 `[EXIT_REMOTE_MODE]`、`[WAIT_TIMEOUT]` 或 `[WAIT_INTERRUPTED]` 时**立即停止调用 `telegram_wait`**。
