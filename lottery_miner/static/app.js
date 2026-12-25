import { mountVisualization } from "./visualization.js";

const $ = (id) => document.getElementById(id);
const visual = mountVisualization($("visualization"));
const numberFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const stateLabels = { idle: "Ready when you are", starting: "Starting workers", mining: "Mining in progress", error: "Mining needs attention", stopping: "Stopping workers" };
let lastStatus = null;
let pending = false;
let connected = false;
let token = null;
let pollTimer = null;
let disposed = false;
let lastEventSignature = "";

function text(id, value) { $(id).textContent = value; }
function rateParts(rate) {
  if (!Number.isFinite(rate) || rate < 0) return ["—", "H/s"];
  const units = ["H/s", "kH/s", "MH/s", "GH/s", "TH/s", "PH/s", "EH/s"];
  let unit = 0;
  while (rate >= 1000 && unit < units.length - 1) { rate /= 1000; unit++; }
  return [new Intl.NumberFormat(undefined, { maximumFractionDigits: rate >= 100 ? 0 : rate >= 10 ? 1 : 2 }).format(rate), units[unit]];
}
function duration(seconds) {
  if (!Number.isFinite(seconds)) return "—";
  seconds = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = seconds % 60;
  if (hours >= 24) return `${Math.floor(hours / 24)}d ${hours % 24}h`;
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
}
function probability(value) {
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value === 0) return "0%";
  const percent = value * 100;
  if (percent < 0.0001) return `${percent.toExponential(2)}%`;
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 4 }).format(Math.min(percent, 100))}%`;
}

async function request(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(path, { ...options, signal: controller.signal, credentials: "same-origin", cache: "no-store" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || result.message || `Request failed (${response.status})`);
    return result;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("The local application took too long to respond.");
    throw error;
  } finally { clearTimeout(timeout); }
}

function setConnection(isConnected, error = "") {
  connected = isConnected;
  $("connection-dot").className = `status-dot ${connected ? "online" : "error"}`;
  text("connection-label", connected ? "Local application connected" : "Local application disconnected");
  $("connection-error").hidden = connected;
  text("connection-error", error ? `${error} Keep the Solo Forge terminal running, then reconnect here.` : "");
  if (!connected) {
    $("start-button").disabled = true;
    $("stop-button").disabled = true;
    $("live-indicator").hidden = true;
    $("engine-dot").className = "status-dot error";
    text("engine-state", "Connection lost · displayed data may be outdated");
  }
}

function updateControls(status) {
  const transitioning = ["starting", "stopping"].includes(status.state);
  $("start-button").disabled = !connected || pending || transitioning || status.running;
  $("stop-button").disabled = !connected || pending || status.state === "stopping" || !status.running;
}

function renderMode(status) {
  const demo = status.mode === "demo";
  const mainnet = !demo && status.chain === "main";
  const chain = { demo: "Demo lab", regtest: "Regtest", main: "Bitcoin mainnet", testnet4: "Testnet4", test: "Testnet3" }[status.chain] || status.chain || "Bitcoin Core";
  const label = demo ? "DEMO LAB · NO REAL BTC" : `${chain.toUpperCase()}${mainnet ? " · LIVE" : " · TEST COINS"}`;
  text("mode-pill", label);
  $("mode-pill").classList.toggle("mainnet", mainnet);
  text("chain-label", chain.toUpperCase());
  text("footer-mode", demo ? "DEMO MODE / NO REAL BTC" : `${chain.toUpperCase()} / BITCOIN CORE`);
  text("mode-description", demo
    ? "Demo mode uses real SHA-256 hashing at an easy, artificial target. Demo solutions are local experiments and have no Bitcoin value."
    : mainnet
      ? "Live Bitcoin mining. Candidates are built from your Bitcoin Core node and submitted to it when solved. CPU mining has an extremely small chance of earning Bitcoin."
      : `${chain} mining uses your Bitcoin Core node. These test coins have no real Bitcoin value.`);
  text("accepted-label", demo ? "DEMO SOLUTIONS" : "ACCEPTED BLOCKS");
  text("accepted-caption", demo ? "Local experiments · no real BTC" : "Accepted by your node · not finality");
  text("chance-caption", demo ? "Artificial demo target · no real BTC" : "Constant hashrate and target estimate");
  text("payout-address", demo ? "Demo only · no payout" : status.payout_address || "Not configured");
}

function renderChart(history) {
  const valid = (Array.isArray(history) ? history : []).filter((sample) => Number.isFinite(sample.time) && Number.isFinite(sample.hashrate)).slice(-120);
  const hasData = valid.length > 1;
  $("chart-empty").hidden = hasData;
  if (!hasData) {
    $("chart-line").setAttribute("d", "");
    $("chart-area").setAttribute("d", "");
    text("chart-range", "Waiting for samples");
    text("chart-svg-desc", "No measured hashrate samples yet.");
    return;
  }
  const max = Math.max(1, ...valid.map((sample) => sample.hashrate)) * 1.15;
  const start = valid[0].time;
  const end = valid[valid.length - 1].time;
  const span = Math.max(1, end - start);
  const points = valid.map((sample) => [((sample.time - start) / span) * 680, 165 - (Math.max(0, sample.hashrate) / max) * 150]);
  const path = points.map(([x, y], index) => `${index ? "L" : "M"}${x.toFixed(2)},${y.toFixed(2)}`).join(" ");
  $("chart-line").setAttribute("d", path);
  $("chart-area").setAttribute("d", `${path} L680,180 L0,180 Z`);
  const [value, unit] = rateParts(max / 1.15);
  text("chart-range", `Peak ${value} ${unit}`);
  // Backend times are Unix seconds; millisecond timestamps also work for extensions.
  const firstDate = new Date(start > 1e12 ? start : start * 1000);
  text("chart-start", timeFormat.format(firstDate));
  const [latest, latestUnit] = rateParts(valid[valid.length - 1].hashrate);
  text("chart-svg-desc", `Recent measured hashrate, latest ${latest} ${latestUnit}, peak ${value} ${unit}.`);
}

function renderEvents(events) {
  const rows = Array.isArray(events) ? events : [];
  const signature = rows.map((event) => event.id).join(",");
  text("event-count", `${rows.length} EVENT${rows.length === 1 ? "" : "S"}`);
  if (lastEventSignature === signature) return;
  lastEventSignature = signature;
  const list = $("activity-list");
  if (!rows.length) {
    const item = document.createElement("li");
    item.className = "empty-activity";
    item.textContent = "Your mining activity will appear here.";
    list.replaceChildren(item);
    return;
  }
  const fragment = document.createDocumentFragment();
  [...rows].sort((a, b) => b.id - a.id).slice(0, 60).forEach((event) => {
    const item = document.createElement("li");
    item.className = "activity-item";
    const dot = document.createElement("span");
    const type = String(event.type || "event");
    const category = /accept|found|success/.test(type) ? "success" : /error|reject/.test(type) ? "error" : /job|start|template/.test(type) ? "work" : "";
    dot.className = `activity-dot ${category}`;
    dot.setAttribute("aria-hidden", "true");
    const detail = document.createElement("div");
    const message = document.createElement("div");
    message.className = "activity-message";
    message.textContent = event.message || type;
    const subtitle = document.createElement("div");
    subtitle.className = "activity-type";
    subtitle.textContent = type.replaceAll("_", " ");
    detail.append(message, subtitle);
    const time = document.createElement("time");
    time.className = "activity-time";
    const date = new Date(event.time);
    if (!Number.isNaN(date.getTime())) {
      time.dateTime = date.toISOString();
      time.textContent = timeFormat.format(date);
      time.title = date.toLocaleString();
    }
    item.append(dot, detail, time);
    fragment.append(item);
  });
  list.replaceChildren(fragment);
}

function render(status) {
  lastStatus = status;
  const [rate, unit] = rateParts(status.hashrate);
  text("hashrate-value", rate);
  text("hashrate-unit", unit);
  text("total-hashes", Number.isFinite(status.total_hashes) ? numberFormat.format(status.total_hashes) : "—");
  text("accepted-blocks", Number.isFinite(status.accepted_blocks) ? numberFormat.format(status.accepted_blocks) : "—");
  text("rejected-blocks", Number.isFinite(status.rejected_blocks) ? numberFormat.format(status.rejected_blocks) : "—");
  text("stale-blocks", Number.isFinite(status.stale_blocks) ? numberFormat.format(status.stale_blocks) : "—");
  text("found-blocks", Number.isFinite(status.session_found_blocks) ? numberFormat.format(status.session_found_blocks) : "—");
  text("uptime", duration(status.uptime_seconds));
  text("chance", probability(status.success_probability_10m));
  text("worker-count", `${status.workers ?? "—"} worker${status.workers === 1 ? "" : "s"}`);
  text("engine-state", stateLabels[status.state] || status.state || "Ready when you are");
  $("engine-dot").className = `status-dot ${status.state === "error" ? "error" : status.running ? "active" : ""}`;
  $("live-indicator").hidden = !status.running;
  text("height", Number.isFinite(status.height) ? numberFormat.format(status.height) : "No active candidate");
  text("best-hash", status.best_hash || "No hashes recorded yet");
  text("last-hash", status.last_hash || "No hashes recorded yet");
  text("target", status.target || "No active candidate");
  $("mining-error").hidden = !status.last_error;
  text("mining-error", status.last_error ? `Mining engine: ${status.last_error}` : "");
  renderMode(status);
  renderChart(status.history);
  renderEvents(status.events);
  updateControls(status);
  try { visual.update(status); }
  catch (error) { console.error("Your visualization could not update:", error); }
  // Extensions can listen without changing the dashboard or mining engine.
  window.dispatchEvent(new CustomEvent("miner:status", { detail: status }));
}

async function poll() {
  if (disposed) return;
  try {
    const status = await request("/api/status");
    setConnection(true);
    render(status);
  } catch (error) { setConnection(false, error.message || "Unable to reach the local application."); }
  finally { if (!disposed) pollTimer = setTimeout(poll, 1000); }
}

async function control(action) {
  if (pending || !lastStatus) return;
  pending = true;
  updateControls(lastStatus);
  text("control-feedback", action === "start" ? "Starting your mining session…" : "Stopping workers…");
  try {
    if (!token) token = (await request("/api/session")).token;
    if (!token) throw new Error("The local application did not provide a control token. Reload this page.");
    await request(`/api/${action}`, { method: "POST", headers: { "Content-Type": "application/json", "X-Miner-Token": token }, body: "{}" });
    const status = await request("/api/status");
    setConnection(true);
    render(status);
    text("control-feedback", action === "start" ? "Start requested. Follow the status above." : "Stop requested. Follow the status above.");
  } catch (error) {
    // A restarted server changes its session token. Refresh it on the next attempt.
    token = null;
    text("control-feedback", error.message || "The request could not be completed.");
  } finally {
    pending = false;
    if (lastStatus) updateControls(lastStatus);
  }
}

$("start-button").addEventListener("click", () => control("start"));
$("stop-button").addEventListener("click", () => control("stop"));
document.querySelectorAll(".nav-item").forEach((link) => {
  link.addEventListener("click", () => {
    document.querySelectorAll(".nav-item").forEach((item) => {
      item.classList.remove("selected");
      item.removeAttribute("aria-current");
    });
    link.classList.add("selected");
    link.setAttribute("aria-current", "location");
  });
});
window.addEventListener("pagehide", () => {
  disposed = true;
  clearTimeout(pollTimer);
  visual.destroy();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) { disposed = false; poll(); }
});
request("/api/config").then((config) => text("version", `Solo Forge${config.version ? ` v${config.version}` : ""}`)).catch(() => {});
poll();
