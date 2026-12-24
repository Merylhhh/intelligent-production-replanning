"""Mesures HTTP locales, charge puis stress progressif borné."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from time import perf_counter

import httpx


def test_load(services):
    results = []
    with httpx.Client(base_url=services.api, timeout=30, trust_env=False) as client:

        def fetch(i):
            path, expected = [("/orders", 12), ("/machines", 4), ("/molds", 6)][i % 3]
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
            results.append(
                {
                    "workers": workers,
                    "requests": len(samples),
                    "errors": sum(not ok for _, ok in samples),
                    "p95_ms": round(samples[int(0.95 * len(samples))][0] * 1000, 1),
                    "requests_per_second": round(len(samples) / elapsed, 1),
                }
            )
            Path("reports/load.json").write_text(json.dumps(results, indent=2), encoding="utf8")
        assert client.get("/health").json()["status"] == "ok"
        assert all(row["errors"] == 0 and row["p95_ms"] < 10000 for row in results), results


def test_simultaneous_decisions(services):
    """Two operators race on one proposal. Exactly one decision must commit."""
    with httpx.Client(base_url=services.api, timeout=30, trust_env=False) as client:
        proposal = client.post("/schedules/generate", json={"method": "EDD"}).raise_for_status().json()
        gate = Barrier(2, timeout=10)

        def decide(action):
            gate.wait()
            return client.post(f"/schedules/{proposal['id']}/{action}", json={"comment": "QA"})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(decide, ["accept", "reject"]))
        assert sorted(r.status_code for r in responses) == [200, 409]
        current = client.get("/schedules/current")
        (version,) = client.get("/schedules/history").raise_for_status().json()
        if responses[0].is_success:
            assert version["state"] == "ACCEPTED"
            assert current.raise_for_status().json()["id"] == proposal["id"]
        else:
            assert version["state"] == "REJECTED"
            assert current.status_code == 404
