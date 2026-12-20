#!/bin/zsh
set -e
cd "$(dirname "$0")"

if [ -f "./install.sh" ]; then
  /bin/bash ./install.sh
else
  curl -fsSL https://raw.githubusercontent.com/antiqstav/notra/main/install.sh | bash
fi
