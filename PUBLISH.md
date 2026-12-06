# 📦 发布与自动同步线上 PyPI 包指南 (`telegram-mcp-server`)

本仓库已配置好 **GitHub Release → 自动测试 → 自动发布同步到 PyPI** 完整流水线（[`.github/workflows/publish-pypi.yml`](.github/workflows/publish-pypi.yml) + 仓库加密 Secret `PYPI_API_TOKEN`）。

---

## 🚀 日常发版标准流程（全自动同步 PyPI，推荐 ⭐）

每次完成功能开发准备发布新版本（例如 `2.0.1` 或 `2.1.0`，注意 **PyPI 已发布过的版本号不可重复使用**）时，只需 3 步：

### 1. 修改版本号（保持两处一致）
1. [`pyproject.toml`](pyproject.toml)：修改 `version = "2.0.1"`
2. [`telegram_mcp_server/__init__.py`](telegram_mcp_server/__init__.py)：修改 `__version__ = "2.0.1"`

### 2. 提交并推送到 `main`
```bash
git add -A
git commit -m "chore: release v2.0.1"
git push origin main
```

### 3. 创建 GitHub Release（自动触发 PyPI 同步！）
- **网页操作**：打开 GitHub 仓库 → **Releases** → **Draft a new release** → 新建 Tag `v2.0.1` → 点击 **Publish release**。
- **或命令行一键发布**：
  ```bash
  gh release create v2.0.1 --target main --generate-notes
  ```

发布后，GitHub Actions 的 **`Publish to PyPI`** 工作流会自动：
1. 校验 Release Tag（`v2.0.1`）与 `pyproject.toml`（`2.0.1`）版本完全一致；
2. 跑通全套 27 项安全与集成测试；
3. 自动构建 `.whl` 与 `.tar.gz` 并同步发布到 https://pypi.org/project/telegram-mcp-server/ ！

---

## 🛠️ 备选方式：本机命令行手动发布

如果你需要从本地电脑直接发布到 PyPI：

```bash
rm -rf dist/ build/ *.egg-info
uv build
uv publish --check-url https://pypi.org/simple/ --token pypi-<YOUR_TOKEN>
```

---

## ✅ 发布后验证命令（即用户的快捷安装指令）

```bash
# 1. 零安装直跑验证最新版本
uvx --refresh telegram-mcp-server@latest --version

# 2. uv 全局安装 / 升级
uv tool install -U telegram-mcp-server

# 3. pip 安装 / 升级
pip install -U telegram-mcp-server
```
