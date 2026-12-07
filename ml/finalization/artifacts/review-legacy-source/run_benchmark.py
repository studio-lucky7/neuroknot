"""Run frozen splits and save per-seed inputs, metrics, paired results and decisions."""
import argparse
import json
import platform
import subprocess
import sys
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import t

from .benchmark import CHECKPOINTS, POLICIES, evaluate, run_loop
from .models import MODELS, model_for
from .world import HELDOUT, PASSAGES, ROUNDS, SCENARIOS, USERS, World

SPLITS = {"explore": (1301, 1303, 1307), "validate": (1409, 1423, 1427, 1429, 1433),
          "test": (1601, 1607, 1609, 1613, 1619, 1621, 1627)}
REFERENCE = {"model": "v1", "policy": "combined"}
PRIMARY = {"model": "common_brier", "policy": "policy_loss"}
BASE = "6a31201bd2f139085b787a0dd0b62ed7f66d70b3"
SOURCE = Path(__file__).resolve().parent
OUT = SOURCE / "artifacts" / "benchmark"


def interval(values):
    vector = np.asarray(values)
    n = len(vector)
    mean = float(vector.mean())
    sd = float(vector.std(ddof=1))
    half = float(t.ppf(.975, n - 1) * sd / np.sqrt(n))
    return dict(n=n, mean=mean, sd=sd, ci_low=mean - half, ci_high=mean + half)


def paired(frame):
    group_ids = ["axis", "scenario", "question_count", "checkpoint"]
    metrics = list(frame.select_dtypes(include="number").columns.difference(["seed", "question_count"]))
    rows = []
    for keys, group in frame.groupby(group_ids):
        axis = keys[0]
        if axis not in REFERENCE:
            continue
        reference = group[group.candidate == REFERENCE[axis]].set_index("seed")
        if reference.empty:
            continue
        context = dict(zip(group_ids, keys, strict=True))
        for candidate, entries in group.groupby("candidate"):
            seed_values = entries.set_index("seed")[metrics]
            diff = seed_values - reference.loc[seed_values.index, metrics]
            for metric in metrics:
                values = seed_values[metric].dropna()
                deltas = diff[metric].dropna()
                if len(values) >= 2 and len(deltas) >= 2:
                    rows.append(dict(context, candidate=candidate, metric=metric, **interval(values),
                                     **{f"delta_{k}": v for k, v in interval(deltas).items()}))
    return pd.DataFrame(rows)


def comparison_axes(frame, axis):
    rows = frame[(frame.axis == axis) & (frame.checkpoint == "answers_18")]
    if axis == "policy":
        rows = rows[rows.question_count < 3]
    return rows.groupby(["candidate", "seed"])[["common_brier", "theta_skill_rmse", "policy_loss"]].mean()


def ranks(frame, axis):
    data = comparison_axes(frame, axis)
    primary = PRIMARY[axis]
    return data.groupby("candidate")[primary].mean().sort_values(kind="stable").to_dict()


def explore_choices(frame):
    chosen = {}
    for axis, reference in REFERENCE.items():
        ranking = ranks(frame, axis)
        alternate = next(iter(ranking))
        chosen[axis] = alternate if ranking[alternate] < ranking[reference] else reference
    return chosen


def check_gate(frame, candidates):
    gates = {}
    for axis, candidate in candidates.items():
        ref = REFERENCE[axis]
        if candidate == ref:
            gates[axis] = dict(candidate=candidate, passed=False)
            continue
        seed_values = comparison_axes(frame, axis)
        differences = seed_values.loc[candidate] - seed_values.loc[ref]
        primary = interval(differences[PRIMARY[axis]])
        guard_metric = "theta_skill_rmse" if axis == "model" else "common_brier"
        guard = float(differences[guard_metric].mean())
        passed = primary["ci_high"] < 0 and primary["mean"] <= (-.002 if axis == "model" else -.005)
        passed = passed and guard <= (.02 if axis == "model" else .005)
        gates[axis] = dict(candidate=candidate, passed=passed, primary=primary, guard_metric=guard_metric,
                           guard_delta=guard, deltas={metric: interval(values) for metric, values in differences.items()})
    return gates


def write_report(out, split, frozen):
    manifest = dict(
        split=split, seeds=SPLITS[split], scenarios=SCENARIOS,
        users=USERS, passages=PASSAGES, max_sessions=ROUNDS, heldout_items=HELDOUT,
        question_counts=(1, 2, 3), checkpoints=CHECKPOINTS, candidates=frozen,
        environment={"platform": platform.platform(), "python": platform.python_version(),
                     **{name: version(name) for name in ("numpy", "pandas", "scipy", "scikit-learn")}},
        base_commit=BASE,
        working_head=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        command=f"python -m finalization.run_benchmark {split}",
        files={name: sha256((SOURCE / name).read_bytes()).hexdigest() for name in
               ("world.py", "models.py", "benchmark.py", "run_benchmark.py", "EVALUATION_PROTOCOL.md")},
    )
    (out / f"{split}_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")


def run(split, out):
    out.mkdir(parents=True, exist_ok=True)
    frozen_path = out / "candidates.json"
    frozen = json.loads(frozen_path.read_text(encoding="utf8")) if split != "explore" else None
    if split == "explore":
        models, policies = MODELS, POLICIES
    else:
        models = tuple(dict.fromkeys((REFERENCE["model"], frozen["model"])))
        policies = tuple(dict.fromkeys((REFERENCE["policy"], frozen["policy"])))
    validated = None
    if split == "test":
        validated = json.loads((out / "validate_decision.json").read_text(encoding="utf8"))
    rows, bins = [], []

    def append_trajectory(model, axis, candidate, trajectory):
        metrics, reliability, state, updates = evaluate(world, model, trajectory)
        for checkpoint, row in metrics.items():
            labels = dict(seed=seed, scenario=scenario, question_count=n, axis=axis,
                          candidate=candidate, checkpoint=checkpoint)
            rows.append(dict(labels, **row,
                             selection_median_us=float(np.median(trajectory.selection_ns) / 1000),
                             update_median_us=float(np.median(updates) / 1000),
                             elo_state_bytes=len(json.dumps(state).encode("utf8")),
                             exhausted_rounds=trajectory.exhausted))
            for cell in reliability[checkpoint]:
                bins.append(dict(labels, **cell))

    for seed in SPLITS[split]:
        print(f"{split}: seed {seed}", flush=True)
        for scenario in SCENARIOS:
            world = World(seed, scenario)
            for n in (1, 2, 3):
                base = run_loop(world, n, "combined", model_for("v1", world))
                for model in models:
                    append_trajectory(model, "model", model, base)
                append_trajectory("v1", "policy", "combined", base)
                if n < 3:
                    for policy in policies:
                        if policy != "combined":
                            log = run_loop(world, n, policy, model_for("v1", world))
                            append_trajectory("v1", "policy", policy, log)
                if validated:
                    model = next((m for m in models if m != "v1"), "v1")
                    policy = next((p for p in policies if p != "combined"), "combined") if n < 3 else "combined"
                    if model != "v1" and validated["model"]["passed"]:
                        log = run_loop(world, n, policy if validated["policy"]["passed"] else "combined",
                                       model_for(model, world))
                        append_trajectory(model, "closed_loop_model", model, log)
    frame = pd.DataFrame(rows)
    frame.to_csv(out / f"{split}_seeds.csv", index=False)
    paired(frame).to_csv(out / f"{split}_paired.csv", index=False)
    if split == "test":
        pd.DataFrame(bins).to_csv(out / "test_reliability.csv", index=False)
    if split == "explore":
        frozen = explore_choices(frame)
        frozen_path.write_text(json.dumps(frozen, indent=2) + "\n", encoding="utf8")
    decision = {axis: ranks(frame, axis) for axis in REFERENCE}
    if split != "explore":
        decision.update(check_gate(frame, frozen))
    (out / f"{split}_decision.json").write_text(json.dumps(decision, indent=2) + "\n", encoding="utf8")
    write_report(out, split, {"models": models, "policies": policies, "frozen": frozen})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("split", choices=SPLITS)
    parser.add_argument("--out", default=OUT, type=Path)
    args = parser.parse_args()
    run(args.split, args.out)


if __name__ == "__main__":
    main()
