# Troubleshooting

Start with a bounded demo run to separate local Python/worker issues from
Bitcoin Core issues:

```powershell
python -m lottery_miner --headless --duration 10
```

This uses demo defaults only when no `bitcoin-miner.toml` is present in the
current directory. If you already have a Core configuration there, use an
explicit TOML file containing `mode = "demo"`. Demo makes no bitcoin and does
not prove that your node connection is configured.

## Startup and dashboard problems

| Symptom | Check and action |
| --- | --- |
| `No module named lottery_miner` | Run from the project root, containing the `lottery_miner` directory. Check that the terminal uses the intended Python installation. |
| `No module named tomllib` | Use Python 3.11 or newer. |
| Invalid TOML | Use flat keys, quoted strings, and single-quoted Windows paths. TOML has different syntax from Core's `bitcoin.conf`. |
| Unknown configuration option | Correct the key using the [complete reference](CONFIGURATION.md#complete-settings-reference). Do not add a `rpc_password` key or nested tables. |
| Cannot read configuration file | Check `--config` spelling and permissions. An explicitly named missing file is an error. |
| Port/address already in use | Stop the earlier application instance, or choose another `port` in TOML and restart. The startup terminal prints the actual URL. |
| Dashboard says disconnected | Verify the Python process is running and open its printed `http://127.0.0.1:PORT` URL. A saved HTML file opened through `file://` cannot control the app. |
| Start returns “already running” | Wait for the current `starting`, `mining`, or `stopping` session to finish. Repeated Start does not create additional worker groups. |
| Missing or invalid session token | Reload the dashboard after restarting the Python process. Each server startup has a fresh token. |
| Cross-origin/Host refusal | Use the exact local dashboard URL. Embedded frames, other websites, public proxies, and remote access are outside this server's interface. |
| Browser closes but CPU stays busy | Closing a tab does not stop mining. Reopen the dashboard and press Stop, or use Ctrl+C in its terminal. |

The dashboard requires JavaScript. It serves local CSS/modules and does not
need an external CDN. If you edit frontend code, inspect your browser console
for syntax errors and reload the page.

## RPC connectivity and authentication

Core must be running with `server=1`, on the same computer. Verify the chain and
RPC endpoint independently with `bitcoin-cli`, using the same `-chain` and any
custom `-datadir`/port options used by your node. For example:

```powershell
bitcoin-cli -chain=main getblockchaininfo
```

Do not copy a password, cookie content, seed phrase, or private key into an issue
report. Useful diagnostics include the application version, Python version,
mode, chain, worker count, sanitized error text, and whether the equivalent
local `bitcoin-cli` command succeeds.

| Message or symptom | Meaning and next step |
| --- | --- |
| Could not reach Bitcoin Core RPC | Check that Core has finished starting, `server=1` is enabled, and `rpc_url` uses its RPC port. Core's P2P port is a different service. |
| RPC cookie could not be read | The path may be incorrect, Core may not have created it yet, or the OS user lacks access. Check the actual network-specific data directory. |
| Cookie invalid format | Point at `.cookie`, not `bitcoin.conf`, `debug.log`, or a wallet file. Do not paste the cookie itself into TOML. |
| Configure cookie or password environment | Set `rpc_cookie`, or set `rpc_user` and the named password environment variable. They are alternative authentication methods. |
| Core rejected RPC authentication | Check username/environment password or the cookie path for the running chain. Restarting Core rotates the cookie; the app rereads it on each call. |
| RPC URL must be loopback HTTP | Remote IPs/domains, HTTPS, URL credentials, queries, and fragments are deliberately rejected. This application expects a local node. |
| RPC redirects refused | Configure the direct node endpoint, not a redirecting proxy. Credentials are not forwarded through redirects. |
| Invalid/mismatched RPC response or invalid JSON | The selected port may not belong to Bitcoin Core, or another service/proxy may be answering. Check `rpc_url` and the node startup log. |
| RPC response exceeds limit | The transport caps responses at 32 MiB. Confirm you are speaking to Core; inspect the returned template in a development environment before changing this bound. |

The client ignores HTTP proxy environment variables. It does not discover a
remote node or fall back to a public RPC service. Errors stop hashing; correct
the problem before starting another session.

## Chain, synchronization, and address errors

**Node chain does not match configuration.** Mainnet is named `main` in the app
and Core RPC. Other supported names are `testnet4` and `regtest`. Changing only
the application `chain` does not change its URL or cookie path. Check all three
settings together. Legacy testnet3 and signet are unsupported.

**Core is still syncing.** Allow initial block download and validation to
complete. Compare `blocks` with `headers`, inspect `verificationprogress`, and
wait for `initialblockdownload` to become false. The app checks that field on
mainnet/testnet4 before starting workers. A fresh regtest chain is intentionally
allowed for local testing. See [Core's chain-state fields](https://bitcoincore.org/en/doc/30.0.0/rpc/blockchain/getblockchaininfo/).

**Core reports no peers or a stale chain.** Restore the node's P2P network
connectivity. `getblocktemplate` can refuse work while a public-network node is
not ready; do not bypass readiness checks by modifying the miner. Cookie/RPC
success by itself does not mean the node is current.

**Payout address is not valid for this node's chain.** Paste a public receiving
address from the intended wallet and network. Remove surrounding accidental
spaces and verify the address in the wallet. The app delegates address syntax
and script resolution to Core; it cannot verify you own the address or possess
a wallet backup. A valid address is not a reason to provide the app with private
keys.

**Pruning did not eliminate a large download.** Pruning limits retained old
block files, while Core still validates chain history. It does not bypass initial
sync. Solo Forge needs current templates, not a full historical transaction
index. Review [Core's pruning option](https://github.com/bitcoin/bitcoin/blob/v30.0/share/examples/bitcoin.conf)
before changing an existing node's storage configuration.

## CPU usage, hashrate, and timing

**The application uses a CPU core continuously.** This is the work requested
by mining. Reduce `workers` and restart the application if you need more capacity
for other software. The default is one process. This version has no temperature
sensor integration, power limit, scheduled start, or background service manager.

**Hashrate is zero during startup.** Core readiness checks and process startup
precede hashing. Once mining starts, worker reports and the recent rate window
need time to populate. Check Activity and the error banner if it remains zero.

**Hashrate fluctuates.** The display uses reported batches in a recent window,
not a hardware specification. CPU scheduling, other programs, worker count,
startup, and RPC pauses can affect it. The session total can omit the final
partial reporting interval when stopped. Best/latest hashes are sampled metrics,
not a live stream of every attempt.

**Stop briefly shows `stopping`.** Workers check cancellation between batches;
the coordinator may also be waiting for a bounded RPC operation. Reducing
`batch_size` improves how often workers check for new work or cancellation.
Do not repeatedly start another copy while the current one is shutting down.

**A worker exited unexpectedly.** The engine stops the session and cleans up
its siblings. Check system resources and any recent backend changes. Reproduce
with one worker in demo mode, then use the development tests before restarting
Core mode.

**No block arrived after ten minutes.** Ten minutes is a network-wide average,
not a personal reward interval or scheduled draw. Your miner attempts hashes
continuously. Each job has a distinct coinbase extranonce and a random starting
nonce; it then scans that nonce space efficiently. This has the same per-hash
chance as drawing fresh random nonces, without deliberately repeating guesses.
CPU mainnet block discovery remains extraordinarily unlikely.

**The ten-minute chance is tiny or unavailable.** It is calculated only in Core
mode from measured hashrate and the current target. A missing rate/target makes
the value unavailable. It assumes a constant rate and target and does not model
outages or winning propagation races. Waiting longer does not improve the next
independent hash. It is not a profitability estimate.

## Template and block errors

An invalid template or an unsupported mandatory rule stops the session. Preserve
the error text and reproduce against an isolated regtest node. Do not remove
coinbase, witness commitment, weight, sigop, or rule checks merely to make the
error disappear. The assembler validates its supported template fields, while
Core remains responsible for full consensus validation. The template interface
is documented in [getblocktemplate](https://bitcoincore.org/en/doc/30.0.0/rpc/mining/getblocktemplate/).

A **stale** proof extended a tip that is no longer current when checked. Other
miners and local parallel workers can move the tip before a queued solution is
handled. A **rejected** proof reached `submitblock`, which returned a rejection
result. The activity event stores that result when available. Keep the raw
candidate for investigation instead of changing consensus rules or retrying it
in a loop.

An **accepted** result means the connected Core node returned success. It does
not guarantee the block remains in the active chain, reaches peers first, or
creates spendable coins immediately. Inspect its hash using the same node and
your wallet separately. Bitcoin Core's [submitblock documentation](https://bitcoincore.org/en/doc/30.0.0/rpc/mining/submitblock/)
defines the null/specific-rejection response contract.

## Saved block results and recovery

The SQLite database is `forge.sqlite3` inside `--data-dir` (default `data`).
Found candidate bytes are committed **before** submission. The `blocks` table
retains records indefinitely; there is no automated retry queue or resubmission.

| Stored result | Interpretation |
| --- | --- |
| `found` | Proof saved before final classification/submission. A shutdown or failure may have interrupted later steps; this alone says nothing about node acceptance. |
| `accepted` | Core returned a null result for submission. Verify current chain status independently. |
| `rejected` | Core returned a non-null submission result. Inspect the associated activity event for its reason. |
| `stale` | Candidate no longer extended the checked current tip. |
| `demo-solved` | Artificial demo proof; never a Bitcoin payout. |
| `submission-unknown` | Submission raised an error or timed out, so the application cannot establish whether Core received or accepted it. |

`GET /api/blocks` on the dashboard server lists recent record metadata,
including record IDs and hashes. Export a specific record without making an RPC
call:

```powershell
python scripts/export_block.py --id 12 --output candidate.hex --data-dir data
```

Replace `12` with the record ID from your own database. Keep track of its mode
and chain; demo bytes are not mainnet candidates. For `submission-unknown`,
inspect the candidate hash on the original node, for example:

```powershell
bitcoin-cli -chain=main getblockheader "YOUR_SAVED_BLOCK_HASH"
```

If available, inspect the reported confirmations/chain status. A lookup error
means that node cannot return the header; it does not prove no other node saw
the block. Decide how to investigate or manually submit only after reviewing
the original chain, tip, and saved bytes. The export script and normal app
startup never automatically submit old records.

For backup, stop the app cleanly before copying `forge.sqlite3`. SQLite may use
`-wal` and `-shm` companion files while the app is running, so copying only the
main file mid-session is not a dependable backup. The database contains public
candidate blocks and operational history, not wallet keys; it is not a wallet
backup.

## Tests and reproducible reports

Run the standard-library suite from the project root:

```powershell
python -m unittest discover -s tests -v
```

Protocol/unit tests and loopback HTTP tests can run without Bitcoin Core. A mock
RPC server verifies transport and control behavior, but does not establish
consensus acceptance. The optional `tests/test_regtest.py` integration test uses
an isolated temporary regtest node without public peers. Set `BITCOIND` to your
installed executable's absolute path and run:

```powershell
$env:BITCOIND = 'C:\Program Files\Bitcoin\daemon\bitcoind.exe'
python -m unittest discover -s tests -p test_regtest.py -v
```

Replace the illustrative executable path with your installation's actual path.
Without an available Core executable this test is skipped, not evidence of
successful Core acceptance. Follow [Testing](TESTING.md) for the full procedure
and interpretation. Do not use a live mainnet reward as a practical acceptance
test.

When reporting a defect, include a minimal configuration with credential
references removed, selected chain, Python/app/Core versions, exact command,
sanitized error, and whether it reproduces in demo or regtest. For frontend
extensions, include browser-console errors and the relevant visualization code.
Do not publish authentication cookies or wallet recovery material.
