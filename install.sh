#!/usr/bin/env bash
# One-click installer for Telegram MCP Server v2.0+
set -euo pipefail

BOLD='\033[1m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo -e "${BOLD}🚀 Telegram MCP Server — One-Click Installer${NC}"
echo "Supports: Antigravity App/CLI · Claude Code App/CLI · Claude Desktop · Codex App/CLI"
echo ""

PYPI_SPEC="telegram-mcp-server>=2.0.0"
GIT_SPEC="git+https://github.com/archetyx/telegram-mcp-server.git"

if command -v uv >/dev/null 2>&1; then
    echo -e "${GREEN}📦 Installing via uv tool...${NC}"
    if ! uv tool install --upgrade "$PYPI_SPEC" 2>/dev/null; then
        echo -e "${YELLOW}ℹ️  Fetching latest v2.0+ directly from GitHub...${NC}"
        uv tool install --force "$GIT_SPEC"
    fi
elif command -v pipx >/dev/null 2>&1; then
    echo -e "${GREEN}📦 Installing via pipx...${NC}"
    if ! pipx install --force "$PYPI_SPEC" 2>/dev/null; then
        pipx install --force "$GIT_SPEC"
    fi
elif command -v python3 >/dev/null 2>&1; then
    echo -e "${YELLOW}ℹ️  uv/pipx not found; installing via pip --user...${NC}"
    if ! python3 -m pip install --user --upgrade "$PYPI_SPEC" 2>/dev/null; then
        python3 -m pip install --user --upgrade "$GIT_SPEC"
    fi
else
    echo -e "${RED}❌ Python 3.10+ or uv is required. Install uv first: curl -LsSf https://astral.sh/uv/install.sh | sh${NC}"
    exit 1
fi

echo ""
echo -e "${GREEN}✅ Installed! Run the security-first setup wizard next:${NC}"
echo "  telegram-mcp-server setup"
echo ""
echo "Verify security & client connectivity:"
echo "  telegram-mcp-server doctor"
