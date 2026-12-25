"""Export a saved candidate without submitting it or opening the mining app."""

import argparse
from pathlib import Path
import sqlite3
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", type=int, required=True, help="block record ID from the activity log")
    parser.add_argument("--output", type=Path, required=True, help="new hex output file; existing files are refused")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    try:
        database = (args.data_dir / "forge.sqlite3").resolve()
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as connection:
            row = connection.execute("SELECT block_hex FROM blocks WHERE id=?", (args.id,)).fetchone()
        if not row:
            raise ValueError("No block with that record ID")
        with args.output.open("x", encoding="ascii") as handle:
            handle.write(row[0] + "\n")
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"Export failed: {exc}", file=sys.stderr)
        return 1
    print(f"Saved candidate #{args.id} to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
