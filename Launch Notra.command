#!/bin/zsh
set -e
cd "$(dirname "$0")"

if [ -d "/Applications/Notra.app" ]; then
  open -a "/Applications/Notra.app"
  exit 0
fi

if [ -d "desktop/dist/mac-arm64/Notra.app" ]; then
  open -a "$(pwd)/desktop/dist/mac-arm64/Notra.app"
  exit 0
fi

# Fallback to dev launch if standalone app hasn't been built yet
if [ -s "$HOME/.nvm/nvm.sh" ]; then
  export NVM_DIR="$HOME/.nvm"
  source "$NVM_DIR/nvm.sh" >/dev/null 2>&1 || true
  nvm use 22 >/dev/null 2>&1 || true
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

npm --prefix desktop start
