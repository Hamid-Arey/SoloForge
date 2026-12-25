"""Run with python -m lottery_miner. Importing this module never starts mining."""

from __future__ import annotations

import argparse
import multiprocessing
from pathlib import Path
import sys
import time
import webbrowser

from . import __version__
from .config import load_settings
from .engine import MinerEngine
from .server import make_server
from .store import Store


def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Solo Forge — extensible CPU Bitcoin solo miner")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", type=Path, help="flat TOML configuration (default: bitcoin-miner.toml if present)")
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="audit database directory")
    parser.add_argument("--open", action="store_true", help="open the local dashboard in your browser")
    parser.add_argument("--headless", action="store_true", help="start hashing immediately without the web server")
    parser.add_argument("--duration", type=positive_int, help="headless runtime limit in seconds")
    parser.add_argument("--max-blocks", type=positive_int, help="headless stop after this many accepted/demo blocks")
    args = parser.parse_args(argv)
    if (args.duration or args.max_blocks) and not args.headless:
        parser.error("--duration and --max-blocks require --headless")
    if args.open and args.headless:
        parser.error("--open cannot be combined with --headless")
    config = args.config
    if config is None and Path("bitcoin-miner.toml").is_file():
        config = Path("bitcoin-miner.toml")
    try:
        settings = load_settings(config)
        store = Store(args.data_dir / "forge.sqlite3")
    except (ValueError, OSError) as exc:
        print(f"Cannot start Solo Forge: {exc}", file=sys.stderr)
        return 2
    engine = MinerEngine(settings, store, max_blocks=args.max_blocks)
    server = None
    code = 0
    try:
        if args.headless:
            label = "DEMO — no real bitcoin" if settings.mode == "demo" else settings.chain
            print(f"Solo Forge {__version__} | {label} | {settings.workers} worker(s)", flush=True)
            engine.start()
            deadline = time.monotonic() + args.duration if args.duration else None
            report_at = 0
            while True:
                status = engine.snapshot()
                if not status["running"]:
                    code = 1 if status["state"] == "error" else 0
                    break
                now = time.monotonic()
                if deadline and now >= deadline:
                    engine.stop()
                    deadline = None
                if now >= report_at:
                    print(f"{status['state']} | {status['hashrate']:,.0f} H/s | "
                          f"{status['total_hashes']:,} hashes | {status['accepted_blocks']} accepted/demo", flush=True)
                    report_at = now + 5
                time.sleep(0.1)
            if status["last_error"]:
                print(status["last_error"], file=sys.stderr)
            print(f"Stopped: {status['total_hashes']:,} hashes, {status['accepted_blocks']} accepted/demo, "
                  f"{status['rejected_blocks']} rejected, {status['stale_blocks']} stale.", flush=True)
        else:
            server = make_server(settings, engine, store)
            url = f"http://127.0.0.1:{server.server_address[1]}"
            print(f"Solo Forge {__version__}: {url}\nMode: {settings.mode} / {engine.chain}. "
                  "Use Start in the dashboard. Ctrl+C exits.", flush=True)
            if args.open:
                webbrowser.open(url)
            server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("\nStopping Solo Forge…", flush=True)
    except (OSError, ValueError) as exc:
        print(f"Solo Forge: {exc}", file=sys.stderr)
        code = 2
    finally:
        if server:
            server.server_close()
        engine.close()
        store.close()
    return code


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
