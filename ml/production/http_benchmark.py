"""Measure the live demo API with disposable users and approved seeded releases."""

import argparse
import json
from time import perf_counter_ns
from uuid import uuid4

import httpx

from .benchmark import latency


PROFILE = {"categories": ["comp_tech"], "level": "cruising", "goal": "habit",
           "daily_questions": 3, "feedback": "brief"}


def measure(base_url, samples, warmup):
    results = {name: [] for name in ("recommend", "expose", "submit", "analytics")}
    ids = {name: [] for name in results}
    with httpx.Client(base_url=base_url, timeout=10) as client:
        client.get("/health/db").raise_for_status()
        for index in range(samples + warmup):
            account = client.post("/auth/signup", json={
                "email": f"prediction-bench-{uuid4().hex}@example.com", "password": uuid4().hex,
            }).raise_for_status().json()
            client.headers["Authorization"] = "Bearer " + account["token"]
            client.post("/profile", json=PROFILE).raise_for_status()
            client.patch("/prediction/settings", json={"questions_per_passage": 1}).raise_for_status()

            def request(name, method, path, **kwargs):
                before = perf_counter_ns()
                response = client.request(method, path, **kwargs).raise_for_status()
                elapsed = (perf_counter_ns() - before) / 1_000_000
                if index >= warmup:
                    results[name].append(elapsed)
                    ids[name].append(response.headers["x-request-id"])
                return response.json()

            plan = request("recommend", "GET", "/prediction/next")["quiz"]
            exposure = request("expose", "POST", "/prediction/exposures", json={"plan_token": plan["plan_token"]})
            item, = exposure["quiz"]["questions"]
            payload = {"exposure_id": exposure["exposure_id"], "item_id": item["item_id"],
                       "submission_id": uuid4().hex, "choice_index": 0}
            receipt = request("submit", "POST", "/prediction/submissions", json=payload)
            assert not receipt["is_retry"]
            stats = request("analytics", "GET", "/prediction/analytics")
            assert stats["summary"]["first_attempts"] == stats["summary"]["completed_sessions"] == 1
    return {route: {**latency(results[route]), "request_ids": ids[route]} for route in results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Disposable, seeded integration server")
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--warmup", type=int, default=2)
    args = parser.parse_args()
    if args.samples < 2 or args.warmup < 0:
        parser.error("provide at least two timed samples and a nonnegative warmup")
    print(json.dumps({"samples": args.samples, "warmup": args.warmup, "concurrent_requests": 1,
                      "routes": measure(args.base_url, args.samples, args.warmup)}, indent=2))


if __name__ == "__main__":
    main()
