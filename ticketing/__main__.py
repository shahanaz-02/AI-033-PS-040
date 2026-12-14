"""CLI entrypoint: run a command file against the PS-040 ticketing back-end."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from ticketing.command_runner import TicketingSystem


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ticketing",
        description="PS-040 Cinema & Event Ticketing Command-File Runner",
    )
    parser.add_argument(
        "command_file",
        type=Path,
        help="Path to the command file to execute",
    )
    args = parser.parse_args(argv)

    if not args.command_file.exists():
        print(f"Error: command file not found: {args.command_file}", file=sys.stderr)
        return 1

    lines = args.command_file.read_text(encoding="utf-8").splitlines()
    system = TicketingSystem()
    result = system.execute_lines(lines)

    for line in result.outputs:
        print(line)

    print(
        f"\nSUMMARY: commands={result.total_commands} succeeded={result.succeeded} "
        f"rejected={result.rejected} bookings={result.bookings_confirmed} "
        f"cancellations={result.cancellations} expired_holds={result.expired_holds}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
