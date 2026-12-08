"""Run a bounded mixture of authenticated requests against a disposable seeded app."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier
from time import perf_counter_ns
from uuid import uuid4

import httpx

from .benchmark import latency
from .http_benchmark import PROFILE


def run(base_url: str, workers: int, cycles: int, warmup: int) -> dict:
    start_wave = Barrier(workers, timeout=30)
    routes = {"recommend": "/prediction/next", "expose": "/prediction/exposures",
              "submit": "/prediction/submissions", "analytics": "/prediction/analytics"}
    with httpx.Client(base_url=base_url, timeout=12, limits=httpx.Limits(max_connections=workers)) as client:
        client.get("/health/db").raise_for_status()
        accounts = []
        for _ in range(workers):
            signed = client.post("/auth/signup", json={
                "email": f"prediction-audit-{uuid4().hex}@example.invalid", "password": uuid4().hex,
            }).raise_for_status()
            headers = {"Authorization": "Bearer " + signed.json()["token"]}
            client.post("/profile", json=PROFILE, headers=headers).raise_for_status()
            client.patch("/prediction/settings", json={"questions_per_passage": 1}, headers=headers).raise_for_status()
            accounts.append(headers)

        def exercise(headers):
            rows = {name: [] for name in routes}

            def request(name, index, **kwargs):
                before = perf_counter_ns()
                response = client.request("POST" if kwargs else "GET", routes[name], headers=headers, **kwargs)
                wall = (perf_counter_ns() - before) / 1_000_000
                timings = {}
                for metric in response.headers["server-timing"].split(","):
                    phase, duration = metric.strip().split(";dur=")
                    timings[phase] = float(duration)
                payload = response.json()
                code = payload.get("detail", {})
                code = code.get("code") if isinstance(code, dict) else None
                if index >= warmup:
                    rows[name].append({"client_ms": wall, "status": response.status_code, "code": code, **timings})
                if name == "expose" and response.status_code == 409 and code in {"plan_changed", "plan_expired"}:
                    return None
                if response.status_code != 200:
                    raise RuntimeError(f"{name} returned HTTP {response.status_code} ({code})")
                return payload

            start_wave.wait()
            for index in range(cycles + warmup):
                for _ in range(5):
                    plan = request("recommend", index)["quiz"]
                    exposure = request("expose", index, json={"plan_token": plan["plan_token"]})
                    if exposure is not None:
                        break
                else:
                    raise RuntimeError("recommendation repeatedly changed before confirmation")
                item, = exposure["quiz"]["questions"]
                receipt = request("submit", index, json={"exposure_id": exposure["exposure_id"],
                                  "item_id": item["item_id"], "submission_id": uuid4().hex, "choice_index": 0})
                report = request("analytics", index)["summary"]
                assert not receipt["is_retry"] and report["first_attempts"] == report["completed_sessions"] == index + 1
            return rows

        start = perf_counter_ns()
        with ThreadPoolExecutor(max_workers=workers) as executor:
            by_worker = list(executor.map(exercise, accounts))
        elapsed = (perf_counter_ns() - start) / 1_000_000_000

    summary = {}
    for name in routes:
        records = [record for result in by_worker for record in result[name]]
        summary[name] = {phase: {k: v for k, v in latency([row[phase] for row in records]).items() if k != "samples_ms"}
                         for phase in ("client_ms", "server", "auth", "store")}
        summary[name]["samples"] = records
    return {"workers": workers, "cycles_per_worker": cycles, "warmup_cycles": warmup,
            "completed_sessions": workers * cycles,
            "replan_conflicts": sum(row["status"] == 409 for row in summary["expose"]["samples"]),
            "elapsed_including_warmup_s": elapsed, "routes": summary}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Disposable, seeded integration server")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--cycles", type=int, default=7)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--catalog-size", type=int, default=10,
                        help="Number of distinct published passages in the disposable test catalog")
    args = parser.parse_args()
    if not 1 <= args.workers <= 20 or args.cycles < 2 or args.warmup < 0 or args.cycles + args.warmup > args.catalog_size:
        parser.error("use 1–20 workers and keep total cycles within the published test catalog")
    print(json.dumps(run(args.base_url, args.workers, args.cycles, args.warmup), indent=2))


if __name__ == "__main__":
    main()
