window.addEventListener("DOMContentLoaded", () => {
  if (process.platform === "darwin") {
    document.documentElement.classList.add("is-electron-mac");
  }
});
