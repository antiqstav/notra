#!/bin/zsh
set -e
cd "$(dirname "$0")"

# Prefer nvm Node 22+ if installed, otherwise Homebrew/system node
if [ -s "$HOME/.nvm/nvm.sh" ]; then
  export NVM_DIR="$HOME/.nvm"
  source "$NVM_DIR/nvm.sh" >/dev/null 2>&1 || true
  nvm use 22 >/dev/null 2>&1 || true
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

npm --prefix desktop start
