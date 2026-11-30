#!/usr/bin/env bash
# One-click installer for Telegram MCP Server v2.0
set -euo pipefail

BOLD='\033[1m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo -e "${BOLD}🚀 Telegram MCP Server v2.0 — Installer${NC}"
echo "Supports: Antigravity App/CLI · Claude Code App/CLI · Claude Desktop · Codex App/CLI"
echo ""

if command -v uv >/dev/null 2>&1; then
    echo -e "${GREEN}✅ Installing via uv tool...${NC}"
    uv tool install --upgrade telegram-mcp-server
elif command -v python3 >/dev/null 2>&1; then
    echo -e "${YELLOW}ℹ️  uv not found; installing via pip...${NC}"
    python3 -m pip install --user --upgrade telegram-mcp-server
else
    echo -e "${RED}❌ Neither uv nor python3 found. Please install Python 3.10+ or uv first.${NC}"
    exit 1
fi

echo ""
echo -e "${GREEN}✅ Installed! Next step:${NC}"
echo "  telegram-mcp-server setup"
echo ""
echo "Optional (dedicated background Telegram Bot daemon for seamless window switching):"
echo "  telegram-mcp-server daemon start"
echo ""
echo "Diagnostics:"
echo "  telegram-mcp-server doctor"
