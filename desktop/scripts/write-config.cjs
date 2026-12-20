const fs = require("fs");
const path = require("path");

const desktopDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(desktopDir, "..");
const outPath = path.join(desktopDir, "notra-config.json");

const config = {
  workspaceRoot: repoRoot,
};

fs.writeFileSync(outPath, JSON.stringify(config, null, 2) + "\n", "utf8");
console.log(`Wrote ${outPath} -> ${repoRoot}`);
