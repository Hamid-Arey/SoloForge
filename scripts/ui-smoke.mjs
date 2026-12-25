/**
 * Browser smoke test with Node 22+ built-ins and an installed Chromium browser.
 * Run: node scripts/ui-smoke.mjs
 * Optional: CHROME_PATH and PYTHON environment variables override the binaries.
 * It launches its own demo server, hashes briefly, verifies Start/Stop, checks
 * for browser errors and horizontal overflow, and saves two screenshots.
 */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, writeFile, readFile, access, rm } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const output = path.join(root, "test-results");
const profile = path.join(output, `chrome-profile-${process.pid}`);
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const children = [];
let socket;
let baseURL;
let cdp;
const errors = [];

async function until(check, message, timeout = 15000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    const result = await check();
    if (result) return result;
    await pause(100);
  }
  throw new Error(`Timed out: ${message}`);
}

async function findBrowser() {
  const candidates = process.env.CHROME_PATH ? [process.env.CHROME_PATH] : process.platform === "win32" ? [
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
  ] : process.platform === "darwin" ? ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"] : ["/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"];
  for (const candidate of candidates) {
    try { await access(candidate); return candidate; } catch { /* try next */ }
  }
  throw new Error("No Chromium browser found. Set CHROME_PATH to its executable.");
}

function launch(command, args) {
  const child = spawn(command, args, { cwd: root, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  children.push(child);
  child.output = "";
  child.stdout.on("data", (chunk) => { child.output += chunk.toString(); });
  child.stderr.on("data", (chunk) => { child.output += chunk.toString(); });
  child.on("error", (error) => { child.launchError = error; });
  return child;
}

async function evaluate(expression) {
  const result = await cdp("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true, userGesture: true });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
  return result.result.value;
}

async function status() {
  const response = await fetch(`${baseURL}/api/status`);
  return response.json();
}

async function screenshot(name) {
  const result = await cdp("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  await writeFile(path.join(output, name), Buffer.from(result.data, "base64"));
}

try {
  await mkdir(output, { recursive: true });
  const config = path.join(output, "ui-config.toml");
  await writeFile(config, 'mode = "demo"\nport = 0\nworkers = 1\n');
  const server = launch(process.env.PYTHON || "python", ["-u", "-m", "lottery_miner", "--config", config, "--data-dir", path.join(output, "ui-data")]);
  baseURL = await until(() => {
    if (server.launchError) throw server.launchError;
    if (server.exitCode !== null) throw new Error(`Demo server exited: ${server.output}`);
    return server.output.match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
  }, "demo server startup");
  assert.equal((await status()).running, false, "opening the server must not start mining");

  // This disposable browser only visits the local test server. In-process GPU
  // and no-sandbox allow headless rendering inside a restricted Windows runner.
  const chrome = launch(await findBrowser(), ["--headless=new", "--disable-gpu", "--in-process-gpu", "--no-sandbox", "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank"]);
  const debugPort = await until(async () => {
    if (chrome.launchError) throw chrome.launchError;
    if (chrome.exitCode !== null) throw new Error(`Browser exited: ${chrome.output}`);
    try { return (await readFile(path.join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0]; } catch { return null; }
  }, "browser debugging port");
  const targets = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json();
  const page = targets.find((target) => target.type === "page");
  assert.ok(page, "browser page target exists");
  socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener("open", resolve, { once: true }); socket.addEventListener("error", reject, { once: true }); });
  let nextID = 0;
  const pending = new Map();
  socket.addEventListener("message", (event) => {
    const message = JSON.parse(event.data);
    if (process.env.UI_DEBUG) console.log("CDP received", message.method || `response ${message.id}${message.error ? " error" : ""}`);
    if (message.id) {
      const task = pending.get(message.id);
      if (!task) return;
      pending.delete(message.id);
      clearTimeout(task.timer);
      if (message.error) task.reject(new Error(JSON.stringify(message.error)));
      else task.resolve(message.result);
    } else if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails);
    else if (message.method === "Log.entryAdded" && message.params.entry.level === "error") errors.push(message.params.entry);
    else if (message.method === "Runtime.consoleAPICalled" && message.params.type === "error") errors.push(message.params);
  });
  cdp = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++nextID;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 10000);
    pending.set(id, { resolve, reject, timer });
    if (process.env.UI_DEBUG) console.log("CDP sent", method);
    socket.send(JSON.stringify({ id, method, params }));
  });
  await cdp("Runtime.enable");
  await cdp("Log.enable");
  await cdp("Page.enable");
  await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1100, deviceScaleFactor: 1, mobile: false });
  await cdp("Page.navigate", { url: baseURL });
  await until(() => evaluate('document.getElementById("connection-label")?.textContent === "Local application connected"'), "dashboard initial connection");
  assert.match(await evaluate('document.getElementById("mode-pill").textContent'), /DEMO.*NO REAL BTC/);
  assert.equal(await evaluate('document.getElementById("start-button").disabled'), false);
  assert.equal(await evaluate('document.getElementById("stop-button").disabled'), true);
  assert.equal((await status()).running, false, "dashboard load must not start mining");

  await evaluate('document.getElementById("start-button").click()');
  await until(async () => {
    const current = await status();
    if (current.state === "error") throw new Error(`Mining worker failed: ${current.last_error}`);
    return current.total_hashes > 0;
  }, "demo worker hashes");
  await until(() => evaluate('document.getElementById("engine-state").textContent === "Mining in progress"'), "dashboard mining state");
  await pause(4000);
  assert.equal(await evaluate('document.getElementById("stop-button").disabled'), false);
  assert.equal(await evaluate('document.documentElement.scrollWidth <= window.innerWidth'), true, "desktop must not scroll horizontally");
  await screenshot("dashboard-desktop.png");

  await cdp("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await pause(300);
  assert.equal(await evaluate('document.documentElement.scrollWidth <= window.innerWidth'), true, "mobile must not scroll horizontally");
  await screenshot("dashboard-mobile.png");

  await evaluate('document.getElementById("stop-button").click()');
  await until(async () => !(await status()).running, "worker stop");
  const stopped = await status();
  assert.equal(stopped.state, "idle", `Engine stopped in ${stopped.state}: ${stopped.last_error || "no error reported"}`);
  await until(() => evaluate('document.getElementById("engine-state").textContent === "Ready when you are"'), "dashboard idle state");
  assert.equal(await evaluate('document.getElementById("start-button").disabled'), false);
  assert.equal(await evaluate('document.getElementById("stop-button").disabled'), true);
  assert.equal(errors.length, 0, `Browser errors/CSP failures: ${JSON.stringify(errors)}`);
  const finalStatus = await status();
  console.log(JSON.stringify({ result: "passed", checks: ["no automatic mining", "demo clearly labeled", "Start", "real hashes measured", "Stop", "idle controls", "no console or CSP errors", "desktop and mobile overflow"], total_hashes: finalStatus.total_hashes, screenshots: ["test-results/dashboard-desktop.png", "test-results/dashboard-mobile.png"] }, null, 2));
} catch (error) {
  const diagnostics = { browser_errors: errors };
  if (baseURL) {
    try {
      const current = await status();
      diagnostics.engine = { state: current.state, running: current.running, last_error: current.last_error, events: current.events?.slice(-5) };
    } catch (failure) { diagnostics.engine = failure.message; }
  }
  if (socket?.readyState === WebSocket.OPEN && cdp) {
    try {
      diagnostics.dashboard = await evaluate('Object.fromEntries(["connection-label","engine-state","control-feedback","mining-error"].map(id => [id, document.getElementById(id)?.textContent]))');
    } catch (failure) { diagnostics.dashboard = failure.message; }
  }
  console.error("UI smoke failure diagnostics:", JSON.stringify(diagnostics, null, 2));
  if (process.env.UI_DEBUG) for (const child of children) console.error(child.output);
  throw error;
} finally {
  // Stop workers before terminating the server, even when an assertion fails.
  if (baseURL) {
    try {
      const session = await (await fetch(`${baseURL}/api/session`)).json();
      await fetch(`${baseURL}/api/stop`, { method: "POST", headers: { "Content-Type": "application/json", "X-Miner-Token": session.token }, body: "{}" });
      await until(async () => !(await status()).running, "cleanup worker stop");
    } catch { /* server may not have started */ }
  }
  if (socket?.readyState === WebSocket.OPEN && cdp) {
    await cdp("Browser.close").catch(() => {});
    socket.close();
  }
  for (const child of children.reverse()) {
    if (child.exitCode === null) child.kill();
  }
  // Only remove this invocation's disposable profile, after checking its root.
  if (path.resolve(profile).startsWith(path.resolve(output) + path.sep)) {
    await pause(200);
    await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 }).catch(() => {});
  }
}
