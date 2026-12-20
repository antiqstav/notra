const { app, BrowserWindow, shell } = require("electron");
const { spawn, execFileSync } = require("child_process");
const http = require("http");
const path = require("path");
const fs = require("fs");

const REPO_ROOT = path.resolve(__dirname, "..");
const BACKEND_DIR = path.join(REPO_ROOT, "backend");
const VENV_BIN = path.join(BACKEND_DIR, ".venv", "bin");
const APP_URL = "http://127.0.0.1:8000";

let backendProc = null;
let workerProc = null;
let mainWindow = null;

function isHttpReady(url) {
  return new Promise((resolve) => {
    const req = http.get(url, (res) => {
      res.resume();
      resolve(res.statusCode >= 200 && res.statusCode < 500);
    });
    req.on("error", () => resolve(false));
    req.setTimeout(1000, () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function waitForBackend(timeoutMs = 25000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (await isHttpReady(`${APP_URL}/health`)) {
      return true;
    }
    await new Promise((r) => setTimeout(r, 400));
  }
  return false;
}

function ensureLocalPostgres() {
  const pgCtl = "/opt/homebrew/opt/postgresql@18/bin/pg_ctl";
  const pgData = "/opt/homebrew/var/postgresql@18";
  if (!fs.existsSync(pgCtl) || !fs.existsSync(pgData)) return;
  try {
    execFileSync(pgCtl, ["-D", pgData, "status"], { stdio: "ignore" });
  } catch {
    try {
      execFileSync(
        pgCtl,
        ["-D", pgData, "-o", "-p 5433", "-l", path.join(pgData, "notra.log"), "start"],
        { stdio: "ignore" }
      );
    } catch {
      // Postgres may already be managed externally
    }
  }
}

async function ensureBackendAndWorker() {
  ensureLocalPostgres();
  const alreadyUp = await isHttpReady(`${APP_URL}/health`);
  if (alreadyUp) return true;

  const env = {
    ...process.env,
    PYTHONPATH: BACKEND_DIR,
  };

  const uvicornBin = path.join(VENV_BIN, "uvicorn");
  const pythonBin = path.join(VENV_BIN, "python");

  if (fs.existsSync(uvicornBin)) {
    backendProc = spawn(
      uvicornBin,
      ["app.main:app", "--host", "127.0.0.1", "--port", "8000"],
      { cwd: REPO_ROOT, env, stdio: "ignore" }
    );
  }

  if (fs.existsSync(pythonBin)) {
    workerProc = spawn(
      pythonBin,
      ["-m", "app.worker.runner"],
      { cwd: REPO_ROOT, env, stdio: "ignore" }
    );
  }

  return waitForBackend();
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 820,
    minWidth: 900,
    minHeight: 620,
    title: "Notra",
    backgroundColor: "#050708",
    titleBarStyle: process.platform === "darwin" ? "hiddenInset" : "default",
    trafficLightPosition: { x: 16, y: 16 },
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadURL(APP_URL);

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: "deny" };
  });

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

function stopOwnedChildren() {
  if (workerProc && !workerProc.killed) {
    workerProc.kill("SIGTERM");
    workerProc = null;
  }
  if (backendProc && !backendProc.killed) {
    backendProc.kill("SIGTERM");
    backendProc = null;
  }
}

app.setName("Notra");

app.whenReady().then(async () => {
  await ensureBackendAndWorker();
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("before-quit", () => {
  stopOwnedChildren();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    stopOwnedChildren();
    app.quit();
  }
});
