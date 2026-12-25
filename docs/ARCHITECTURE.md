# Architecture

## Data flow

```text
 Browser dashboard (localhost only)
     | GET status / POST start, stop
 Local HTTP server ---- MinerEngine ---- SQLite audit log
                           |
             demo template OR Bitcoin Core RPC
                           |
              block builder (one unique coinbase per worker/job)
                           |
             multiprocessing queues: ID, header prefix, target
                           |
                   CPU worker processes
                           |
                 statistics / valid nonce
                           |
          coordinator rechecks PoW and current chain tip
                           |
         save raw candidate -> submitblock -> record outcome
```

The browser never performs mining. Closing a tab therefore does not stop it. Workers receive no addresses, wallet data, RPC credentials, URLs or full transaction sets. A dedicated coordinator thread owns templates and submission. SQLite access and status snapshots are synchronized.

## Modules

| File | Responsibility |
| --- | --- |
| `__main__.py` | CLI, browser launch, shutdown and bounded headless sessions |
| `config.py` | Validated immutable Settings and flat TOML loader |
| `rpc.py` | Bounded local JSON-RPC, cookie refresh and sanitized errors |
| `bitcoin.py` | Transaction framing, hashes, targets, coinbase and block construction |
| `worker.py` | Process entry point and replaceable `hash_batch` CPU backend |
| `engine.py` | Lifecycle, job rotation, metrics, proof verification and submissions |
| `store.py` | Durable events and candidate recovery records |
| `server.py` | Static assets, JSON API, Host/Origin and session-token checks |
| `static/app.js` | Dashboard polling and controls |
| `static/visualization.js` | User-owned visual extension point |

## Block construction

Core mode first checks `getblockchaininfo` against the configured chain and refuses non-regtest nodes in initial block download. `validateaddress` supplies the payout script for that chain. The miner never generates or signs a wallet key.

`getblocktemplate` is called with `rules: ["segwit"]`. All supplied transactions are included unchanged and in order. The builder verifies transaction framing, txids, optional wtxids and declared weights. It checks unknown mandatory rules, required version bits, block weight, size and sigops. It trusts Core for UTXO and script validity.

The coinbase script begins with the minimally encoded BIP34 height and contains template auxiliary flags, a session/job extranonce, and an identifying tag. The payout is the template's `coinbasevalue` in satoshis. When Core supplies a witness commitment, the builder checks it against the witness merkle tree, places it in a final zero-value output, and serializes the coinbase's zero witness reserved value. The primary merkle tree uses stripped txids.

Headers are 80 bytes: version, reversed previous hash, merkle root, timestamp, compact target, nonce. Workers receive the first 76 bytes. Double-SHA-256 digests are interpreted as little-endian integers for the target comparison. Displayed hashes reverse digest bytes.

Each job starts at a cryptographically randomized 32-bit nonce and traverses that nonce space without repetition. Distinct coinbase extranonces keep workers and refreshes from duplicating each other's jobs. Exhaustion requests new work. Hashing is continuous; there is no ten-minute timer.

## Refresh and submission

The coordinator checks the current tip about once per second, refreshes full templates every `refresh_seconds`, and refreshes after a solution. RPC calls and worker batches add latency; this is a hobby CPU implementation, not a low-latency mining proxy. Recent old jobs remain recognizable because an earlier transaction template can still be valid on the same parent.

The coordinator independently verifies each reported solution. It stores a complete candidate before any submission, checks the parent against the node, and submits through `submitblock`. Null means accepted by that node. Other results are rejected and retained with the reason in the event log. A submission exception records `submission-unknown` and stops the session. No automatic resubmission is attempted.

Accepted blocks may later become orphaned. The app does not monitor confirmation depth or wallet balances. Its accepted counter records node responses, not revenue.

## Lifecycle and measurements

The lifecycle is `idle -> starting -> mining -> stopping -> idle`, with an `error` state on failure. Start resets session measurements, launches a coordinator and then spawn-based workers. Startup RPC failures spawn no workers. Stop sets cancellation flags, ends worker loops, joins processes, and terminates damaged workers as a fallback. An RPC already in flight can take up to its timeout to return; an already submitted block cannot be recalled.

Workers report around every quarter-second, on solutions and on job changes. The total is **reported hashes**: a final partial report can be lost on Stop or worker failure. Hashrate is a five-second rolling estimate based on reported work; startup and job changes cause fluctuations. Hashrate becomes zero while stopped. Chart history holds up to 120 session samples. Best hash is the lowest reported hash of the session and has no predictive advantage for future attempts.

For a fixed target `T`, one hash succeeds with probability `(T + 1) / 2^256`. At measured hashrate `H`, the dashboard's Poisson estimate over 600 seconds is `-expm1(-600 * H * p)` and the expected wait is `1 / (H * p)`. These assume constant target and hashrate. Expected wait is not a deadline, and demo probabilities are suppressed.

## Persistence and local trust

SQLite uses WAL mode. Events retain a global tail of about 5,000 rows; the dashboard loads the last 100 events for its mode and chain. Full candidates are never automatically deleted. They can consume disk space over long sessions, especially on regtest or when blocks contain many transactions. Events, solution rows and raw blocks contain no wallet keys or RPC passwords.

The server binds only `127.0.0.1`. It checks Host and browser Origin, requires a per-process token for controls, refuses cross-site requests, and serves a fixed asset allowlist with a restrictive CSP. RPC uses loopback only, bypasses environment proxies, refuses redirects and rereads cookies. This is a local single-user tool; other processes or users on the same computer can access localhost and local files. Remote hosting and multi-user authentication are outside the supported deployment model.
