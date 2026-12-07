"""Build final calibration and matched-exposure figures from the saved benchmark."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from .run_benchmark import OUT


def build(out: Path):
    reliability = pd.read_csv(out / "test_reliability.csv")
    final_axis = reliability.axis == "closed_loop_model"
    if not final_axis.any():
        final_axis = (reliability.axis == "policy") & (reliability.candidate == "combined")
    reliability = reliability[
        final_axis & (reliability.checkpoint == "answers_18") & (reliability["count"] > 0)
    ].copy()
    for key in ("mean_pred", "accuracy"):
        reliability[key] *= reliability["count"]
    grouped = reliability.groupby(["scenario", "question_count", "bin_lo"])[["mean_pred", "accuracy", "count"]].sum()

    fig, axes = plt.subplots(1, 3, figsize=(10, 3.5), layout="constrained", sharey=True)
    for (scenario, series), ax in zip(grouped.groupby(level=0), axes, strict=True):
        ax.plot([0, 1], [0, 1], "--", color="0.6")
        for n, frame in series.groupby(level=1):
            ax.plot(frame.mean_pred / frame["count"], frame.accuracy / frame["count"], marker="o", label=f"N={n}")
        ax.set(xlim=(0, 1), ylim=(0, 1), xlabel="Mean predicted probability", title=scenario)
    axes[0].set_ylabel("Observed accuracy on fixed holdout")
    axes[-1].legend()
    fig.savefig(out / "test_reliability.png", dpi=170)
    plt.close(fig)

    metrics = pd.read_csv(out / "test_seeds.csv")
    rows = metrics[metrics.axis == "closed_loop_model"]
    if rows.empty:
        rows = metrics[(metrics.axis == "policy") & (metrics.candidate == "combined")]
    fig, axes = plt.subplots(1, 2, figsize=(9, 4), layout="constrained")
    for ax, metric, title in zip(axes, ["common_brier", "theta_skill_rmse"], ["Common holdout Brier", "Skill θ RMSE"], strict=True):
        for checkpoint, label in (("sessions_6", "6 sessions"), ("sessions_18", "18 sessions"), ("answers_18", "18 answers")):
            index = rows[rows.checkpoint == checkpoint].groupby("question_count")[metric]
            ax.plot(index.mean().index, index.mean().values, marker="o", label=label)
        ax.set(xlabel="Questions exposed per session", ylabel=title, xticks=[1, 2, 3])
    axes[-1].legend()
    fig.savefig(out / "test_exposure_budgets.png", dpi=170)
    plt.close(fig)


if __name__ == "__main__":
    build(OUT)
