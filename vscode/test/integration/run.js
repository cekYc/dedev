// Integration test in a real VS Code against real Dedev engines:
//   DEDEV_PYTHON=<python with the requirements> VSCODE_EXE=<Code.exe> node test/integration/run.js
// VS Code runs isolated (own user data and extensions folders, no other extensions).
"use strict";
const { spawn } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const extensionRoot = path.resolve(__dirname, "..", "..");
const work = fs.mkdtempSync(path.join(os.tmpdir(), "dedev-itest-"));

function defaultCode() {
  if (process.platform === "win32") {
    return path.join(process.env.LOCALAPPDATA || "", "Programs", "Microsoft VS Code", "Code.exe");
  }
  return process.platform === "darwin"
    ? "/Applications/Visual Studio Code.app/Contents/MacOS/Electron" : "code";
}

function waitForFile(file, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const timer = setInterval(() => {
      if (fs.existsSync(file)) {
        clearInterval(timer);
        resolve(JSON.parse(fs.readFileSync(file, "utf8")));
      } else if (Date.now() > deadline) {
        clearInterval(timer);
        reject(new Error(`zaman aşımı: ${file}`));
      }
    }, 100);
  });
}

async function main() {
  const python = process.env.DEDEV_PYTHON || "python";
  const harness = spawn(python, ["-u", path.join(__dirname, "harness.py"), work],
                        { stdio: ["ignore", "inherit", "inherit"] });
  const harnessDone = new Promise((resolve) => harness.on("exit", resolve));
  const ready = await waitForFile(path.join(work, "ready.json"), 60000);

  const userData = path.join(work, "user-data");
  fs.mkdirSync(path.join(userData, "User"), { recursive: true });
  fs.writeFileSync(path.join(userData, "User", "settings.json"), JSON.stringify({
    "dedev.profile": "itest", "security.workspace.trust.enabled": false,
    "window.restoreWindows": "none", "update.mode": "none", "telemetry.telemetryLevel": "off",
    "workbench.startupEditor": "none", "git.enabled": false, "files.autoSave": "off",
    "extensions.autoUpdate": false, "extensions.autoCheckUpdates": false,
  }));
  const env = { ...process.env, APPDATA: path.join(work, "appdata"),
                XDG_CONFIG_HOME: path.join(work, "appdata"), DEDEV_ITEST: path.join(work, "ready.json") };
  delete env.ELECTRON_RUN_AS_NODE;
  const code = spawn(process.env.VSCODE_EXE || defaultCode(), [
    ready.guest_root,
    `--extensionDevelopmentPath=${extensionRoot}`,
    `--extensionTestsPath=${path.join(__dirname, "index.js")}`,
    `--user-data-dir=${userData}`, `--extensions-dir=${path.join(work, "extensions")}`,
    "--disable-extensions", "--disable-workspace-trust", "--skip-welcome", "--skip-release-notes",
    "--disable-telemetry", "--new-window",
  ], { env, stdio: "inherit" });
  const status = await new Promise((resolve) => code.on("exit", resolve));
  fs.writeFileSync(path.join(work, "stop"), "");
  await harnessDone;
  const resultFile = path.join(work, "result.json");
  const result = fs.existsSync(resultFile) ? JSON.parse(fs.readFileSync(resultFile, "utf8"))
    : { ok: false, error: "sonuç dosyası yok" };
  console.log(JSON.stringify(result, null, 2));
  const ok = result.ok && status === 0;
  if (ok) fs.rmSync(work, { recursive: true, force: true });
  console.log(`VS Code çıkış kodu: ${status}${ok ? "" : `; çalışma klasörü korundu: ${work}`}`);
  process.exit(ok ? 0 : 1);
}

main().catch((err) => {
  console.error(err);
  fs.writeFileSync(path.join(work, "stop"), "");
  process.exit(1);
});
