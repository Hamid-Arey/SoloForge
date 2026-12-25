# Solo Forge

A local Bitcoin **solo CPU mining application** with a browser dashboard, real SHA-256 proof of work, Bitcoin Core RPC integration, a demo lab, saved block candidates, and a simple place to add your own miner visuals. Written in Python and vanilla JavaScript. No Python packages, npm install, accounts, API keys, or build step are required.

## Start here

Install **Python 3.11 or newer**. In this folder, run:

```powershell
python -m lottery_miner --open
```

On Windows you can also double-click **Start-Solo-Forge.cmd**. The dashboard opens at **http://127.0.0.1:8787**. Click **Start mining** to begin; click **Stop** to stop the workers. The app starts in **DEMO LAB / NO REAL BTC** unless you supply a configuration file. Closing the browser leaves the app running; Ctrl+C in its terminal exits and stops the workers.

Demo mode performs genuine double-SHA-256 calculations on artificial block candidates. Its deliberately easy difficulty helps you see solutions. It does **not** earn or submit bitcoin.

## How the lottery actually works

Bitcoin miners continuously try block headers until a double-SHA-256 hash is at or below the network target. Each hash has the same independent chance. Solo Forge randomizes the starting nonce, walks the nonce space, and gives each worker a unique coinbase extranonce. Random guesses and sequential nonce traversal have the same probability per hash.

The Bitcoin network targets one **block roughly every ten minutes on average**. There is no guaranteed ten-minute schedule, new-coin drop, or reserved attempt for each miner. You can win at any time while hashing. When another miner extends the chain, you need a new job. This app checks the node's best block about once per second and refreshes transaction templates periodically.

CPU mining can attempt valid mainnet blocks, but its chance of earning a reward is extremely small against specialized ASIC hardware. This is a learning and extensibility project, with no promised income or profitability. It has no Stratum/pool or ASIC interface yet.

## Mine through your own Bitcoin Core node

1. Install [Bitcoin Core from the official site](https://bitcoincore.org/en/download/), verify its download, and run your own node with `server=1` in its `bitcoin.conf`. Keep RPC local. Mainnet and testnet4 require a synced node; regtest is a private development network.
2. Get a receiving address from a wallet **you control**, on the correct network. The miner only needs the public address. Do not enter a seed phrase or private key anywhere in this app.
3. Copy the relevant example to the workspace root:

   ```powershell
   Copy-Item examples/mainnet.toml bitcoin-miner.toml
   ```

4. Edit `bitcoin-miner.toml`: replace `rpc_cookie` with your running node's actual `.cookie` path and `payout_address` with your own receiving address. The sample path is a placeholder. Core data locations vary by installation and custom `-datadir` settings.
5. Run `python -m lottery_miner --open`. Confirm that the dashboard says **BITCOIN MAINNET / LIVE** and shows your intended payout address, then start the session.

You can instead pass an explicit file with `--config bitcoin-miner.toml`. Use [regtest.toml](examples/regtest.toml) or [testnet4.toml](examples/testnet4.toml) for test networks. Changing modes or workers requires restarting the application. Configuration and RPC errors stop mining; correct the problem and click Start again.

A solved candidate includes the node's transaction set and pays the template's permitted coinbase value to your configured address. `submitblock` acceptance by your node is **not** a confirmed payout. Blocks can become stale or be reorganized; coinbase outputs require 100-block maturity before spending. This app does not track balances, mature rewards, or confirmations.

## Test it

```powershell
python -m unittest discover -s tests -v
python -m lottery_miner --config examples/demo.toml --headless --duration 5
```

Tests cover known Bitcoin hash vectors, block and witness assembly, target arithmetic, real CPU worker processes, simulated node submissions, failures, storage, local HTTP controls and credential handling. Three additional tests run an isolated **real Bitcoin Core regtest node** when `BITCOIND` points to an installed executable:

```powershell
$env:BITCOIND = 'C:\path\to\bitcoind.exe'
python -m unittest discover -s tests -p test_regtest.py -v
```

The development environment had no Bitcoin Core binary and blocked its download, so those three real-node tests were **skipped**, not counted as passing consensus checks. Mainnet mining was not run. See [TESTING.md](docs/TESTING.md) for exact validation scope and optional browser checks.

## Make it yours

Edit [lottery_miner/static/visualization.js](lottery_miner/static/visualization.js) to add your miner sprite, scene or other visual. Its `update(status)` function already receives live measured data every second. Other extensions can listen for `window`'s `miner:status` event. You do not need to change hashing or block submission to build your visual.

Documentation:

| Guide | What it covers |
| --- | --- |
| [Configuration](docs/CONFIGURATION.md) | Every setting, authentication and node setup |
| [Architecture](docs/ARCHITECTURE.md) | Data flow, modules, block assembly and lifecycle |
| [Extending](docs/EXTENDING.md) | Visuals, API, event schema and future backends |
| [Testing](docs/TESTING.md) | Offline tests, real regtest and browser verification |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Startup errors, RPC, stale blocks and candidate recovery |

## Commands and saved data

```powershell
python -m lottery_miner --help
python -m lottery_miner --config examples/demo.toml --headless --duration 30
python -m lottery_miner --config bitcoin-miner.toml --headless --max-blocks 1
```

The last command keeps trying until a block is accepted; on mainnet that may never happen during your lifetime. Use regtest to exercise that workflow quickly.

Session counters reset on every Start. `data/forge.sqlite3` persists recent events and **all** found candidates, including their raw block hex, mode, chain and submission outcome. `--data-dir` changes that directory. Only run one app per data directory; avoid running multiple copies against the same node. Back up the data directory while the app is stopped. The miner never stores wallet private keys or RPC passwords in its database.

Export a candidate for inspection or manual recovery:

```powershell
python scripts/export_block.py --id 1 --output candidate.hex --data-dir data
```

Exports never resubmit automatically. Review the chain, hash and current tip before deciding what to do with an ambiguous submission. The event log is bounded; candidate records are retained until you remove or archive the database yourself.

## Protocol references

The implementation follows the node's [getblocktemplate](https://bitcoincore.org/en/doc/30.0.0/rpc/mining/getblocktemplate/) and [submitblock](https://bitcoincore.org/en/doc/30.0.0/rpc/mining/submitblock/) interface, [BIP34 coinbase heights](https://github.com/bitcoin/bips/blob/master/bip-0034.mediawiki), [BIP141 witness commitments](https://github.com/bitcoin/bips/blob/master/bip-0141.mediawiki), and [BIP145 template rules](https://github.com/bitcoin/bips/blob/master/bip-0145.mediawiki). Bitcoin Core remains the consensus authority. Unknown mandatory template rules and signet signing requirements cause an explicit failure.
