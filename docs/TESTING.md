# Validation and test guide

## Requirements and the default suite

Python 3.11+ is the only requirement for the application and its standard tests. From the repository root:

```powershell
python -m unittest discover -s tests -v
```

The suite includes real subprocess workers and binds temporary loopback ports. It does not mine on mainnet, attach to your wallet, or depend on a public pool. Typical runtime without Core is under 15 seconds on the development machine. CPU tests are short and bounded.

| Test file | Scope |
| --- | --- |
| `test_bitcoin.py` | Known genesis hash, endian behavior, compact targets, merkle trees, minimal BIP34 height encodings, unchanged transactions, txid/wtxid checks, witness commitment, required rules, size/weight/sigops and bounds |
| `test_config.py` | Defaults, TOML, types/ranges, credential-free public configuration and rejected nonlocal URLs |
| `test_rpc.py` | Actual local HTTP server, Basic auth, cookie rotation, Core JSON errors, malformed/mismatched responses, redaction, proxy bypass and refused redirects |
| `test_worker_engine.py` | SHA-256 batches/nonce wrap, two real CPU processes, simulated node acceptance/rejection, stale demo work, cancellation, missing payout/wrong chain, worker crashes/restarts, probability arithmetic and saved timeout candidates |
| `test_store_server.py` | Database reopen/recovery, static assets, safe public state, token/Origin/Host checks and request validation |
| `test_regtest.py` | Optional real-Core consensus acceptance and witness-spend integration |

The simulated node validates hash/header/merkle behavior for coinbase-only blocks. It is **not** a Bitcoin consensus implementation. Passing its tests cannot establish acceptance by real Bitcoin Core.

## Real Bitcoin Core integration

Install and verify Bitcoin Core yourself. Point `BITCOIND` at its existing absolute executable path (or put `bitcoind` on PATH):

```powershell
$env:BITCOIND = 'C:\path\to\bitcoind.exe'
python -m unittest discover -s tests -p test_regtest.py -v
```

On macOS/Linux:

```sh
BITCOIND=/absolute/path/to/bitcoind python3 -m unittest discover -s tests -p test_regtest.py -v
```

The tests create their own temporary datadir, random RPC port, cookie and wallet. They disable listening, peer connections and discovery, and always stop their own node. They never connect to a node from your application configuration. Nothing is downloaded by the test. Use a build with wallet support for the witness-spend test.

The three tests:

1. Assemble and solve a candidate using this app, run Core's proposal checks, submit it, and inspect its header, coinbase height, witness reserve and payout.
2. Run the actual multiprocessing engine until one regtest block is accepted, then verify Core height and the durable record.
3. Mature temporary regtest coinbase funds, create a real witness spend, include its unchanged bytes and fees in a candidate, then validate and submit it.

Without an executable, these tests explicitly report **skipped**. If `BITCOIND` is set incorrectly or Core cannot start, they fail with a diagnostic rather than quietly claiming integration coverage. No supported Core-version compatibility range has yet been established by execution in this environment. The transport uses the documented getblocktemplate/submitblock interface; run these tests against the version you plan to operate.

## Bounded application smoke test

```powershell
python -m lottery_miner --config examples/demo.toml --headless --duration 5 --data-dir test-results/smoke-data
```

Expect a demo banner, real reported hashes, and a clean stop. Finding a solution during any fixed five-second run is probabilistic and is not a pass requirement. `--max-blocks 1` is useful with an easy regtest node; it is not a sensible bounded test on mainnet.

To inspect durable candidates:

```powershell
python scripts/export_block.py --id 1 --output test-results/candidate.hex --data-dir test-results/smoke-data
```

Choose a record ID that exists. Exports refuse to overwrite an existing output file. Neither this command nor the tests resubmits old candidates.

## Browser smoke test

The optional browser test requires Node.js 22+ and an installed Chrome/Chromium/Edge executable. It has no npm dependencies:

```powershell
node scripts/ui-smoke.mjs
```

If necessary, set `CHROME_PATH` to your browser executable and `PYTHON` to your Python command/path. The script launches its own isolated demo configuration on a dynamically chosen local port, uses a disposable browser profile, verifies that loading the app does not start mining, clicks Start, waits for measured work, checks Stop, checks console/CSP errors and desktop/mobile horizontal overflow, then saves screenshots under `test-results/`.

The local test browser uses `--no-sandbox` and an in-process GPU to run inside restricted Windows test environments. It only visits its disposable localhost test server. These flags belong to the automated test process, not to your normal browser or application launch. Test processes are cleaned up on exit; the test calls Stop before terminating the app. The script leaves screenshots and audit data for review.

## Recorded development results

Development machine: Windows, Python **3.14.7**, Node **24.21.0**, installed Chrome. Python source targets 3.11+, but only 3.14 was executed here.

- Standard suite: **55 tests discovered, 52 passed, 3 skipped**.
- Skipped tests: all three real-Core tests, because `bitcoind` was not installed. An attempted official binary download was blocked by the execution environment.
- Five-second demo CLI smoke: completed cleanly, reported **1,641,125 hashes and 2 artificial solutions** in that run. Counts vary with load and chance.
- Chromium smoke: Start to measured work to Stop passed; no console/CSP errors or desktop/mobile horizontal overflow.
- Dashboard JavaScript and test script syntax checks passed.
- Mainnet mining and real-node consensus acceptance were **not** executed here.

Desktop and mobile screenshots from the browser test are in `test-results/dashboard-desktop.png` and `test-results/dashboard-mobile.png`. Test artifacts are ignored by version control. Rerun the checks after changes; recorded counts describe the development run, not a permanent guarantee.
