#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

echo "==> Setting up Notra..."

# 1. Create .env if missing
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "Created .env from .env.example (edit DATABASE_URL if using a custom Postgres port)."
fi

# 2. Backend Python environment
if [ ! -d "backend/.venv" ]; then
  python3 -m venv backend/.venv
fi
backend/.venv/bin/pip install --upgrade pip >/dev/null
backend/.venv/bin/pip install -r backend/requirements.txt

# 3. Compile native macOS Apple Vision OCR helper (macOS only)
if [[ "$(uname -s)" == "Darwin" ]] && command -v swiftc >/dev/null 2>&1; then
  echo "==> Compiling native macOS Apple Vision OCR helper..."
  swiftc -O backend/app/ocr/vision_ocr.swift -o backend/app/ocr/notra-vision-ocr
fi

# 4. Run Alembic database migrations (requires PostgreSQL + pgvector running)
echo "==> Running database migrations..."
(cd backend && .venv/bin/alembic upgrade head) || {
  echo "Warning: Could not run migrations yet. Ensure PostgreSQL with pgvector is running and DATABASE_URL in .env is set, then run:"
  echo "  cd backend && .venv/bin/alembic upgrade head"
}

# 5. Build frontend SPA & install Electron desktop shell
echo "==> Installing and building frontend..."
npm --prefix frontend install
npm --prefix frontend run build

echo "==> Installing Electron desktop shell..."
npm --prefix desktop install

# 6. Build local Ollama tutor model if Ollama is installed & running
if command -v ollama >/dev/null 2>&1; then
  echo "==> Configuring local notra-tutor model in Ollama..."
  ollama pull qwen2.5:3b || true
  ollama create notra-tutor -f backend/llm/Modelfile || true
fi

chmod +x "Launch Notra.command"

echo ""
echo "Notra setup complete! Build the standalone macOS Notra.app with:"
echo "  npm --prefix desktop run build:mac"
echo "Or launch directly with:"
echo "  ./Launch Notra.command"
