#!/usr/bin/env bash
set -euo pipefail

# Notra Zero-Terminal, Zero-Homebrew, Zero-Password macOS Self-Bootstrapper
# Installs everything privately inside ~/Library/Application Support/Notra/:
#   1. Portable PostgreSQL 19 + pgvector (from Postgres.app if not already present)
#   2. Standalone Python 3.12 + packages via Astral `uv` (no Homebrew / Xcode needed)
#   3. Standalone Ollama + `notra-tutor` (Qwen2.5 3B)

RUNTIME_ROOT="${NOTRA_RUNTIME_ROOT:-$HOME/Library/Application Support/Notra}"
SOURCE_CORE="${NOTRA_SOURCE_CORE:-}"
TOOLS_DIR="$RUNTIME_ROOT/runtime"

POSTGRES_DMG_URL="https://github.com/PostgresApp/PostgresApp/releases/download/v3.0/Postgres-3.0-19.dmg"
OLLAMA_ZIP_URL="https://github.com/ollama/ollama/releases/latest/download/Ollama-darwin.zip"

emit_step() {
  echo "@@STEP:$1:$2@@"
  echo ""
  echo "==> $2"
}

emit_progress() {
  echo "@@PROGRESS:$1@@"
}

find_postgres_bin() {
  local candidates=(
    "$TOOLS_DIR/Postgres.app/Contents/Versions/latest/bin"
    "$TOOLS_DIR/Postgres.app/Contents/Versions/19/bin"
    "$TOOLS_DIR/Postgres.app/Contents/Versions/18/bin"
    "/Applications/Postgres.app/Contents/Versions/latest/bin"
    "/Applications/Postgres.app/Contents/Versions/19/bin"
    "/Applications/Postgres.app/Contents/Versions/18/bin"
  )
  for dir in "${candidates[@]}"; do
    if [ -x "$dir/pg_ctl" ] && [ -x "$dir/initdb" ] && [ -x "$dir/psql" ]; then
      echo "$dir"
      return 0
    fi
  done
  # Also allow Homebrew Postgres 18 if pgvector is already installed alongside it
  for prefix in "/opt/homebrew" "/usr/local"; do
    if [ -x "$prefix/opt/postgresql@18/bin/pg_ctl" ] && [ -e "$prefix/share/postgresql@18/extension/vector.control" ]; then
      echo "$prefix/opt/postgresql@18/bin"
      return 0
    fi
  done
  echo ""
}

find_ollama_bin() {
  local candidates=(
    "$TOOLS_DIR/Ollama.app/Contents/Resources/ollama"
    "/Applications/Ollama.app/Contents/Resources/ollama"
    "/opt/homebrew/opt/ollama/bin/ollama"
    "/opt/homebrew/bin/ollama"
    "/usr/local/bin/ollama"
  )
  for bin in "${candidates[@]}"; do
    if [ -x "$bin" ]; then
      echo "$bin"
      return 0
    fi
  done
  if command -v ollama >/dev/null 2>&1; then
    command -v ollama
    return 0
  fi
  echo ""
}

mkdir -p "$RUNTIME_ROOT/data/pdfs" "$TOOLS_DIR/bin"

# ------------------------------------------------------------------
# STEP 1: Sync bundled Notra core & set up portable Postgres + pgvector
# ------------------------------------------------------------------
emit_step 1 "Setting up your private local database..."
emit_progress 6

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
emit_progress 12

PG_BIN="$(find_postgres_bin)"
if [ -z "$PG_BIN" ]; then
  echo "Downloading portable PostgreSQL + pgvector (~129 MB, one-time)..."
  TMP_PG_DIR="$(mktemp -d)"
  PG_DMG="$TMP_PG_DIR/Postgres.dmg"
  PG_MNT="$TMP_PG_DIR/mnt"
  mkdir -p "$PG_MNT"
  curl -fsSL "$POSTGRES_DMG_URL" -o "$PG_DMG"
  emit_progress 22
  echo "Extracting portable database..."
  hdiutil attach "$PG_DMG" -nobrowse -readonly -quiet -mountpoint "$PG_MNT"
  rm -rf "$TOOLS_DIR/Postgres.app"
  ditto "$PG_MNT/Postgres.app" "$TOOLS_DIR/Postgres.app"
  xattr -dr com.apple.quarantine "$TOOLS_DIR/Postgres.app" 2>/dev/null || true
  hdiutil detach "$PG_MNT" -quiet || true
  rm -rf "$TMP_PG_DIR"
  PG_BIN="$(find_postgres_bin)"
fi

if [ -z "$PG_BIN" ]; then
  echo "@@ERROR:Could not install local database. Check your internet connection and try again.@@"
  exit 1
fi
emit_progress 28

PGDATA="$RUNTIME_ROOT/pgdata"
if ! "$PG_BIN/pg_isready" -h 127.0.0.1 -p 5433 >/dev/null 2>&1; then
  if [ ! -f "$PGDATA/PG_VERSION" ]; then
    echo "Initializing private local notes database..."
    mkdir -p "$PGDATA"
    "$PG_BIN/initdb" -D "$PGDATA" -U notra --auth=trust --encoding=UTF8 >/dev/null
  fi
  echo "Starting local notes database..."
  "$PG_BIN/pg_ctl" -D "$PGDATA" -o "-p 5433 -k /tmp" -l "$RUNTIME_ROOT/postgres.log" start </dev/null >/dev/null 2>&1
  for _ in $(seq 1 30); do
    if "$PG_BIN/pg_isready" -h 127.0.0.1 -p 5433 >/dev/null 2>&1; then
      break
    fi
    sleep 0.4
  done
fi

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
emit_progress 36

# ------------------------------------------------------------------
# STEP 2: Install standalone Python 3.12 + backend dependencies via `uv`
# ------------------------------------------------------------------
emit_step 2 "Installing local search, OCR & math engine..."

UV_BIN="$TOOLS_DIR/bin/uv"
if [ ! -x "$UV_BIN" ]; then
  if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
  else
    echo "Downloading lightweight Python manager (uv)..."
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$TOOLS_DIR/bin" INSTALLER_NO_MODIFY_PATH=1 sh
    UV_BIN="$TOOLS_DIR/bin/uv"
  fi
fi
emit_progress 44

export UV_PYTHON_INSTALL_DIR="$TOOLS_DIR/python"
if [ ! -x "$RUNTIME_ROOT/backend/.venv/bin/uvicorn" ]; then
  echo "Setting up standalone Python 3.12 runtime..."
  "$UV_BIN" venv --python 3.12 --python-preference managed "$RUNTIME_ROOT/backend/.venv"
fi
emit_progress 52

echo "Installing Notra AI search & math packages..."
"$UV_BIN" pip install --python "$RUNTIME_ROOT/backend/.venv/bin/python" -r "$RUNTIME_ROOT/backend/requirements.txt"
emit_progress 68

# Ensure Apple Vision OCR helper is executable (bundled pre-compiled, recompile only if missing/incompatible)
OCR_BIN="$RUNTIME_ROOT/backend/app/ocr/notra-vision-ocr"
if [ -f "$OCR_BIN" ]; then
  chmod +x "$OCR_BIN"
fi
if [ ! -x "$OCR_BIN" ] && command -v swiftc >/dev/null 2>&1 && [ -f "$RUNTIME_ROOT/backend/app/ocr/vision_ocr.swift" ]; then
  echo "Compiling native macOS Apple Vision OCR..."
  swiftc -O "$RUNTIME_ROOT/backend/app/ocr/vision_ocr.swift" -o "$OCR_BIN" || true
fi

echo "Preparing database schema..."
(cd "$RUNTIME_ROOT/backend" && .venv/bin/alembic upgrade head)
emit_progress 74

# ------------------------------------------------------------------
# STEP 3: Install standalone Ollama + download `notra-tutor` (~1.9 GB)
# ------------------------------------------------------------------
emit_step 3 "Installing local AI runtime (Ollama)..."

OLLAMA_BIN="$(find_ollama_bin)"
if [ -z "$OLLAMA_BIN" ]; then
  echo "Downloading standalone Ollama for Mac..."
  TMP_OL_DIR="$(mktemp -d)"
  curl -fsSL "$OLLAMA_ZIP_URL" -o "$TMP_OL_DIR/Ollama-darwin.zip"
  rm -rf "$TOOLS_DIR/Ollama.app"
  ditto -xk "$TMP_OL_DIR/Ollama-darwin.zip" "$TOOLS_DIR"
  xattr -dr com.apple.quarantine "$TOOLS_DIR/Ollama.app" 2>/dev/null || true
  rm -rf "$TMP_OL_DIR"
  OLLAMA_BIN="$(find_ollama_bin)"
fi

if [ -z "$OLLAMA_BIN" ]; then
  echo "@@ERROR:Could not install local Ollama runtime. Check your internet connection and try again.@@"
  exit 1
fi
emit_progress 82

emit_step 4 "Downloading local AI study tutor (~1.9 GB, one-time)..."

if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 nohup "$OLLAMA_BIN" serve </dev/null > "$RUNTIME_ROOT/ollama.log" 2>&1 &
  for _ in $(seq 1 35); do
    if curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
fi

"$OLLAMA_BIN" pull qwen2.5:3b
emit_progress 95
"$OLLAMA_BIN" create notra-tutor -f "$RUNTIME_ROOT/backend/llm/Modelfile"
emit_progress 99

echo "1.0.0" > "$RUNTIME_ROOT/.setup-complete"
emit_progress 100
echo "@@DONE@@"
echo ""
echo "Notra setup is complete!"
