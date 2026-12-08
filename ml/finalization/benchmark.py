"""Policy candidates and the sequential evaluation harness."""
from dataclasses import dataclass
from hashlib import sha256
from time import perf_counter_ns
from itertools import combinations
from math import fsum

import numpy as np
from scipy.stats import spearmanr

from neuroknot_ml.evaluate import reliability_table, score
from neuroknot_ml.skills import SKILLS

from .models import model_for
from .world import PASSAGES, ROUNDS, SKILL_COUNT, USERS

POLICIES = ("random", "target", "weakness", "coverage", "information",
            "combined", "coverage_030", "combined_info")
CHECKPOINTS = ("answers_6", "answers_18", "sessions_6", "sessions_18")


class Selector:
    def __init__(self, world, n):
        self.n = n
        self.skills = np.array([item.skill for item in world.train]).reshape(PASSAGES, 3)
        self.subsets = np.array(tuple(combinations(range(3), n)))
        self.ranks = np.array([
            np.argsort(np.argsort([sha256(f"{u}\0{p.passage_id}".encode()).digest() for p in world.passages]))
            for u in world.users
        ])
        self.item_ranks = np.array([
            np.argsort(np.argsort([sha256(f"{u}\0{i.item_id}".encode()).digest() for i in world.train]))
            for u in world.users
        ]).reshape(USERS, PASSAGES, 3)

    def pick(self, policy, ratings, difficulty, counts, available, ranks, item_ranks, priority):
        eligible = np.flatnonzero(available)
        if not eligible.size:
            return None
        margins = ratings[self.skills] - difficulty
        p = 1. / (1. + np.exp(-margins))
        cold = counts.sum() < 6
        target = .8 if cold else .7
        distance = abs(p - target)
        supported = counts >= 2
        weak = np.zeros(SKILL_COUNT, dtype=bool)
        if not cold and supported.sum() >= 2:
            weak = supported & (ratings == ratings[supported].min()) & (ratings[supported].min() < ratings[supported].max())
        weakness = weak[self.skills]
        coverage = (counts.max() - counts[self.skills]) / max(1, counts.max())
        information = p * (1 - p)
        combined = 1 - distance + .2 * weakness + .15 * coverage
        primary = combined
        if self.n != 3:
            if policy == "target":
                primary = 1 - distance
            elif policy == "weakness":
                primary = weakness.astype(float)
            elif policy == "coverage":
                primary = coverage
            elif policy == "information":
                primary = information
            elif policy == "coverage_030":
                primary = combined + .15 * coverage
            elif policy == "combined_info":
                primary = combined + .4 * information
        # All legal subsets, ordered by the published slots. Three distinct skills
        # make the additive combined objective equivalent to independent top-N.
        d = distance[:, self.subsets].mean(axis=2)
        base_totals = (1 - d + .2 * weakness[:, self.subsets].mean(axis=2)
                       + .15 * coverage[:, self.subsets].mean(axis=2))
        totals = base_totals if policy == "combined" or self.n == 3 else primary[:, self.subsets].mean(axis=2)
        within = -priority[:, self.subsets].mean(axis=2) if policy == "random" and self.n != 3 else totals
        subset_ranks = item_ranks[:, self.subsets]
        keys = [subset_ranks[:, :, slot] for slot in reversed(range(self.n))]
        options = np.lexsort((*keys, d, -within), axis=1)[:, 0]
        if policy == "random" and self.n != 3:
            totals = base_totals
        selected = eligible[np.lexsort((ranks[eligible], d[eligible, options[eligible]],
                                       -totals[eligible, options[eligible]]))[0]]
        option = options[selected]
        if self.n == 3 or policy in ("combined", "coverage"):
            # The production scorer uses scalar sigmoid and fsum. Vector summation
            # can order equal sums differently when their slots are permuted.
            tolerance = 8 * np.finfo(float).eps
            close = np.argwhere(totals[eligible] >= totals[selected, option] - tolerance)
            if len(close) > 1:
                def exact_order(pair):
                    offset, subset_index = pair
                    passage = eligible[offset]
                    slots = self.subsets[subset_index]
                    probabilities = (float(1. / (1. + np.exp(-margins[passage, slot]))) for slot in slots)
                    distance = fsum(abs(probability - target) for probability in probabilities) / self.n
                    deficit = fsum(coverage[passage, slot] for slot in slots)
                    if policy == "coverage" and self.n < 3:
                        score = deficit / self.n
                    else:
                        weak_bonus = .2 * sum(weakness[passage, slot] for slot in slots) / self.n
                        score = 1. - distance + weak_bonus + .15 * deficit / self.n
                    return -score, distance, ranks[passage], tuple(item_ranks[passage, slots])

                offset, option = min(close, key=exact_order)
                selected = eligible[offset]
        subset = self.subsets[option]
        return int(selected), subset, p[selected, subset], target


@dataclass(frozen=True)
class Observation:
    user: int
    item_index: int
    y: bool
    predicted: float
    true_probability: float
    selected_probability: float
    target: float


@dataclass
class Trajectory:
    log: list[Observation]
    checkpoints: dict[int, tuple[tuple[str, ...], np.ndarray]]
    selection_ns: list[int]
    exhausted: int
    diversity: dict[str, np.ndarray]


def run_loop(world, n, policy, model):
    selector = Selector(world, n)
    ratings = world.initial.copy()
    counts = np.zeros((USERS, SKILL_COUNT), dtype=int)
    available = world.available.copy()
    difficulty = np.array([model.item_difficulty(i.item_id) for i in world.train]).reshape(PASSAGES, 3)
    log, checkpoints, times = [], {}, []
    passages_seen = np.zeros(PASSAGES, dtype=int)
    diversity = {}
    exhausted = 0
    for r in range(ROUNDS):
        if world.scenario == "drift_sparse" and r:
            ratings *= .982
            ratings += world.time_drift
        totals = (r + 1) * n
        labels = tuple(
            k for k, at in zip(CHECKPOINTS, (6, 18, 6 * n, 18 * n), strict=True)
            if totals == at
        )
        for u, user in enumerate(world.users):
            if not available[u].any():
                exhausted += 1
                continue
            before = perf_counter_ns()
            estimate = np.array([model.user_rating(user, s) for s in SKILLS])
            passage, slots, p_select, target = selector.pick(
                policy, estimate, difficulty, counts[u], available[u], selector.ranks[u],
                selector.item_ranks[u], world.random_priority[r, u]
            )
            times.append(perf_counter_ns() - before)
            available[u, passage] = False
            passages_seen[passage] += 1
            for slot, predicted in zip(slots, p_select, strict=True):
                index = passage * 3 + slot
                item = world.train[index]
                p = world.probability(ratings[u, item.skill], item, world.testlet[u, passage])
                y = bool(world.draws[r, u, passage, slot] < p)
                prior = model.update(user, item.item_id, y)
                difficulty[passage, slot] = model.item_difficulty(item.item_id)
                counts[u, item.skill] += 1
                if world.scenario == "drift_sparse":
                    ratings[u, item.skill] += world.learning[u, item.skill]
                log.append(Observation(u, int(index), y, prior, float(p), float(predicted), target))
            if labels:
                checkpoints[len(log)] = (labels, ratings[u].copy())
        for label in labels:
            diversity[label] = passages_seen.copy()
    return Trajectory(log, checkpoints, times, exhausted, diversity)


def rmse(delta):
    return float(np.sqrt(np.mean(np.square(delta))))


def summarize_checkpoint(world, model, data, train_difficulty, diversity):
    users = tuple(data)
    predictions = np.stack([data[u]["predicted"] for u in users])
    stationary = np.stack([data[u]["stationary"] for u in users])
    live = np.stack([data[u]["live"] for u in users])
    y = (world.probe_draws[list(users)] < stationary).astype(int)
    result = {f"common_{k}": v for k, v in score(y.ravel(), predictions.ravel()).items()}
    result["common_live_probability_mse"] = float(np.mean(np.square(predictions - live)))
    result["common_fixed_probability_mse"] = float(np.mean(np.square(predictions - stationary)))
    estimates = np.stack([data[u]["estimate"] for u in users])
    truth = np.stack([data[u]["truth"] for u in users])
    result["theta_skill_rmse"] = rmse(estimates - truth)
    result["theta_user_rmse"] = rmse((estimates - truth).mean(axis=1))
    result["theta_user_spearman"] = float(spearmanr(estimates.mean(axis=1), truth.mean(axis=1))[0])
    for skill, delta in zip(SKILLS, (estimates - truth).T, strict=True):
        result[f"theta_{skill}_rmse"] = rmse(delta)
    truth_b = np.array([item.difficulty for item in world.train])
    trained_b, trained = train_difficulty
    result["b_train_rmse"] = rmse(trained_b - truth_b)
    result["b_exposed_rmse"] = rmse((trained_b - truth_b)[trained])
    covered = np.stack([data[u]["counts"] for u in users])
    result["coverage_gap"] = float(np.mean((covered.max(axis=1) - covered.min(axis=1)) / covered.sum(axis=1)))
    result["covered_skills"] = float(np.mean((covered > 0).sum(axis=1)))
    for skill, counts in zip(SKILLS, covered.T, strict=True):
        result[f"n_{skill}"] = float(np.mean(counts))
        result[f"missing_{skill}"] = float(np.mean(counts == 0))
    result["distinct_passages"] = int((diversity > 0).sum())
    result["top_passage_share"] = float(diversity.max() / diversity.sum())
    metrics = np.stack([data[u]["policy_metrics"] for u in users]).mean(axis=0)
    result.update(zip(("accuracy", "target_true_mae", "target_pred_mae", "fixed_target_true_mae"), map(float, metrics)))
    result["policy_loss"] = result["target_true_mae"] + .20 * result["coverage_gap"]
    reliability = reliability_table(y.ravel(), predictions.ravel()).to_dict(orient="records")
    return result, reliability


def evaluate(world, model_name, trajectory):
    """Replay the ordered labels. The only model observations are ID and current answer."""
    model = model_for(model_name, world)
    stationary = [world.probe_probabilities(estimate) for estimate in world.initial]
    data = {label: {} for label in CHECKPOINTS}
    user_obs = [[] for _ in world.users]
    counts = np.zeros((USERS, SKILL_COUNT), dtype=int)
    trained = np.zeros(len(world.train), dtype=bool)
    updates = []
    metrics, reliability = {}, {}
    for position, row in enumerate(trajectory.log, 1):
        u = row.user
        user = world.users[u]
        item = world.train[row.item_index]
        before = perf_counter_ns()
        model.update(user, item.item_id, row.y)
        updates.append(perf_counter_ns() - before)
        counts[u, item.skill] += 1
        trained[row.item_index] = True
        user_obs[u].append(row)
        if position not in trajectory.checkpoints:
            continue
        labels, truth = trajectory.checkpoints[position]
        estimate = np.array([model.user_rating(user, s) for s in SKILLS])
        predicted = np.array([model.predict(user, heldout.item_id) for heldout in world.heldout])
        y = np.array([r.y for r in user_obs[u]])
        true = np.array([r.true_probability for r in user_obs[u]])
        pre = np.array([r.selected_probability for r in user_obs[u]])
        target = np.array([r.target for r in user_obs[u]])
        snapshot = dict(predicted=predicted, stationary=stationary[u], live=world.probe_probabilities(truth),
                        estimate=estimate, truth=truth, counts=counts[u].copy(),
                        policy_metrics=(y.mean(), abs(true - target).mean(), abs(pre - target).mean(),
                                        abs(true - .7).mean()))
        for label in labels:
            data[label][u] = snapshot
            if len(data[label]) != USERS:
                continue
            b = np.array([model.item_difficulty(i.item_id) for i in world.train])
            metrics[label], reliability[label] = summarize_checkpoint(
                world, model, data[label], (b, trained), trajectory.diversity[label]
            )
    state = model.to_state()
    if any(state["items"][item.item_id]["attempts"] for item in world.heldout):
        raise AssertionError("held-out item was updated")
    return metrics, reliability, state, updates
