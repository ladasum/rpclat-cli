"""Command line entry point for the rpclat probe."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from rpclat import probe


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rpclat",
        description="Measure JSON-RPC latency and block freshness across endpoints.",
    )
    parser.add_argument("endpoints", type=Path, help="file with one endpoint per line")
    parser.add_argument("--samples", type=int, default=5, help="rounds per endpoint (default 5)")
    parser.add_argument("--timeout", type=float, default=probe.DEFAULT_TIMEOUT, help="per-request timeout in seconds")
    parser.add_argument("--method", default=probe.BLOCK_METHOD, help="JSON-RPC method used for each sample")
    parser.add_argument("--db", type=Path, default=None, help="append raw samples to this sqlite database")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    return parser


def main(argv: list[str] | None = None, transport: probe.Transport | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.samples < 1:
        print("rpclat: --samples must be at least 1", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("rpclat: --timeout must be positive", file=sys.stderr)
        return 2
    try:
        endpoints = probe.parse_endpoints(args.endpoints.read_text(encoding="utf-8"))
    except OSError as exc:
        print(f"rpclat: cannot read {args.endpoints}: {exc}", file=sys.stderr)
        return 2
    except probe.EndpointError as exc:
        print(f"rpclat: {exc}", file=sys.stderr)
        return 2
    samples = probe.probe_endpoints(
        endpoints,
        samples=args.samples,
        transport=transport or probe.http_transport,
        timeout=args.timeout,
        method=args.method,
    )
    summaries = probe.summarize(samples)
    if args.json:
        print(json.dumps([dataclasses.asdict(item) for item in summaries], indent=2))
    else:
        print(probe.format_report(summaries))
    if args.db is not None:
        connection = probe.open_store(args.db)
        try:
            run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            probe.save_samples(connection, run_id, samples)
        finally:
            connection.close()
    return 0 if all(item.ok_count for item in summaries) else 1


if __name__ == "__main__":
    raise SystemExit(main())
