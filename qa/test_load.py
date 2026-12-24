"""Mesures HTTP locales, charge puis stress progressif borné."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

import httpx


def test_load(services):
    results = []
    with httpx.Client(base_url=services.api, timeout=30, trust_env=False) as client:
        def fetch(i):
            path, expected = [("/orders",12),("/machines",4),("/molds",6)][i % 3]
            start = perf_counter()
            try:
                response = client.get(path)
                ok = response.status_code == 200 and len(response.json()) == expected
            except (httpx.HTTPError, ValueError):
                ok = False
            return perf_counter() - start, ok

        for workers in (1, 4, 8, 16, 32):
            start = perf_counter()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                samples = sorted(pool.map(fetch, range(max(24, workers * 4))))
            elapsed = perf_counter() - start
            results.append(dict(workers=workers, requests=len(samples),
                errors=sum(not ok for _, ok in samples),
                p95_ms=round(samples[int(0.95 * len(samples))][0]*1000,1),
                requests_per_second=round(len(samples)/elapsed,1)))
            Path("reports/load.json").write_text(json.dumps(results,indent=2), encoding="utf8")
        assert client.get("/health").json()["status"] == "ok"
        assert all(row["errors"] == 0 and row["p95_ms"] < 10000 for row in results), results
