"""Probe JSON-RPC endpoints for latency and block freshness."""

from __future__ import annotations

import json
import math
import sqlite3
import statistics
import time
import urllib.request
from dataclasses import dataclass
from typing import Callable, Sequence

BLOCK_METHOD = "eth_blockNumber"
DEFAULT_TIMEOUT = 2.0
Transport = Callable[[str, bytes, float], bytes]


class EndpointError(ValueError):
    """Raised when an endpoint file line cannot be parsed."""


@dataclass(frozen=True)
class Endpoint:
    name: str
    url: str


@dataclass
class Sample:
    endpoint: str
    ok: bool
    latency_ms: float
    block: int | None = None
    error: str = ""


@dataclass
class Summary:
    endpoint: str
    ok_count: int
    fail_count: int
    min_ms: float
    median_ms: float
    p95_ms: float
    max_ms: float
    block: int | None
    freshness: int | None


def parse_endpoints(text: str) -> list[Endpoint]:
    endpoints: list[Endpoint] = []
    seen: set[str] = set()
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) == 1:
            name = url = parts[0]
        elif len(parts) == 2:
            name, url = parts
        else:
            raise EndpointError(f"line {number}: expected 'name url' or 'url'")
        if not url.startswith(("http://", "https://")):
            raise EndpointError(f"line {number}: url must start with http:// or https://")
        if name in seen:
            raise EndpointError(f"line {number}: duplicate name {name!r}")
        seen.add(name)
        endpoints.append(Endpoint(name=name, url=url))
    if not endpoints:
        raise EndpointError("endpoint file is empty")
    return endpoints


def build_request(method: str, params: Sequence[object], request_id: int) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": list(params)}


def http_transport(url: str, payload: bytes, timeout: float) -> bytes:
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def decode_block(result: object) -> int | None:
    if not isinstance(result, str) or not result.startswith("0x"):
        return None
    try:
        return int(result, 16)
    except ValueError:
        return None


def probe_once(endpoint: Endpoint, transport: Transport, timeout: float, request_id: int, method: str = BLOCK_METHOD) -> Sample:
    payload = json.dumps(build_request(method, [], request_id)).encode("utf-8")
    started = time.perf_counter()
    try:
        body = transport(endpoint.url, payload, timeout)
    except Exception as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        return Sample(endpoint.name, False, elapsed, error=str(exc)[:120])
    elapsed = (time.perf_counter() - started) * 1000.0
    try:
        document = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return Sample(endpoint.name, False, elapsed, error=f"invalid json: {exc}"[:120])
    if document.get("error") is not None:
        return Sample(endpoint.name, False, elapsed, error=str(document["error"])[:120])
    block = decode_block(document.get("result"))
    if block is None:
        return Sample(endpoint.name, False, elapsed, error="missing block number")
    return Sample(endpoint.name, True, elapsed, block=block)


def probe_endpoints(endpoints: Sequence[Endpoint], samples: int, transport: Transport, timeout: float, method: str = BLOCK_METHOD) -> list[Sample]:
    collected: list[Sample] = []
    request_id = 0
    for _ in range(samples):
        for endpoint in endpoints:
            request_id += 1
            collected.append(probe_once(endpoint, transport, timeout, request_id, method))
    return collected


def percentile(values: Sequence[float], fraction: float) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


def summarize(samples: Sequence[Sample]) -> list[Summary]:
    grouped: dict[str, list[Sample]] = {}
    for sample in samples:
        grouped.setdefault(sample.endpoint, []).append(sample)
    known = [sample.block for sample in samples if sample.ok and sample.block is not None]
    head = max(known) if known else None
    summaries: list[Summary] = []
    for endpoint, group in grouped.items():
        good = [sample for sample in group if sample.ok]
        latencies = [sample.latency_ms for sample in good]
        blocks = [sample.block for sample in good if sample.block is not None]
        endpoint_block = max(blocks) if blocks else None
        freshness = head - endpoint_block if head is not None and endpoint_block is not None else None
        summaries.append(
            Summary(
                endpoint=endpoint,
                ok_count=len(good),
                fail_count=len(group) - len(good),
                min_ms=min(latencies) if latencies else 0.0,
                median_ms=statistics.median(latencies) if latencies else 0.0,
                p95_ms=percentile(latencies, 0.95) if latencies else 0.0,
                max_ms=max(latencies) if latencies else 0.0,
                block=endpoint_block,
                freshness=freshness,
            )
        )
    return summaries


def format_report(summaries: Sequence[Summary]) -> str:
    header = f"{'endpoint':<18}{'ok':>4}{'fail':>5}{'p50':>9}{'p95':>9}{'block':>10}{'behind':>8}"
    lines = [header, "-" * len(header)]
    for item in summaries:
        block = "-" if item.block is None else str(item.block)
        behind = "-" if item.freshness is None else str(item.freshness)
        lines.append(
            f"{item.endpoint:<18}{item.ok_count:>4}{item.fail_count:>5}"
            f"{item.median_ms:>9.1f}{item.p95_ms:>9.1f}{block:>10}{behind:>8}"
        )
    return "\n".join(lines)


SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    ok INTEGER NOT NULL,
    latency_ms REAL NOT NULL,
    block INTEGER,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS samples_endpoint ON samples (endpoint, run_id);
"""


def open_store(path: object) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.executescript(SCHEMA)
    return connection


def save_samples(connection: sqlite3.Connection, run_id: str, samples: Sequence[Sample]) -> int:
    rows = [(run_id, item.endpoint, int(item.ok), item.latency_ms, item.block, item.error) for item in samples]
    connection.executemany(
        "INSERT INTO samples (run_id, endpoint, ok, latency_ms, block, error) VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    connection.commit()
    return len(rows)
