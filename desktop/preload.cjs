const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("notraDesktop", {
  isMac: process.platform === "darwin",
  notify: (title, body) => {
    ipcRenderer.send("notra:notify", { title, body });
  },
  revealFile: (savePath) => {
    ipcRenderer.send("notra:reveal-file", { savePath });
  },
  onDownloadDone: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("notra:download-done", listener);
    return () => ipcRenderer.removeListener("notra:download-done", listener);
  },
});

contextBridge.exposeInMainWorld("notraSetup", {
  checkEnv: () => ipcRenderer.invoke("notra:setup-check"),
  startInApp: () => ipcRenderer.send("notra:setup-start"),
  startInTerminal: () => ipcRenderer.send("notra:setup-terminal"),
  onEvent: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("notra:setup-event", listener);
    return () => ipcRenderer.removeListener("notra:setup-event", listener);
  },
});

window.addEventListener("DOMContentLoaded", () => {
  if (process.platform === "darwin") {
    document.documentElement.classList.add("is-electron-mac");
  }
});
