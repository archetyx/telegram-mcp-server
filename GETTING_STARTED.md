# 🚀 新用户安全快速上手指南 (v2.0)

## 1. 安全前提（必读）

1. 在 Telegram 打开 `@BotFather` 发送 `/newbot` 创建**你个人独占的私密 Bot**（严禁将 Bot Token 发到任何群聊或公开仓库）。
2. 在 `@BotFather` 发送 `/setjoingroups` → 选择你的 Bot → **`Disable`**（防止他人将你的 Bot 拉入群聊）。
3. 准备好你本人的数字 **Telegram User ID**（正整数；如果暂时不知道，可在私聊你的 Bot 后在 `setup` 向导中输入 `?` 查询参考）。

---

## 2. 安装与一键配置

```bash
# 1. 从 GitHub 安装 v2.0
uv tool install --force git+https://github.com/archetyx/telegram-mcp-server.git

# 2. 运行安全配置向导（检测客户端 + 校验私密 Bot + 强制绑定个人 User ID + 安装 /tgbot）
telegram-mcp-server setup

# 3. 运行体检确认一切就绪
telegram-mcp-server doctor
```

---

## 3. 在 Antigravity / Claude Code / Codex 中使用

重启客户端后，直接在对话框中输入：

- **日常单次汇报 + 中途拍板模式（推荐，不锁桌面）**：
  ```text
  /tgbot once 分析当前项目架构并将总结报告发到我的 Telegram
  ```
- **离座连续移动控制模式**：
  ```text
  /tgbot
  ```
  或携带初始任务：
  ```text
  /tgbot 运行测试并修复失败用例，遇到方案分歧发选择题问我
  ```
