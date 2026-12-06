# 📦 发布与更新线上 PyPI 包指南 (`telegram-mcp-server`)

以前最初版本的快捷安装指令（`pip install -U telegram-mcp-server`、`uv tool install -U telegram-mcp-server`、`uvx telegram-mcp-server@latest setup`）之所以能一行跑通，是因为包发布在 **Python 官方包仓库 PyPI (`https://pypi.org/project/telegram-mcp-server/`)** 上。

当你更新代码后，只需将新版本发布到 **PyPI** 并推送到 **GitHub**，全球所有用户即可立即通过 `pip` / `uv` / `uvx` / `pipx` 一键安装最新正式版！

---

## 发布前准备：检查版本号同步

每次发新版本（注：**PyPI 上已发布过的版本号不可重复覆盖**，若 `2.0.0` 已上传过，下次需改为 `2.0.1` 或 `2.1.0`），请确保以下两处版本号一致：
1. [`pyproject.toml`](pyproject.toml) 中的 `version = "2.0.0"`
2. [`telegram_mcp_server/__init__.py`](telegram_mcp_server/__init__.py) 中的 `__version__ = "2.0.0"`

并先跑通全量测试：
```bash
uv run pytest -v
```

---

## 方式一：本机使用 `uv` 两行命令极速发布到 PyPI（最简单推荐 ⭐）

现代 Python 打包无需手动装 `build` 和 `twine`，`uv` 原生自带构建与发布命令：

### 1. 获取 PyPI API Token
1. 登录你的 PyPI 账号：https://pypi.org/manage/account/token/
2. 点击 **Add API token**：
   - Token name: `telegram-mcp-server-release`
   - Scope: 选择 `Project: telegram-mcp-server`（如果是首次上传新包名则选 `Entire account`）
3. 复制生成的 `pypi-<YOUR_TOKEN>` 字符串。

### 2. 构建并上传
```bash
# 1. 清理旧构建产物并生成最新 .whl 与 .tar.gz
rm -rf dist/ build/ *.egg-info
uv build

# 2. 一键上传到正式 PyPI（粘贴刚才的 pypi-... Token）
uv publish --token pypi-你的API_TOKEN
```

*(如果不习惯在命令行带 `--token`，也可以运行 `export UV_PUBLISH_TOKEN="pypi-你的API_TOKEN"` 后直接敲 `uv publish`。)*

---

## 方式二：配置 GitHub Actions 发 Release 自动同步 PyPI（一劳永逸 🚀）

仓库已内置 [`.github/workflows/publish-pypi.yml`](.github/workflows/publish-pypi.yml) 自动化发版工作流（支持 PyPI 官方零密钥 **Trusted Publisher**）：

1. 登录 PyPI 打开项目设置：`https://pypi.org/manage/project/telegram-mcp-server/settings/publishing/`
2. 在 **Add a new publisher** 选择 **GitHub**，填入：
   - **Owner**: `archetyx`
   - **Repository name**: `telegram-mcp-server`
   - **Workflow name**: `publish-pypi.yml`
   - **Environment name**: `pypi`
3. 以后每次发版，你只需要推送代码并在 GitHub 创建 Release Tag：
   ```bash
   git tag v2.0.0
   git push origin main --tags
   gh release create v2.0.0 --generate-notes
   ```
   GitHub Actions 会自动跑完所有安全测试并把新包推送到 PyPI！

---

## 方式三：传统 `python -m build` + `twine` 方式

```bash
rm -rf dist/ build/ *.egg-info
python3 -m pip install --upgrade build twine
python3 -m build
twine check dist/*
twine upload dist/* -u __token__ -p pypi-你的API_TOKEN
```

---

## ✅ 发布完成后的验证命令（也是用户的快捷安装指令）

上传成功 1 分钟后，即可用以下命令验证线上包已是最新版本：

```bash
# 1. 验证 uvx 零安装直跑（加 --refresh 跳过本地旧缓存）
uvx --refresh telegram-mcp-server@latest --version

# 2. 验证 uv 全局工具安装/升级
uv tool install -U telegram-mcp-server
telegram-mcp-server --version

# 3. 验证 pip 安装/升级
pip install -U telegram-mcp-server
```
