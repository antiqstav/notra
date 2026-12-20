const { app, BrowserWindow, Menu, ipcMain, Notification, session, shell } = require("electron");
const { spawn, execFileSync } = require("child_process");
const http = require("http");
const os = require("os");
const path = require("path");
const fs = require("fs");

const APP_URL = "http://127.0.0.1:8000";

function findFirstExisting(paths) {
  for (const p of paths) {
    if (p && fs.existsSync(p)) return p;
  }
  return null;
}

function resolveRuntimeContext() {
  // 1. Explicit env override
  if (process.env.NOTRA_WORKSPACE && fs.existsSync(process.env.NOTRA_WORKSPACE)) {
    return {
      runtimeRoot: process.env.NOTRA_WORKSPACE,
      sourceCore: process.env.NOTRA_WORKSPACE,
      portableMode: false,
    };
  }

  // 2. Developer workspace baked in during local dev build (only if it actually exists on this Mac)
  const configPath = path.join(__dirname, "notra-config.json");
  if (fs.existsSync(configPath)) {
    try {
      const cfg = JSON.parse(fs.readFileSync(configPath, "utf8"));
      if (
        cfg.workspaceRoot &&
        fs.existsSync(path.join(cfg.workspaceRoot, "backend", "app", "main.py"))
      ) {
        return {
          runtimeRoot: cfg.workspaceRoot,
          sourceCore: cfg.workspaceRoot,
          portableMode: false,
        };
      }
    } catch {
      // ignore malformed config
    }
  }

  // 3. Running unpacked from repo via `npm --prefix desktop start`
  if (!app.isPackaged) {
    const repoRoot = path.resolve(__dirname, "..");
    return {
      runtimeRoot: repoRoot,
      sourceCore: repoRoot,
      portableMode: false,
    };
  }

  // 4. Standalone / shared macOS app bundle (e.g. dragged from Notra.dmg on a friend's Mac)
  const appSupportRoot = path.join(os.homedir(), "Library", "Application Support", "Notra");
  const bundledCore = path.join(process.resourcesPath || "", "notra-core");
  return {
    runtimeRoot: appSupportRoot,
    sourceCore: fs.existsSync(bundledCore) ? bundledCore : appSupportRoot,
    portableMode: true,
  };
}

const CTX = resolveRuntimeContext();
const RUNTIME_ROOT = CTX.runtimeRoot;
const SOURCE_CORE = CTX.sourceCore;
const BACKEND_DIR = path.join(RUNTIME_ROOT, "backend");
const VENV_BIN = path.join(BACKEND_DIR, ".venv", "bin");

let backendProc = null;
let workerProc = null;
let ollamaProc = null;
let setupProc = null;
let setupPollTimer = null;
let mainWindow = null;

function enrichedEnv(extra = {}) {
  const basePath = process.env.PATH || "/usr/bin:/bin:/usr/sbin:/sbin";
  const brewPaths = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "/usr/local/sbin"];
  const mergedPath = [...brewPaths, basePath].join(":");
  return {
    ...process.env,
    PATH: mergedPath,
    ...extra,
  };
}

function findBrewBin() {
  return findFirstExisting(["/opt/homebrew/bin/brew", "/usr/local/bin/brew"]);
}

function findBootstrapScript() {
  return findFirstExisting([
    path.join(SOURCE_CORE, "scripts", "bootstrap.sh"),
    path.join(SOURCE_CORE, "desktop", "scripts", "bootstrap.sh"),
    path.join(process.resourcesPath || "", "notra-core", "scripts", "bootstrap.sh"),
    path.join(__dirname, "scripts", "bootstrap.sh"),
  ]);
}

function isRuntimeConfigured() {
  const hasUvicorn = fs.existsSync(path.join(VENV_BIN, "uvicorn"));
  const hasBackend = fs.existsSync(path.join(BACKEND_DIR, "app", "main.py"));
  const hasEnv = fs.existsSync(path.join(RUNTIME_ROOT, ".env"));
  return hasUvicorn && hasBackend && hasEnv;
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

async function waitForBackend(timeoutMs = 35000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (await isHttpReady(`${APP_URL}/health`)) {
      return true;
    }
    await new Promise((r) => setTimeout(r, 350));
  }
  return false;
}

function ensureLocalPostgres() {
  const toolsDir = path.join(RUNTIME_ROOT, "runtime");
  const pgCtl = findFirstExisting([
    path.join(toolsDir, "Postgres.app/Contents/Versions/latest/bin/pg_ctl"),
    path.join(toolsDir, "Postgres.app/Contents/Versions/19/bin/pg_ctl"),
    path.join(toolsDir, "Postgres.app/Contents/Versions/18/bin/pg_ctl"),
    "/Applications/Postgres.app/Contents/Versions/latest/bin/pg_ctl",
    "/Applications/Postgres.app/Contents/Versions/19/bin/pg_ctl",
    "/Applications/Postgres.app/Contents/Versions/18/bin/pg_ctl",
    "/opt/homebrew/opt/postgresql@18/bin/pg_ctl",
    "/usr/local/opt/postgresql@18/bin/pg_ctl",
  ]);
  if (!pgCtl) return;
  const pgBinDir = path.dirname(pgCtl);
  const pgIsReady = path.join(pgBinDir, "pg_isready");

  // If Postgres is already listening on 5433, nothing to start
  if (fs.existsSync(pgIsReady)) {
    try {
      execFileSync(pgIsReady, ["-h", "127.0.0.1", "-p", "5433"], { stdio: "ignore" });
      return;
    } catch {
      // not running yet
    }
  }

  const portableData = path.join(RUNTIME_ROOT, "pgdata");
  const pgData = findFirstExisting([
    fs.existsSync(path.join(portableData, "PG_VERSION")) ? portableData : null,
    "/opt/homebrew/var/postgresql@18",
    "/usr/local/var/postgresql@18",
  ]);
  if (!pgData) return;

  try {
    execFileSync(pgCtl, ["-D", pgData, "status"], { stdio: "ignore" });
  } catch {
    try {
      execFileSync(
        pgCtl,
        ["-D", pgData, "-o", "-p 5433 -k /tmp", "-l", path.join(pgData, "notra.log"), "start"],
        { stdio: "ignore" }
      );
    } catch {
      // Postgres may already be managed externally
    }
  }
}

function ensureLocalOllama() {
  const toolsDir = path.join(RUNTIME_ROOT, "runtime");
  const ollamaBin = findFirstExisting([
    path.join(toolsDir, "Ollama.app/Contents/Resources/ollama"),
    "/Applications/Ollama.app/Contents/Resources/ollama",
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

  const frontendDist = findFirstExisting([
    path.join(RUNTIME_ROOT, "frontend", "dist"),
    path.join(SOURCE_CORE, "frontend", "dist"),
  ]);

  const env = enrichedEnv({
    PYTHONPATH: BACKEND_DIR,
    ...(frontendDist ? { NOTRA_FRONTEND_DIST: frontendDist } : {}),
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
      { cwd: RUNTIME_ROOT, env, stdio: ["ignore", logFd, logFd] }
    );
  }

  if (fs.existsSync(pythonBin)) {
    workerProc = spawn(
      pythonBin,
      ["-m", "app.worker.runner"],
      { cwd: RUNTIME_ROOT, env, stdio: ["ignore", logFd, logFd] }
    );
  }

  return waitForBackend();
}

function sendSetupEvent(payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send("notra:setup-event", payload);
  }
}

async function transitionToApp() {
  if (setupPollTimer) {
    clearInterval(setupPollTimer);
    setupPollTimer = null;
  }
  sendSetupEvent({ type: "done" });
  const ready = await ensureBackendAndWorker();
  if (mainWindow && !mainWindow.isDestroyed()) {
    if (ready) {
      mainWindow.loadURL(APP_URL);
    } else {
      mainWindow.loadURL(
        splashHtml("Setup finished, but the local backend did not start. Please relaunch Notra.")
      );
    }
  }
}

function runBootstrapInApp() {
  if (setupProc) return;
  const script = findBootstrapScript();
  if (!script) {
    sendSetupEvent({ type: "error", message: "Setup script missing from Notra bundle." });
    return;
  }

  setupProc = spawn("/bin/bash", [script], {
    env: enrichedEnv({
      NOTRA_RUNTIME_ROOT: RUNTIME_ROOT,
      NOTRA_SOURCE_CORE: SOURCE_CORE,
    }),
    stdio: ["ignore", "pipe", "pipe"],
  });

  const handleChunk = (chunk) => {
    const lines = chunk.toString("utf8").split(/\r?\n/);
    for (const raw of lines) {
      const line = raw.trim();
      if (!line) continue;
      const stepMatch = line.match(/^@@STEP:(\d+):(.*)@@$/);
      const progMatch = line.match(/^@@PROGRESS:(\d+)@@$/);
      const errMatch = line.match(/^@@ERROR:(.*)@@$/);
      if (stepMatch) {
        sendSetupEvent({ type: "step", step: Number(stepMatch[1]), label: stepMatch[2] });
      } else if (progMatch) {
        sendSetupEvent({ type: "progress", percent: Number(progMatch[1]) });
      } else if (errMatch) {
        sendSetupEvent({ type: "error", message: errMatch[1] });
      } else if (line !== "@@DONE@@") {
        sendSetupEvent({ type: "log", line });
      }
    }
  };

  setupProc.stdout.on("data", handleChunk);
  setupProc.stderr.on("data", handleChunk);

  setupProc.on("exit", (code) => {
    setupProc = null;
    if (code === 0 && isRuntimeConfigured()) {
      transitionToApp();
    } else {
      sendSetupEvent({
        type: "error",
        message: "Setup did not finish cleanly (check details below and try again).",
      });
    }
  });
}

function runBootstrapInTerminal() {
  const script = findBootstrapScript();
  if (!script) {
    sendSetupEvent({ type: "error", message: "Setup script missing from Notra bundle." });
    return;
  }

  // Write a tiny clickable helper script in /tmp so Terminal runs it cleanly without escaping headaches
  const tmpCmd = path.join(os.tmpdir(), "notra-first-setup.command");
  const content = `#!/usr/bin/env bash
export NOTRA_RUNTIME_ROOT="${RUNTIME_ROOT}"
export NOTRA_SOURCE_CORE="${SOURCE_CORE}"
/bin/bash "${script}" --install-brew
STATUS=$?
if [ $STATUS -eq 0 ]; then
  echo ""
  echo "All done! Switching back to Notra..."
  sleep 2
else
  echo ""
  echo "Setup hit an error (code $STATUS). You can close this window and retry in Notra."
  read -p "Press Enter to close..."
fi
`;
  fs.writeFileSync(tmpCmd, content, { mode: 0o755 });
  shell.openPath(tmpCmd);

  if (setupPollTimer) clearInterval(setupPollTimer);
  setupPollTimer = setInterval(() => {
    const marker = path.join(RUNTIME_ROOT, ".setup-complete");
    if (fs.existsSync(marker) && isRuntimeConfigured()) {
      transitionToApp();
    }
  }, 2000);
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
  .wrap { text-align: center; max-width: 420px; padding: 24px; }
  .mark {
    width: 64px; height: 64px; margin: 0 auto 18px; border-radius: 16px;
    background: #0a120f; border: 1px solid rgba(52, 211, 153, 0.35);
    display: flex; align-items: center; justify-content: center;
    font-size: 32px; font-weight: 800; color: #f4faf6; letter-spacing: -0.04em;
    box-shadow: 0 12px 34px rgba(16, 185, 129, 0.16);
  }
  .dot { color: #10b981; }
  .msg { font-size: 13px; color: #9aa79f; letter-spacing: 0.01em; line-height: 1.5; }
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

function createWindow(mode) {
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

  if (mode === "ready") {
    mainWindow.loadURL(APP_URL);
  } else if (mode === "setup") {
    mainWindow.loadFile(path.join(__dirname, "setup.html"));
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
  if (setupPollTimer) {
    clearInterval(setupPollTimer);
    setupPollTimer = null;
  }
  if (setupProc && !setupProc.killed) {
    setupProc.kill("SIGTERM");
    setupProc = null;
  }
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

ipcMain.handle("notra:setup-check", () => ({
  hasBrew: Boolean(findBrewBin()),
  runtimeRoot: RUNTIME_ROOT,
}));

ipcMain.on("notra:setup-start", () => {
  runBootstrapInApp();
});

ipcMain.on("notra:setup-terminal", () => {
  runBootstrapInTerminal();
});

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
  if (alreadyUp) {
    createWindow("ready");
    ensureLocalPostgres();
    ensureLocalOllama();
  } else if (!isRuntimeConfigured()) {
    createWindow("setup");
  } else {
    createWindow("splash");
    const ready = await ensureBackendAndWorker();
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (ready) {
        mainWindow.loadURL(APP_URL);
      } else {
        mainWindow.loadFile(path.join(__dirname, "setup.html"));
      }
    }
  }

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      isHttpReady(`${APP_URL}/health`).then((up) => {
        if (up) createWindow("ready");
        else if (!isRuntimeConfigured()) createWindow("setup");
        else createWindow("splash");
      });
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
