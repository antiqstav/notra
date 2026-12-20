#!/usr/bin/env bash
set -euo pipefail

# Notra — One-Step macOS Installer
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/antiqstav/notra/main/install.sh | bash

REPO_ZIP="https://github.com/antiqstav/notra/archive/refs/heads/main.tar.gz"
INSTALL_DIR="$HOME/Library/Application Support/Notra"

echo ""
echo "  ╔══════════════════════════════════════════════╗"
echo "  ║           Notra — One-Step Installer         ║"
echo "  ║   100% Local AI Study Workspace for Mac      ║"
echo "  ╚══════════════════════════════════════════════╝"
echo ""

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Notra's one-step installer currently supports macOS (Apple Silicon & Intel Macs)."
  exit 1
fi

find_brew() {
  if [ -x "/opt/homebrew/bin/brew" ]; then
    echo "/opt/homebrew/bin/brew"
  elif [ -x "/usr/local/bin/brew" ]; then
    echo "/usr/local/bin/brew"
  elif command -v brew >/dev/null 2>&1; then
    command -v brew
  else
    echo ""
  fi
}

# 1. Install Homebrew if missing
BREW_BIN="$(find_brew)"
if [ -z "$BREW_BIN" ]; then
  echo "==> Step 1/5: Installing Homebrew (macOS may ask for your login password once)..."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  BREW_BIN="$(find_brew)"
fi

if [ -z "$BREW_BIN" ]; then
  echo "Could not find Homebrew after installation. Please reopen Terminal and run this installer again."
  exit 1
fi

BREW_PREFIX="$("$BREW_BIN" --prefix)"
export PATH="$BREW_PREFIX/bin:$BREW_PREFIX/sbin:$PATH"

# 2. Install Node.js (needed to build Notra.app locally with zero Gatekeeper warnings)
echo "==> Step 2/5: Installing Mac dependencies (Node, Python, Database, Ollama)..."
for pkg in node postgresql@18 pgvector python@3.12 ollama; do
  if ! "$BREW_BIN" list "$pkg" >/dev/null 2>&1; then
    echo "    Installing $pkg..."
    "$BREW_BIN" install "$pkg"
  fi
done

# 3. Download latest Notra source cleanly into ~/Library/Application Support/Notra
echo "==> Step 3/5: Downloading Notra..."
mkdir -p "$INSTALL_DIR"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

curl -fsSL "$REPO_ZIP" | tar -xz -C "$TMP_DIR"
EXTRACTED="$(find "$TMP_DIR" -maxdepth 1 -type d -name 'notra-*' | head -n 1)"
if [ -z "$EXTRACTED" ]; then
  echo "Failed to unpack Notra archive."
  exit 1
fi

rsync -a \
  --exclude='.env' \
  --exclude='data' \
  --exclude='pgdata' \
  --exclude='backend/.venv' \
  --exclude='node_modules' \
  "$EXTRACTED/" "$INSTALL_DIR/"

# 4. Run self-bootstrapper (Postgres 18 + pgvector, Python venv, OCR, Ollama notra-tutor)
echo "==> Step 4/5: Setting up local database, OCR & AI tutor (~1.9 GB download, one-time)..."
chmod +x "$INSTALL_DIR/desktop/scripts/bootstrap.sh"
NOTRA_RUNTIME_ROOT="$INSTALL_DIR" NOTRA_SOURCE_CORE="$INSTALL_DIR" \
  /bin/bash "$INSTALL_DIR/desktop/scripts/bootstrap.sh"

# 5. Build frontend + standalone Notra.app locally (avoids macOS Gatekeeper warnings!)
echo "==> Step 5/5: Building Notra.app and installing to /Applications..."
npm --prefix "$INSTALL_DIR/frontend" install --no-audit --no-fund
npm --prefix "$INSTALL_DIR/frontend" run build

npm --prefix "$INSTALL_DIR/desktop" install --no-audit --no-fund
(cd "$INSTALL_DIR/desktop" && node scripts/write-config.cjs && CSC_IDENTITY_AUTO_DISCOVERY=false npx electron-builder --mac dir)

BUILT_APP="$(find "$INSTALL_DIR/desktop/dist" -maxdepth 2 -name "Notra.app" | head -n 1)"
if [ -z "$BUILT_APP" ]; then
  echo "Could not locate built Notra.app."
  exit 1
fi

rm -rf "/Applications/Notra.app" 2>/dev/null || true
ditto "$BUILT_APP" "/Applications/Notra.app"

echo ""
echo "  ✓ Notra is installed in /Applications/Notra.app!"
echo "  Opening Notra now — next time just press ⌘ Space and type \"Notra\"."
echo ""

open -a "/Applications/Notra.app"
