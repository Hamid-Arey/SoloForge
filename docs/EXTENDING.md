# Add your own features

The visual layer, mining coordinator, block protocol and CPU backend are separate modules. Start with a copy of the project or a version-control branch, and use demo mode while you experiment. No build step is needed for frontend changes: save and reload the page.

## Your miner visual

The dashboard already calls `mountVisualization(container)` from `lottery_miner/static/visualization.js`. It must return an object with `update(status)` and `destroy()` functions. Replace the placeholder DOM with your own image, canvas, SVG, character or scene. The browser calls `update` after each successful status poll, about once a second.

Here is a minimal replacement that displays a state label. You can build your own mining character around the same interface:

```javascript
export function mountVisualization(container) {
  const label = document.createElement("p");
  container.replaceChildren(label);
  return {
    update(status) {
      label.textContent = status.running
        ? `Working at ${Math.round(status.hashrate).toLocaleString()} H/s`
        : "Resting";
    },
    destroy() {
      container.replaceChildren();
    },
  };
}
```

For a celebration, inspect `status.events` for **new IDs** whose type is `demo-solved` or `accepted`. Remember the largest ID you have seen so polling doesn't replay the same celebration each second. Initial events can include persisted history from an earlier app launch: initialize your cursor to the current highest ID before reacting to later events. `accepted` means the node accepted a block, not that money is confirmed. Always keep demo/testnet/regtest labels visible in any reward display.

Use `requestAnimationFrame` for smooth movement, and let hashrate/state control its speed or pose. The animation should not try to render once per hash: the miner can produce hundreds of thousands of hashes per second. Respect `matchMedia("(prefers-reduced-motion: reduce)")`, cancel animation frames and timers in `destroy()`, and avoid slowing down status polling. Browser background tabs may throttle drawing; backend mining continues independently.

## Listen from another module

The dashboard also broadcasts the same state:

```javascript
const onStatus = (event) => {
  const status = event.detail;
  console.log(status.state, status.hashrate);
};
window.addEventListener("miner:status", onStatus);
// Remove this listener when your component is disposed:
// window.removeEventListener("miner:status", onStatus);
```

Treat received state as read-only. The placeholder update is wrapped in a frontend error handler so a visual update error does not affect the mining engine. A failed visual mount or a syntax error still prevents the dashboard module from loading; use the browser console to diagnose it.

## Adding assets and modules

`server.py` deliberately serves a fixed `ASSETS` mapping. A new file will not be reachable just because it exists on disk. Add each new image, stylesheet or module there with the correct MIME type. Use self-hosted assets: the default Content Security Policy allows scripts, styles and connections from this local app only, and allows local/data images. Keep scripts in modules and CSS in stylesheets; inline event handlers and external CDNs are blocked. The existing inline SVG placeholder needs no extra asset entry.

For example, to add `static/miner.svg`, add this entry to `ASSETS` and use `<img src="/miner.svg" alt="Your description">`:

```python
"/miner.svg": ("miner.svg", "image/svg+xml"),
```

Restart the Python app when changing server code, and reload the page after editing JavaScript or CSS. If you add live configuration controls, validate them on the backend as strictly as the TOML loader and apply changes only with a defined worker lifecycle.

## Local API

API requests use the printed localhost origin, normally `http://127.0.0.1:8787`. The Host header must match localhost/127.0.0.1 and the bound port. Cross-origin browser requests are refused. This interface is for a local user and trusted local extensions.

| Method and path | Result |
| --- | --- |
| `GET /api/status` | Measured status snapshot, events and chart history |
| `GET /api/config` | Public configuration and app version; excludes RPC credentials and references |
| `GET /api/session` | `{ "token": "..." }` for this server process |
| `POST /api/start` | HTTP 202 and snapshot; HTTP 409 if a session is already running |
| `POST /api/stop` | HTTP 200 and snapshot; asynchronous, idempotent cancellation |
| `GET /api/blocks` | `{ "blocks": [...] }`, latest 100 saved records across modes/chains, newest first |

Control requests require `Content-Type: application/json`, `X-Miner-Token: <token>`, and the body `{}`. The browser retrieves the token itself. A restarted server rotates it. Do not put the token in a URL. The API cannot change settings or spend funds.

### Status fields

| Field | Meaning |
| --- | --- |
| `mode`, `chain` | `demo`/`core`; chain is `demo`, `regtest`, `testnet4`, or `main` |
| `state`, `running` | Lifecycle; running is true for starting/mining/stopping |
| `hashrate` | Rolling reported hashes per second; zero when stopped |
| `total_hashes` | Session reported attempts; may omit a final partial batch on Stop/crash |
| `accepted_blocks` | Session node acceptances, or artificial solutions in demo mode |
| `rejected_blocks`, `stale_blocks` | Session rejected/stale solutions |
| `session_found_blocks` | Solutions recognized by the coordinator, including those rejected or stale |
| `height` | Current candidate height; null before work is prepared |
| `target` | Current target as 64 hex characters; null before a candidate |
| `best_hash`, `last_hash` | Lowest reported session hash and latest reported hash; null before work |
| `uptime_seconds`, `workers` | Session elapsed time and configured process count |
| `payout_address` | Configured public payout address or null |
| `last_error` | Readable failure or null; a new Start clears it |
| `success_probability_10m` | Fixed-target/constant-rate Poisson estimate, 0..1, or null |
| `expected_seconds` | Mean wait at that target and rate, or null; not a guaranteed wait |
| `history` | Up to 120 `{time: Unix seconds, hashrate: number}` samples |
| `events` | Last 100 scoped audit events in oldest-to-newest order |

An event has `{id, time, type, message, data}`. `time` is an ISO8601 UTC timestamp. Recognized types include `starting`, `mining`, `stopped`, `error`, `accepted`, `rejected`, `stale`, `demo-solved` and `submission-unknown`. Block events can carry `hash`, `height` and `record_id`. Some rejection detail events contain `reason`. Additive fields/types may appear in future versions; ignore fields you don't understand.

Saved block metadata has `id`, `time`, `mode`, `chain`, `height`, `hash`, and `result`. Raw block hex stays in SQLite and can be exported with `scripts/export_block.py`; it is not returned by the HTTP metadata endpoint.

## Add a backend or other features

`worker.hash_batch(prefix, target, start, count)` is a small, deterministic CPU seam. A replacement must use Bitcoin SHA-256d, compare hashes with the correct byte order, count attempts accurately and respect cancellation between batches. Its result contains `hashes`, `last_hash`, `best_hash`, and a winning `nonce` or null. `run_worker` currently communicates via multiprocessing queues; an ASIC or native backend will need an adapter matching the coordinator's job/result lifecycle.

Stratum/ASIC support is a separate feature, not a configuration switch. It needs extranonce allocation, job IDs, share versus full-block target handling, subscriptions, authorization, stale-job cancellation, submission validation and tests against a compatible miner. Keep node submission on the coordinator side and do not send RPC secrets to devices.

Other useful additions include confirmed-reward tracking, per-device power metrics, alternate storage exports, configurable views, and notification hooks. Keep a node's `accepted` response distinct from confirmed spendable earnings. Avoid running slow plugins inside the hashing loop or while holding the engine's status lock.

## Verify a change

Run `python -m unittest discover -s tests -v` after protocol/backend/server changes. Use the optional real-Core regtest suite for anything affecting block bytes or templates. For visual work, use demo mode and `node scripts/ui-smoke.mjs` when Node and Chromium are installed. Check desktop/mobile behavior, reduced motion and your browser console. See [Testing](TESTING.md) for scope and commands.
