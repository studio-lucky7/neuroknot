"""Measure the in-process service entry point on a small synthetic catalog."""
import json
import platform
from pathlib import Path
from time import perf_counter_ns
from tracemalloc import get_traced_memory, start, stop

import numpy as np

from neuroknot_ml.service_workflow import PredictionService

from .run_benchmark import BASE, OUT
from .world import World

REPETITIONS = 250
CLOCK = dict(occurred_at="2026-11-10T00:00:00Z", applied_at="2026-11-10T00:00:00Z")


def command_times(operation):
    elapsed = []
    for _ in range(REPETITIONS):
        before = perf_counter_ns()
        operation()
        elapsed.append((perf_counter_ns() - before) / 1000)
    return {"median_us": float(np.median(elapsed)), "p95_us": float(np.quantile(elapsed, .95))}


def build_service(world, n):
    service = PredictionService(onboarding_levels={"u": "cruising"})
    service.set_question_count("u", n)
    for passage in world.passages:
        service.register_quiz(
            {"passage_id": passage.passage_id, "quiz": {"difficulty_hint": 2, "questions": [
                dict(skill=q.skill, stem="Synthetic stem", options=["one", "two", "three", "four"], answer_index=0)
                for q in passage.questions
            ]}}, quiz_version="bench-v1", passage_body="Synthetic passage for timing",
        )
    for session in range(6 // n):
        quiz = service.recommend("u")["quiz"]
        exposure_id = f"x{session}"
        public = service.confirm_exposure(
            "u", exposure_id=exposure_id, passage_id=quiz["passage_id"], quiz_version=quiz["quiz_version"], **CLOCK,
        )["quiz"]
        for slot, item in enumerate(public["questions"]):
            service.submit_answer("u", exposure_id=exposure_id, item_id=item["item_id"],
                                  submission_id=f"a{session}-{slot}", choice_index=slot % 2, **CLOCK)
        service.complete_learning("u", exposure_id=exposure_id, **CLOCK)
    return service


def run(path: Path):
    world = World(1301, "noisy_testlet")
    rows = []
    for n in (1, 2, 3):
        service = build_service(world, n)
        service.recommend("u")
        plain = command_times(lambda: service.recommend("u"))
        diagnostic = command_times(lambda: service.recommend("u", diagnostics=True))
        start()
        service.recommend("u")
        _, peak = get_traced_memory()
        stop()
        payload = service.checkpoint()
        rows.append(dict(question_count=n, available_passages=len(world.passages) - 6 // n,
                         recommend=plain, recommend_diagnostics=diagnostic, traced_peak_bytes=peak,
                         checkpoint_compact_utf8_bytes=len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode())))
    result = dict(base_commit=BASE, seed=1301, repeated_reads=REPETITIONS, valid_answers=6,
                  platform=platform.platform(), python=platform.python_version(),
                  command="python -m finalization.profile_service", results=rows)
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    run(OUT / "service_profile.json")
