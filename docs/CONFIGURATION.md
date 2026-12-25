# Configuration and operation

Solo Forge is a local CPU solo miner. Demo mode makes real SHA-256d attempts
against an artificial easy target and never connects to Bitcoin. Core mode
constructs blocks from your Bitcoin Core node's templates and submits a solved
candidate to that node. It does not provide a mining pool, Stratum server, ASIC
driver, GPU backend, exchange account, or wallet.

The application needs Python 3.11 or newer and uses the Python standard library.
Run commands below from the project root. On Windows, `py` can replace `python`
if the Python launcher selects a supported version.

## Start with demo mode

```powershell
python -m lottery_miner --open
```

Open the printed local URL, normally `http://127.0.0.1:8787`, then press **Start
mining**. Browser mode starts idle. Closing a browser tab does not stop the
backend; press **Stop**, or use Ctrl+C in the application's terminal to exit.
These commands use demo defaults when no configuration file is present. If you
already have `bitcoin-miner.toml`, inspect its `mode` or pass an explicit demo
configuration before starting.

For a bounded demonstration without a browser:

```powershell
python -m lottery_miner --headless --duration 15
```

Headless mode starts immediately. Demo solutions have no monetary value.

## File selection and TOML syntax

Settings come from these sources, in order:

1. Built-in defaults.
2. The file named by `--config`, or `bitcoin-miner.toml` in the current directory
   when no explicit path is supplied and that file exists.

There are no environment overrides for general settings. The password variable
named by `rpc_password_env` is the single credential exception. Configuration
changes take effect after you exit and restart the application. Stop/Start in
the dashboard creates a new mining session with the already loaded settings.

The file is a **flat TOML document**, not a Bitcoin Core configuration file:

```toml
mode = "demo"
workers = 1
port = 8787
refresh_seconds = 5
batch_size = 4096
```

Do not add `[mining]`, `[rpc]`, or other tables. Unknown options, incorrect types,
and invalid ranges cause a startup error. Use single-quoted literal strings for
Windows paths, for example `rpc_cookie = 'C:\BitcoinData\.cookie'`; backslashes
in a double-quoted TOML string are escape characters.

The application does not expand `%APPDATA%`, `$env:APPDATA`, `$HOME`, or other
environment placeholders in TOML values. A leading `~` is expanded in a cookie
path. A relative `rpc_cookie` path is relative to the configuration file, not
the shell's current directory. `--data-dir` is relative to the current directory.

## Complete settings reference

| Key | Default | Accepted values and behavior |
| --- | --- | --- |
| `mode` | `"demo"` | `"demo"` or `"core"`. Only Core mode connects to Bitcoin Core. |
| `chain` | `"regtest"` | `"regtest"`, `"main"`, or `"testnet4"`. Must equal the connected node's chain in Core mode. The demo dashboard displays `demo` regardless of this setting. |
| `host` | `"127.0.0.1"` | The only accepted dashboard bind address. |
| `port` | `8787` | Integer 0–65535. Use an unused fixed port for normal operation; 0 chooses an available port and is useful in tests. |
| `workers` | `1` | Integer 1–32. Each worker is a separate CPU process. The app does not automatically detect or select a worker count. |
| `refresh_seconds` | `5` | Number 1–60. Core template refresh interval; tip changes are also polled about once per second. RPC latency can lengthen these intervals. |
| `batch_size` | `4096` | Integer 256–65536. Hashes attempted before a worker checks for replacement work or cancellation. Smaller batches generally improve responsiveness. |
| `rpc_url` | `"http://127.0.0.1:18443"` | HTTP endpoint on `127.0.0.1`, `localhost`, or `[::1]`. Embedded credentials, remote hosts, HTTPS, query strings, and fragments are rejected. |
| `rpc_cookie` | Unset | Nonempty path to the node's authentication cookie. Choose this or `rpc_user`. The cookie is reread before every RPC call. |
| `rpc_user` | Unset | Nonempty RPC username, without a colon or newline. Used with the password environment variable; incompatible with `rpc_cookie`. |
| `rpc_password_env` | `"BITCOIN_RPC_PASSWORD"` | Name of the environment variable holding the RPC password. The name must use letters, digits, and underscores and cannot start with a digit. |
| `payout_address` | `""` | Your receiving address for the selected network. Core mode validates it against the node before starting workers. Demo does not need it. |
| `rpc_timeout` | `10` | Number 1–60, in seconds, used for RPC network operations. |

Changing `chain` does **not** change `rpc_url` or discover a cookie. Configure all
three together. The default RPC ports are 8332 for mainnet, 48332 for testnet4,
and 18443 for regtest; custom node ports must be specified explicitly. These are
RPC ports, separate from P2P ports. See [Bitcoin Core chain defaults](https://github.com/bitcoin/bitcoin/blob/v30.0/src/chainparamsbase.cpp).

## Connect your own Bitcoin Core node

Install Bitcoin Core from its [official download page](https://bitcoincore.org/en/download/)
and follow its verification instructions. Solo Forge does not download, install,
launch, or synchronize a mainnet node for you.

In the node's existing `bitcoin.conf`, enable RPC:

```ini
server=1
```

Restart the node after changing its configuration. Leave RPC bound to its local
defaults. Do not add a public `rpcbind`, wildcard `rpcallowip`, router port
forwarding, or a public reverse proxy for this application. The dashboard and
RPC client are designed for the same computer; P2P networking is a separate
Bitcoin Core responsibility.

A pruned node can supply current block templates. Optional Core configuration
such as `prune=10000` targets retained block files in MiB; it does not make the
entire data directory that size or remove the initial validation work. No
`txindex` is needed by this miner. See [Bitcoin Core's configuration reference](https://github.com/bitcoin/bitcoin/blob/v30.0/share/examples/bitcoin.conf).

Before Core mode mining, inspect the selected node:

```powershell
bitcoin-cli -chain=main getblockchaininfo
```

For testnet4 or regtest, replace `main` with that exact chain name. Include the
same `-datadir` argument you use to start Core if it uses a custom directory.
Check `chain`, `blocks`, `headers`, `verificationprogress`, and
`initialblockdownload`. Mainnet and testnet4 startup is refused while
`initialblockdownload` is true. Matching header and block counts alone is not a
sync guarantee; allow Core to finish validation and maintain current peer
connections. Field descriptions are in [getblockchaininfo](https://bitcoincore.org/en/doc/30.0.0/rpc/blockchain/getblockchaininfo/).

### Cookie authentication

Use the actual cookie path for the running node and selected network. Core's
data directory can be customized. A typical directory has `.cookie` at its root
for mainnet, `testnet4/.cookie` for testnet4, and `regtest/.cookie` for regtest.
Check your node's configuration and startup log rather than assuming a path.

Example mainnet application configuration:

```toml
mode = "core"
chain = "main"
rpc_url = "http://127.0.0.1:8332"
rpc_cookie = 'C:\BitcoinData\.cookie'
payout_address = "REPLACE_WITH_YOUR_MAINNET_RECEIVING_ADDRESS"
workers = 1
```

Replace both path and address before use. The application does not automatically
find a cookie. Run it as an OS user with permission to read that file. A Core
restart normally changes cookie credentials; Solo Forge rereads the file for
each request, so no copied cookie value is needed.

### Username and environment password

If your node is already configured for RPC username/password authentication,
omit `rpc_cookie` and use:

```toml
mode = "core"
chain = "main"
rpc_url = "http://127.0.0.1:8332"
rpc_user = "your-rpc-username"
rpc_password_env = "BITCOIN_RPC_PASSWORD"
payout_address = "REPLACE_WITH_YOUR_MAINNET_RECEIVING_ADDRESS"
```

Set that variable in the environment that launches Python. In PowerShell, a
prompt avoids putting the password literal in the command history:

```powershell
$rpcSecret = Read-Host 'Bitcoin Core RPC password' -AsSecureString
$env:BITCOIN_RPC_PASSWORD = [System.Net.NetworkCredential]::new('', $rpcSecret).Password
python -m lottery_miner --config bitcoin-miner.toml --open
Remove-Item Env:BITCOIN_RPC_PASSWORD
```

The variable exists as plaintext in the process environment, as required by this
authentication option; prefer cookies when practical. Never add `rpc_password`
to TOML or put credentials in `rpc_url`. Both are refused. The public config API
omits the RPC URL, cookie path, username, and password variable name.

### Select a payout address

Use a receiving address from a wallet you control, on the selected chain. Core's
`validateaddress` verifies network/address syntax, not your ownership or ability
to recover the wallet. Check the address yourself before starting. Address
prefixes alone are not an ownership check, and some test networks share address
formats.

No seed phrase, private key, wallet password, or signing device is needed by
Solo Forge. Its coinbase output pays the configured public receiving script.
The wallet can be separate from the node supplying templates. There is no
automatic withdrawal or payout threshold; a successful solo block contains its
own coinbase transaction. Node acceptance is not a confirmed, immediately
spendable reward. See [submitblock's result contract](https://bitcoincore.org/en/doc/30.0.0/rpc/mining/submitblock/).

## Network examples

Copy an example to your own configuration, then replace its placeholder paths
and payout address:

| Example | Use |
| --- | --- |
| [examples/mainnet.toml](../examples/mainnet.toml) | Real Bitcoin network; `chain = "main"`. |
| [examples/testnet4.toml](../examples/testnet4.toml) | Public test network; test coins are not mainnet bitcoin. |
| [examples/regtest.toml](../examples/regtest.toml) | Private local development chain with easy proof of work. |

Start a selected configuration explicitly:

```powershell
python -m lottery_miner --config examples/regtest.toml --open
```

Signet and legacy testnet3 are unsupported. The engine rejects unsupported
mandatory template rules instead of attempting to mine a block it does not
understand. There is no Stratum connection, pool account, or ASIC endpoint to
configure in this version.

## CLI reference

```text
python -m lottery_miner [--config FILE] [--data-dir DIR] [--open]
python -m lottery_miner [--config FILE] [--data-dir DIR] --headless
                       [--duration SECONDS] [--max-blocks COUNT]
python -m lottery_miner --version
```

| Flag | Behavior |
| --- | --- |
| `--config FILE` | Load this TOML file; no implicit fallback if it is unreadable. |
| `--data-dir DIR` | Store `forge.sqlite3` here. Defaults to `data` under the current directory. |
| `--open` | Open the dashboard URL in the default browser. Does not start hashing. |
| `--headless` | Start a session immediately without an HTTP server. |
| `--duration SECONDS` | Positive integer runtime limit; headless only. Includes startup time. |
| `--max-blocks COUNT` | Positive integer limit on accepted or demo-solved blocks in the session; headless only. |
| `--version` | Print the application version and exit. |

`--open` and `--headless` cannot be combined. Ctrl+C requests worker shutdown and
closes the audit database. Headless exit status is 0 for a normal stop, 1 for a
mining-session error, and 2 for configuration/startup errors handled by the CLI.

## Dashboard values and durable records

Each press of Start creates a new session. Hash count, accepted/demo count,
rejected count, stale count, solutions found, uptime, best hash, latest sampled
hash, and the chart reset. Hash counts are worker-reported measurements and can
omit an unfinished reporting interval at stop. Hashrate uses a recent window of
approximately five seconds, so short sessions fluctuate.

Candidate height is the height being attempted, not a balance or lifetime
success count. A smaller best hash is a better numeric attempt, but it does not
make the next independent attempt more likely to succeed.

The chart holds the most recent 120 samples in memory for the current session.
Activity events are saved in SQLite; the app retains roughly 5,000 recent events
across modes/chains and reloads the latest 100 for the current mode and chain.
The dashboard can therefore show earlier activity beside freshly reset session
counters. Found-block records and their raw block bytes are stored separately
and are never automatically pruned.

The displayed ten-minute chance uses current measured hashrate `H` and target
`T`, with per-hash success probability `p = (T + 1) / 2^256` and the approximation
`1 - exp(-H * 600 * p)`. The displayed expected interval is `1 / (H * p)`.
These assume the same hashrate and target continue. They do not model changes in
difficulty, outages, stale work, or whether your block wins the network race.
They are not a countdown or a promise of a reward. Values are unavailable in
demo mode and when no live rate or target is available.

Before submitting a proof, the engine saves it in `forge.sqlite3`. Outcomes are
described in [Troubleshooting](TROUBLESHOOTING.md#saved-block-results-and-recovery).
`GET /api/blocks` provides recent record metadata; the export script retrieves
raw bytes by record ID. The miner never automatically resubmits saved blocks.

## Stop and restart behavior

Stop signals all hashing processes and ends the session. A pending RPC network
operation may finish or time out before cleanup completes; the UI can briefly
show `stopping`. Keep the terminal open until shutdown finishes.

RPC failures, invalid templates, and worker failures stop mining and preserve an
error event. The engine does not retry forever against an unavailable node or
continue mining indefinitely from a stale template. Fix the cause, then press
Start again, or rerun a headless command. Restart the entire application if you
changed TOML settings.

Run one application instance per data directory for simple operation. To keep
independent experiments, use separate configuration files, dashboard ports,
Core datadirs where relevant, and `--data-dir` values.

For extension points, see [Extending the application](EXTENDING.md) and
[Architecture](ARCHITECTURE.md). Test setup is in [Testing](TESTING.md).
