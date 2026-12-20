#!/usr/bin/env bash
set -euo pipefail

# Notra macOS Self-Bootstrapper
# Sets up Homebrew packages, isolated local PostgreSQL 18 + pgvector (port 5433),
# Python 3.12 virtualenv, Apple Vision OCR, and local Ollama (`notra-tutor`).

RUNTIME_ROOT="${NOTRA_RUNTIME_ROOT:-$HOME/Library/Application Support/Notra}"
SOURCE_CORE="${NOTRA_SOURCE_CORE:-}"
INSTALL_BREW=0

for arg in "$@"; do
  case "$arg" in
    --install-brew) INSTALL_BREW=1 ;;
    --runtime-root=*) RUNTIME_ROOT="${arg#*=}" ;;
    --source-core=*) SOURCE_CORE="${arg#*=}" ;;
  esac
done

emit_step() {
  echo "@@STEP:$1:$2@@"
  echo ""
  echo "==> $2"
}

emit_progress() {
  echo "@@PROGRESS:$1@@"
}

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

emit_step 1 "Checking Mac tools & local database..."
emit_progress 8

BREW_BIN="$(find_brew)"
if [ -z "$BREW_BIN" ]; then
  if [ "$INSTALL_BREW" -eq 1 ]; then
    echo "Installing Homebrew (macOS may ask for your Mac login password once)..."
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
    BREW_BIN="$(find_brew)"
  fi
fi

if [ -z "$BREW_BIN" ]; then
  echo "@@ERROR:Homebrew is needed to install Notra's local database and AI engine.@@"
  exit 2
fi

BREW_PREFIX="$("$BREW_BIN" --prefix)"
export PATH="$BREW_PREFIX/bin:$BREW_PREFIX/sbin:$PATH"

install_if_missing() {
  local pkg="$1"
  if ! "$BREW_BIN" list "$pkg" >/dev/null 2>&1; then
    echo "Installing $pkg..."
    "$BREW_BIN" install "$pkg"
  fi
}

install_if_missing "postgresql@18"
emit_progress 18
install_if_missing "pgvector"
emit_progress 24
install_if_missing "python@3.12"
emit_progress 30
install_if_missing "ollama"
emit_progress 38

emit_step 2 "Setting up your private local workspace..."
mkdir -p "$RUNTIME_ROOT/data/pdfs"

if [ -n "$SOURCE_CORE" ] && [ -d "$SOURCE_CORE/backend" ] && [ "$SOURCE_CORE" != "$RUNTIME_ROOT" ]; then
  echo "Syncing Notra engine files to $RUNTIME_ROOT..."
  mkdir -p "$RUNTIME_ROOT/backend" "$RUNTIME_ROOT/frontend"
  rsync -a --exclude='.venv' --exclude='__pycache__' --exclude='*.pyc' "$SOURCE_CORE/backend/" "$RUNTIME_ROOT/backend/"
  if [ -d "$SOURCE_CORE/frontend/dist" ]; then
    mkdir -p "$RUNTIME_ROOT/frontend/dist"
    rsync -a --delete "$SOURCE_CORE/frontend/dist/" "$RUNTIME_ROOT/frontend/dist/"
  fi
fi

if [ ! -f "$RUNTIME_ROOT/.env" ]; then
  cat > "$RUNTIME_ROOT/.env" <<EOF
DATABASE_URL=postgresql+psycopg://notra:notra@localhost:5433/notra
STORAGE_ROOT=./data/pdfs
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=notra-tutor
EOF
fi
emit_progress 45

# Initialize and start isolated local PostgreSQL 18 on port 5433
PG_BIN="$BREW_PREFIX/opt/postgresql@18/bin"
PGDATA="$RUNTIME_ROOT/pgdata"

if ! "$PG_BIN/pg_isready" -h 127.0.0.1 -p 5433 >/dev/null 2>&1; then
  if [ ! -f "$PGDATA/PG_VERSION" ]; then
    echo "Initializing private local notes database..."
    mkdir -p "$PGDATA"
    "$PG_BIN/initdb" -D "$PGDATA" -U notra --auth=trust --encoding=UTF8 >/dev/null
  fi
  echo "Starting local notes database..."
  "$PG_BIN/pg_ctl" -D "$PGDATA" -o "-p 5433 -k /tmp" -l "$RUNTIME_ROOT/postgres.log" start >/dev/null
  for _ in $(seq 1 25); do
    if "$PG_BIN/pg_isready" -h 127.0.0.1 -p 5433 >/dev/null 2>&1; then
      break
    fi
    sleep 0.4
  done
fi

# Create notra role (if connecting to pre-existing cluster), DB, and pgvector extension
if "$PG_BIN/psql" -h 127.0.0.1 -p 5433 -U notra -d postgres -c "SELECT 1;" >/dev/null 2>&1; then
  DB_USER="notra"
else
  DB_USER="$(whoami)"
  "$PG_BIN/psql" -h 127.0.0.1 -p 5433 -U "$DB_USER" -d postgres -tc "SELECT 1 FROM pg_roles WHERE rolname='notra'" | grep -q 1 || \
    "$PG_BIN/psql" -h 127.0.0.1 -p 5433 -U "$DB_USER" -d postgres -c "CREATE ROLE notra WITH LOGIN SUPERUSER PASSWORD 'notra';" >/dev/null
fi

"$PG_BIN/psql" -h 127.0.0.1 -p 5433 -U "$DB_USER" -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='notra'" | grep -q 1 || \
  "$PG_BIN/createdb" -h 127.0.0.1 -p 5433 -U "$DB_USER" -O notra notra >/dev/null
"$PG_BIN/psql" -h 127.0.0.1 -p 5433 -U "$DB_USER" -d notra -c "CREATE EXTENSION IF NOT EXISTS vector;" >/dev/null
emit_progress 54

emit_step 3 "Installing local search, OCR & math engine..."
PYTHON_BIN="$BREW_PREFIX/opt/python@3.12/bin/python3.12"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="$(command -v python3)"
fi

if [ ! -d "$RUNTIME_ROOT/backend/.venv" ]; then
  "$PYTHON_BIN" -m venv "$RUNTIME_ROOT/backend/.venv"
fi

"$RUNTIME_ROOT/backend/.venv/bin/pip" install --upgrade pip >/dev/null
"$RUNTIME_ROOT/backend/.venv/bin/pip" install -r "$RUNTIME_ROOT/backend/requirements.txt"
emit_progress 72

if command -v swiftc >/dev/null 2>&1 && [ -f "$RUNTIME_ROOT/backend/app/ocr/vision_ocr.swift" ]; then
  echo "Compiling native macOS Apple Vision OCR..."
  swiftc -O "$RUNTIME_ROOT/backend/app/ocr/vision_ocr.swift" -o "$RUNTIME_ROOT/backend/app/ocr/notra-vision-ocr" || true
fi

echo "Preparing database tables..."
(cd "$RUNTIME_ROOT/backend" && .venv/bin/alembic upgrade head)
emit_progress 80

emit_step 4 "Downloading local AI study tutor (~1.9 GB, one-time)..."
OLLAMA_BIN="$BREW_PREFIX/opt/ollama/bin/ollama"
if [ ! -x "$OLLAMA_BIN" ]; then
  OLLAMA_BIN="$(command -v ollama)"
fi

if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 nohup "$OLLAMA_BIN" serve > "$RUNTIME_ROOT/ollama.log" 2>&1 &
  for _ in $(seq 1 30); do
    if curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
fi

"$OLLAMA_BIN" pull qwen2.5:3b
emit_progress 94
"$OLLAMA_BIN" create notra-tutor -f "$RUNTIME_ROOT/backend/llm/Modelfile"
emit_progress 98

echo "1.0.0" > "$RUNTIME_ROOT/.setup-complete"
emit_progress 100
echo "@@DONE@@"
echo ""
echo "Notra setup is complete!"
