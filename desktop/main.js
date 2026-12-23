"use strict";
// Starts the bundled Waraqa server on this computer and shows its page in a window.
const {app, BrowserWindow, Menu, dialog, ipcMain, shell} = require("electron");
const {spawn} = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");

const SMOKE = process.argv.includes("--smoke-test"); // used by the build: open, check the page, exit
const START_TIMEOUT = 120_000; // the first start can be slow while antivirus software scans the files
let server = null, serverLog = "", origin = "", window = null, quitting = false;

function backendCommand() {
  const exe = process.platform === "win32" ? "waraqa-backend.exe" : "waraqa-backend";
  if (app.isPackaged) return [path.join(process.resourcesPath, "backend", exe), [], path.join(process.resourcesPath, "models")];
  // From a checkout: the Python where "waraqa[web]" is installed.
  return [process.env.WARAQA_PYTHON || "python", [path.join(__dirname, "backend.py")], path.join(__dirname, "build", "models")];
}

// The page's saved settings belong to its address, so keep the same port whenever it is free.
function freePort(wanted = 47860) {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.on("error", (error) => (wanted ? resolve(freePort(0)) : reject(error)));
    probe.listen(wanted, "127.0.0.1", () => { const {port} = probe.address(); probe.close(() => resolve(port)); });
  });
}

async function startServer() {
  const [command, first, models] = backendCommand();
  const port = await freePort();
  const args = [...first, "--host", "127.0.0.1", "--port", String(port), "--data", path.join(app.getPath("userData"), "data"), "--exit-with-parent"];
  if (fs.existsSync(models)) args.push("--model-dir", models);
  server = spawn(command, args, {stdio: ["pipe", "ignore", "pipe"], windowsHide: true});
  server.stdin.on("error", () => {});
  server.stderr.on("data", (data) => { serverLog = (serverLog + data).slice(-6000); });
  let failure = null;
  server.on("error", (error) => { failure = error.message; });
  server.on("exit", (code) => {
    failure = `The OCR engine stopped (code ${code}).`;
    if (origin && !quitting) fail(new Error(failure));
  });
  const url = `http://127.0.0.1:${port}`;
  for (const end = Date.now() + START_TIMEOUT; Date.now() < end;) {
    if (failure) throw new Error(failure);
    try { if ((await fetch(`${url}/api/config`)).ok) return url; } catch { /* not listening yet */ }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error("The OCR engine did not start in time.");
}

function fail(error) {
  if (SMOKE) { console.error(error, serverLog); app.exit(1); return; }
  dialog.showErrorBox("Waraqa", `${error.message}\n\n${serverLog.slice(-1500)}`);
  app.quit();
}

function createWindow() {
  window = new BrowserWindow({
    width: 1400, height: 950, minWidth: 420, minHeight: 500, title: "Waraqa", backgroundColor: "#111817",
    icon: path.join(__dirname, "resources", "icon.png"), show: !SMOKE,
    webPreferences: {preload: path.join(__dirname, "preload.js"), contextIsolation: true, sandbox: true, nodeIntegration: false},
  });
  const contents = window.webContents;
  contents.setWindowOpenHandler(() => ({action: "deny"}));
  contents.on("will-navigate", (event) => { if (!event.url.startsWith(`${origin}/`)) event.preventDefault(); });
  contents.on("context-menu", (_event, info) => {
    const items = info.isEditable ? [{role: "cut"}, {role: "copy"}, {role: "paste"}] : info.selectionText ? [{role: "copy"}] : [];
    if (items.length) Menu.buildFromTemplate(items).popup({window});
  });
  window.on("closed", () => { window = null; });
}

const trusted = (event) => origin && event.senderFrame && new URL(event.senderFrame.url).origin === origin;
ipcMain.handle("choose-folder", async (event, current) => {
  if (!trusted(event)) return null;
  const result = await dialog.showOpenDialog(window, {
    properties: ["openDirectory", "createDirectory"], defaultPath: typeof current === "string" && current ? current : undefined,
  });
  return result.canceled ? null : result.filePaths[0];
});
ipcMain.handle("open-folder", async (event, folder) => {
  // Folders only: opening a file could run it.
  if (trusted(event) && typeof folder === "string" && fs.statSync(folder, {throwIfNoEntry: false})?.isDirectory()) await shell.openPath(path.normalize(folder));
});

async function smokeTest() {
  const ready = await window.webContents.executeJavaScript(`new Promise((resolve) => {
    const started = Date.now();
    const check = () => {
      const folders = document.querySelector("[data-browse]");
      if (document.querySelector("#modelStatus.ready") && folders && !folders.hidden && !document.querySelector("#model_dir").disabled) resolve("ok");
      else if (Date.now() - started > 30000) resolve(document.body.innerText.slice(0, 1500));
      else setTimeout(check, 200);
    };
    check();
  })`);
  if (ready !== "ok") throw new Error(`The page is not ready: ${ready}`);
  console.log("smoke test passed");
  app.quit();
}

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on("second-instance", () => { if (window) { if (window.isMinimized()) window.restore(); window.focus(); } });
  app.on("window-all-closed", () => app.quit());
  app.on("will-quit", () => { quitting = true; server?.stdin.end(); }); // the server exits when its input closes
  app.whenReady().then(async () => {
    createWindow();
    await window.loadFile("loading.html");
    const url = await startServer();
    origin = url;
    if (!window) return;
    await window.loadURL(`${url}/`);
    if (SMOKE) await smokeTest();
  }).catch(fail);
}
