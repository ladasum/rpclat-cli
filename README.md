# rpclat-cli

A small stdlib-only CLI that measures how fast a JSON-RPC endpoint answers
`eth_blockNumber` and how far behind the chain head it sits.

## Why

Public RPC providers drift: one node is fast but two blocks stale, another is
slow but current. This tool samples both so the numbers can be compared before
switching a webhook sender or indexer to a new endpoint.

## Behaviour

- Endpoint file holds one entry per line: `name url` or a bare `url`.
- Blank lines and `#` comments are skipped; duplicate names are rejected.
- Every sample records latency in milliseconds and the reported block number.
- Summary reports ok/fail counts, p50, p95, max and blocks behind the head.
- The head is the highest block seen in the whole run.
- Failed requests keep their latency but are excluded from p50/p95.
- `--db` appends raw samples to a sqlite file for later analysis.
- Exit code is 1 when any endpoint failed every sample, 2 on bad input.

## Usage

```console
$ rpclat endpoints.txt --samples 5
endpoint          ok fail      p50      p95     block  behind
---------------------------------------------------------------
local                5    0     11.4     18.2   8123456       0
backup               4    1     48.9     91.7   8123454       2
```

```console
$ python -m rpclat.cli endpoints.txt --samples 3 --json
```

## Caveats

- Latency includes TLS setup per request, so keep `--samples` modest.
- Freshness compares endpoints in one run only; it is not a chain-wide truth.
- The probe sends a single method, so it will not catch provider rate limits
  that only apply to heavier calls.

## Tests

```console
$ python -m unittest discover -s tests
```

Source: https://github.com/ladasum/rpclat-cli
