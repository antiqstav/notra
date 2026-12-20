const { app, BrowserWindow, Menu, ipcMain, Notification, session, shell } = require("electron");
const { spawn, execFileSync } = require("child_process");
const http = require("http");
const path = require("path");
const fs = require("fs");

const APP_URL = "http://127.0.0.1:8000";

function resolveRepoRoot() {
  if (process.env.NOTRA_WORKSPACE && fs.existsSync(process.env.NOTRA_WORKSPACE)) {
    return process.env.NOTRA_WORKSPACE;
  }
  const configPath = path.join(__dirname, "notra-config.json");
  if (fs.existsSync(configPath)) {
    try {
      const cfg = JSON.parse(fs.readFileSync(configPath, "utf8"));
      if (cfg.workspaceRoot && fs.existsSync(cfg.workspaceRoot)) {
        return cfg.workspaceRoot;
      }
    } catch {
      // ignore malformed config
    }
  }
  return path.resolve(__dirname, "..");
}

const REPO_ROOT = resolveRepoRoot();
const BACKEND_DIR = path.join(REPO_ROOT, "backend");
const VENV_BIN = path.join(BACKEND_DIR, ".venv", "bin");

let backendProc = null;
let workerProc = null;
let ollamaProc = null;
let mainWindow = null;

function enrichedEnv(extra = {}) {
  const basePath = process.env.PATH || "/usr/bin:/bin:/usr/sbin:/sbin";
  const brewPaths = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin"];
  const mergedPath = [...brewPaths, basePath].join(":");
  return {
    ...process.env,
    PATH: mergedPath,
    ...extra,
  };
}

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

async function waitForBackend(timeoutMs = 30000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (await isHttpReady(`${APP_URL}/health`)) {
      return true;
    }
    await new Promise((r) => setTimeout(r, 350));
  }
  return false;
}

function findFirstExisting(paths) {
  for (const p of paths) {
    if (fs.existsSync(p)) return p;
  }
  return null;
}

function ensureLocalPostgres() {
  const pgCtl = findFirstExisting([
    "/opt/homebrew/opt/postgresql@18/bin/pg_ctl",
    "/usr/local/opt/postgresql@18/bin/pg_ctl",
  ]);
  const pgData = findFirstExisting([
    "/opt/homebrew/var/postgresql@18",
    "/usr/local/var/postgresql@18",
  ]);
  if (!pgCtl || !pgData) return;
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

function ensureLocalOllama() {
  const ollamaBin = findFirstExisting([
    "/opt/homebrew/opt/ollama/bin/ollama",
    "/opt/homebrew/bin/ollama",
    "/usr/local/bin/ollama",
  ]);
  if (!ollamaBin) return;
  isHttpReady("http://127.0.0.1:11434/api/tags").then((up) => {
    if (up) return;
    ollamaProc = spawn(ollamaBin, ["serve"], {
      env: enrichedEnv({
        OLLAMA_FLASH_ATTENTION: "1",
        OLLAMA_KV_CACHE_TYPE: "q8_0",
      }),
      stdio: "ignore",
    });
  });
}

async function ensureBackendAndWorker() {
  ensureLocalPostgres();
  ensureLocalOllama();
  const alreadyUp = await isHttpReady(`${APP_URL}/health`);
  if (alreadyUp) return true;

  const env = enrichedEnv({
    PYTHONPATH: BACKEND_DIR,
  });

  const uvicornBin = path.join(VENV_BIN, "uvicorn");
  const pythonBin = path.join(VENV_BIN, "python");

  let logFd = "ignore";
  try {
    const logPath = path.join(app.getPath("userData"), "notra-services.log");
    fs.mkdirSync(path.dirname(logPath), { recursive: true });
    logFd = fs.openSync(logPath, "a");
  } catch {
    logFd = "ignore";
  }

  if (fs.existsSync(uvicornBin)) {
    backendProc = spawn(
      uvicornBin,
      ["app.main:app", "--host", "127.0.0.1", "--port", "8000"],
      { cwd: REPO_ROOT, env, stdio: ["ignore", logFd, logFd] }
    );
  }

  if (fs.existsSync(pythonBin)) {
    workerProc = spawn(
      pythonBin,
      ["-m", "app.worker.runner"],
      { cwd: REPO_ROOT, env, stdio: ["ignore", logFd, logFd] }
    );
  }

  return waitForBackend();
}

function buildAppMenu() {
  const isMac = process.platform === "darwin";
  const template = [
    ...(isMac
      ? [
          {
            label: "Notra",
            submenu: [
              { role: "about", label: "About Notra" },
              { type: "separator" },
              { role: "services" },
              { type: "separator" },
              { role: "hide", label: "Hide Notra" },
              { role: "hideOthers" },
              { role: "unhide" },
              { type: "separator" },
              { role: "quit", label: "Quit Notra" },
            ],
          },
        ]
      : []),
    {
      label: "Edit",
      submenu: [
        { role: "undo" },
        { role: "redo" },
        { type: "separator" },
        { role: "cut" },
        { role: "copy" },
        { role: "paste" },
        { role: "pasteAndMatchStyle" },
        { role: "delete" },
        { role: "selectAll" },
      ],
    },
    {
      label: "View",
      submenu: [
        { role: "reload" },
        { role: "forceReload" },
        { type: "separator" },
        { role: "resetZoom" },
        { role: "zoomIn" },
        { role: "zoomOut" },
        { type: "separator" },
        { role: "togglefullscreen" },
      ],
    },
    {
      label: "Window",
      submenu: [
        { role: "minimize" },
        { role: "zoom" },
        ...(isMac
          ? [{ type: "separator" }, { role: "front" }]
          : [{ role: "close" }]),
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function splashHtml(statusText) {
  const safe = String(statusText || "Starting Notra...").replace(/[<>&]/g, "");
  return (
    "data:text/html;charset=utf-8," +
    encodeURIComponent(`<!doctype html>
<html>
<head>
<meta charset="utf-8" />
<style>
  html, body {
    margin: 0; height: 100%; background: #050708; color: #f3f7f4;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", sans-serif;
    display: flex; align-items: center; justify-content: center;
    -webkit-app-region: drag; user-select: none;
  }
  .wrap { text-align: center; }
  .mark {
    width: 64px; height: 64px; margin: 0 auto 18px; border-radius: 16px;
    background: #0a120f; border: 1px solid rgba(52, 211, 153, 0.35);
    display: flex; align-items: center; justify-content: center;
    font-size: 32px; font-weight: 800; color: #f4faf6; letter-spacing: -0.04em;
    box-shadow: 0 12px 34px rgba(16, 185, 129, 0.16);
  }
  .dot { color: #10b981; }
  .msg { font-size: 13px; color: #9aa79f; letter-spacing: 0.01em; }
</style>
</head>
<body>
  <div class="wrap">
    <div class="mark">N<span class="dot">.</span></div>
    <div class="msg">${safe}</div>
  </div>
</body>
</html>`)
  );
}

function createWindow(backendReady) {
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

  if (backendReady) {
    mainWindow.loadURL(APP_URL);
  } else {
    mainWindow.loadURL(splashHtml("Starting local Notra engine…"));
  }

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
  if (ollamaProc && !ollamaProc.killed) {
    ollamaProc.kill("SIGTERM");
    ollamaProc = null;
  }
}

app.setName("Notra");

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
}

ipcMain.on("notra:notify", (_event, payload) => {
  if (!Notification.isSupported()) return;
  const n = new Notification({
    title: payload?.title || "Notra",
    body: payload?.body || "",
  });
  n.on("click", () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
  n.show();
});

ipcMain.on("notra:reveal-file", (_event, payload) => {
  if (payload?.savePath && fs.existsSync(payload.savePath)) {
    shell.showItemInFolder(payload.savePath);
  }
});

app.whenReady().then(async () => {
  buildAppMenu();

  session.defaultSession.on("will-download", (_event, item) => {
    const downloadsDir = app.getPath("downloads");
    const rawName = item.getFilename() || "Notra.pdf";
    let dest = path.join(downloadsDir, rawName);
    if (fs.existsSync(dest)) {
      const ext = path.extname(rawName);
      const base = path.basename(rawName, ext);
      let n = 1;
      while (fs.existsSync(path.join(downloadsDir, `${base} (${n})${ext}`))) {
        n += 1;
      }
      dest = path.join(downloadsDir, `${base} (${n})${ext}`);
    }
    item.setSavePath(dest);
    item.once("done", (_doneEvent, state) => {
      if (state === "completed" && mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send("notra:download-done", {
          filename: path.basename(dest),
          savePath: dest,
        });
      }
    });
  });

  if (process.platform === "darwin" && !app.isPackaged) {
    const devIcon = path.join(__dirname, "assets", "icon.png");
    if (fs.existsSync(devIcon)) {
      app.dock.setIcon(devIcon);
    }
  }

  const alreadyUp = await isHttpReady(`${APP_URL}/health`);
  createWindow(alreadyUp);

  if (!alreadyUp) {
    const ready = await ensureBackendAndWorker();
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (ready) {
        mainWindow.loadURL(APP_URL);
      } else {
        mainWindow.loadURL(
          splashHtml(
            `Could not reach local backend at ${REPO_ROOT}. Run setup.sh or check PostgreSQL.`
          )
        );
      }
    }
  } else {
    ensureLocalPostgres();
    ensureLocalOllama();
  }

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      isHttpReady(`${APP_URL}/health`).then((up) => createWindow(up));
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
