"""Run with python -m portalscout ALIAS ... or --input FILE."""

import argparse
import asyncio
from collections import Counter
from contextlib import ExitStack, aclosing
from itertools import chain
import json
import math
import os
from pathlib import Path
import sys

from .browser import Options, scan
from .core import normalize_candidate, source_url


def positive_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("Use a finite number greater than zero")
    return number


def nonnegative_number(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError(
            "Use a finite number greater than or equal to zero"
        )
    return number


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="Check supplied AWS SSO start URL candidates and report organization evidence."
    )
    result.add_argument(
        "names", nargs="*", help="Exact alias candidates, AWS hostnames, or start URLs"
    )
    result.add_argument(
        "--input",
        type=Path,
        help="UTF-8 file with one candidate per line, or - for stdin",
    )
    result.add_argument(
        "--output",
        type=Path,
        help="Create a JSON Lines report, otherwise write to stdout",
    )
    result.add_argument(
        "--timeout",
        type=positive_number,
        default=30,
        help="Seconds per candidate (default 30)",
    )
    result.add_argument(
        "--delay",
        type=nonnegative_number,
        default=2,
        help="Seconds between candidates for each worker (default 2)",
    )
    result.add_argument(
        "--workers",
        "--threads",
        type=int,
        default=1,
        help="Maximum concurrent checks (default 1)",
    )
    result.add_argument(
        "--trace-dir",
        type=Path,
        help="Save a diagnostic trace with a Zendriver build that supports Playwright traces",
    )
    result.add_argument(
        "--cdp", help="Connect to existing Chrome, e.g. http://127.0.0.1:9222"
    )
    result.add_argument(
        "--proxy",
        default=os.environ.get("PORTALSCOUT_PROXY"),
        help="Browser proxy URL, or PORTALSCOUT_PROXY environment variable",
    )
    result.add_argument(
        "--keep-open",
        action="store_true",
        help="Keep created tabs open in an attached --cdp browser",
    )
    return result


def prepare(values):
    candidates, rejected, seen = [], [], set()
    for value in values:
        value = value.lstrip("\ufeff").strip()
        if not value or value.startswith("#"):
            continue
        candidate = (
            source_url(value)
            if "://" in value
            else value.rsplit("@", 1)[-1].split("?", 1)[0].split("#", 1)[0]
        )
        try:
            url = normalize_candidate(value)
        except ValueError as error:
            rejected.append(
                {
                    "candidate": candidate,
                    "status": "invalid_input",
                    "reason": str(error),
                }
            )
            continue
        if url not in seen:
            seen.add(url)
            candidates.append((candidate, url))
    return candidates, rejected


async def write_results(candidates, options, emit, scanner=scan):
    async with aclosing(scanner(candidates, options)) as rows:
        async for row in rows:
            emit(row)


def main(argv=None) -> int:
    arguments = parser()
    args = arguments.parse_args(argv)
    if args.keep_open and not args.cdp:
        arguments.error(
            "--keep-open requires --cdp so the existing browser can be left running"
        )
    try:
        options = Options(
            timeout=args.timeout,
            delay=args.delay,
            cdp=args.cdp,
            keep_open=args.keep_open,
            trace_dir=args.trace_dir,
            proxy=args.proxy,
            workers=args.workers,
        )
        with ExitStack() as inputs:
            lines = ()
            if args.input:
                lines = (
                    sys.stdin
                    if str(args.input) == "-"
                    else inputs.enter_context(args.input.open(encoding="utf-8-sig"))
                )
            candidates, rejected = prepare(
                chain(
                    args.names, (value for line in lines for value in line.splitlines())
                )
            )
    except (OSError, ValueError) as error:
        arguments.error(str(error))
    if not candidates and not rejected:
        arguments.error("Supply at least one candidate or --input file")
    counts = Counter()
    with ExitStack() as stack:
        try:
            output = (
                stack.enter_context(
                    args.output.open("x", encoding="utf-8", errors="backslashreplace")
                )
                if args.output
                else sys.stdout
            )
        except OSError as error:
            arguments.error(str(error))

        def emit(row):
            output.write(json.dumps(row, ensure_ascii=output is sys.stdout) + "\n")
            output.flush()
            counts[row["status"]] += 1

        try:
            for row in rejected:
                emit(row)
            if candidates:
                asyncio.run(write_results(candidates, options, emit))
        except KeyboardInterrupt:
            print(
                "Interrupted. Report records already written have been preserved.",
                file=sys.stderr,
            )
            return 130
        except Exception as error:
            print(
                f"Could not complete the scan ({type(error).__name__}): {error}",
                file=sys.stderr,
            )
            return 2
    if counts:
        print(
            " ".join(f"{key}={value}" for key, value in sorted(counts.items())),
            file=sys.stderr,
        )
    return 1 if counts["error"] or counts["invalid_input"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
