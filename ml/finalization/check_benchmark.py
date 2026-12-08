"""Validate benchmark provenance/completeness and derive paired question-budget contrasts."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .provenance import check_current, check_legacy
from .run_benchmark import CHECKPOINTS, OUT, SCENARIOS, SPLITS, check_gate, interval, paired

KEY = ["axis", "candidate", "scenario", "question_count", "checkpoint", "seed"]
METRICS = ["common_auc", "common_brier", "common_log_loss", "common_ece",
           "common_live_probability_mse", "theta_skill_rmse", "theta_user_rmse",
           "b_train_rmse", "coverage_gap", "missing_vocab", "target_true_mae",
           "target_pred_mae", "accuracy", "distinct_passages", "selection_median_us"]


def verify(out, *, frozen_followup=False):
    all_seeds = set()
    frozen = json.loads((out / "candidates.json").read_text(encoding="utf8"))
    for split, seeds in SPLITS.items():
        if frozen_followup and split == "explore":
            continue
        config = json.loads((out / f"{split}_manifest.json").read_text(encoding="utf8"))
        assert config["seeds"] == list(seeds)
        assert not all_seeds.intersection(seeds)
        all_seeds.update(seeds)
        if "hash_format" in config:
            check_current(config, out, split)
        elif not frozen_followup:
            check_legacy(config["files"])
        else:
            raise ValueError("follow-up verification requires portable manifests")
        frame = pd.read_csv(out / f"{split}_seeds.csv")
        assert not frame.duplicated(KEY).any(), split
        regular = frame[frame.axis.isin(("model", "policy"))]
        expected = {
            (axis, candidate, scenario, n, checkpoint, seed)
            for axis, candidates in (("model", config["candidates"]["models"]), ("policy", config["candidates"]["policies"]))
            for candidate in candidates for scenario in SCENARIOS for n in (1, 2, 3)
            for checkpoint in CHECKPOINTS for seed in seeds
            if axis == "model" or n < 3 or candidate == "combined"
        }
        assert set(regular[KEY].itertuples(index=False, name=None)) == expected, split
        assert all((frame.exhausted_rounds == 0) & (frame.common_n == config["users"] * config["heldout_items"]))
        assert set(frame.question_count) == {1, 2, 3}
        want = pd.read_csv(out / f"{split}_paired.csv")
        got = paired(frame)
        pd.testing.assert_frame_equal(got, want, rtol=1e-8, atol=1e-10)
        if split != "explore":
            got_gate = check_gate(frame, frozen)
            want_gate = json.loads((out / f"{split}_decision.json").read_text(encoding="utf8"))
            for axis, gate in got_gate.items():
                assert gate["passed"] == want_gate[axis]["passed"]
                if "primary" in gate:
                    np.testing.assert_allclose(list(gate["primary"].values()), list(want_gate[axis]["primary"].values()))
        print(f"{split}: {len(frame)} rows, {len(want)} paired rows, hashes and gates verified")
    bins = pd.read_csv(out / "test_reliability.csv")
    bin_keys = [*KEY, "bin_lo"]
    assert not bins.duplicated(bin_keys).any()
    assert set(bins.groupby(KEY)["count"].sum()) == {config["users"] * config["heldout_items"]}
    print(f"test reliability: {len(bins)} bins verified")
    return frame


def reports(frame):
    baseline = frame[(frame.axis == "policy") & (frame.candidate == "combined")]
    production = frame[frame.axis == "closed_loop_model"]
    budget_rows = []
    for label, data in (("v1_combined", baseline), ("final_composite", production)):
        for (scenario, checkpoint), subset in data.groupby(["scenario", "checkpoint"]):
            reference = subset[subset.question_count == 3].set_index("seed")
            for n in (1, 2):
                per_seed = subset[subset.question_count == n].set_index("seed")
                for metric in METRICS:
                    budget_rows.append(dict(variant=label, scenario=scenario, checkpoint=checkpoint,
                                            question_count=n, reference_n=3, metric=metric,
                                            **interval(per_seed[metric] - reference[metric])))
    composition = []
    if not production.empty:
        dimensions = ["question_count", "checkpoint", "seed"]
        delta = production.groupby(dimensions)[METRICS].mean() - baseline.groupby(dimensions)[METRICS].mean()
        for (n, checkpoint), results in delta.groupby(level=[0, 1]):
            for metric in METRICS:
                composition.append(dict(question_count=n, checkpoint=checkpoint, metric=metric,
                                        **interval(results[metric])))
    return pd.DataFrame(budget_rows), pd.DataFrame(composition)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--frozen-followup", action="store_true", help="Verify validation and test with frozen candidates")
    parser.add_argument("--write-reports", action="store_true", help="Write derived CSV reports into --out")
    args = parser.parse_args()
    frame = verify(args.out, frozen_followup=args.frozen_followup)
    budgets, composition = reports(frame)
    for result, name in ((budgets, "test_question_budget_paired.csv"), (composition, "test_composite_paired.csv")):
        path = args.out / name
        if args.write_reports:
            if args.out.resolve() == OUT.resolve():
                parser.error("write derived reports to a separate run directory")
            result.to_csv(path, index=False)
        elif path.exists():
            pd.testing.assert_frame_equal(result, pd.read_csv(path), rtol=1e-8, atol=1e-10)


if __name__ == "__main__":
    main()
