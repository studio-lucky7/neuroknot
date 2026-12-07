"""Synthetic worlds for the finalization benchmark. Latent state stays in the evaluator."""
from dataclasses import dataclass

import numpy as np
from scipy.special import expit

from neuroknot_ml.elo import DEFAULT_LEVEL_PRIOR
from neuroknot_ml.selection import PassageCandidate, PassageQuestion
from neuroknot_ml.skills import SKILLS

SCENARIOS = ("matched_1pl", "noisy_testlet", "drift_sparse")
USERS, PASSAGES, ROUNDS, HELDOUT = 36, 36, 18, 32
SKILL_COUNT = len(SKILLS)
NODES, WEIGHTS = np.polynomial.hermite.hermgauss(9)


@dataclass(frozen=True)
class Item:
    item_id: str
    skill: int
    stars: int | None
    hint_source: str
    difficulty: float
    discrimination: float
    guess: float
    slip: float


class World:
    def __init__(self, seed: int, scenario: str):
        self.scenario = scenario
        rng = np.random.default_rng([seed, 900])
        prior_names = tuple(DEFAULT_LEVEL_PRIOR)
        self.users = tuple(f"u{i:03d}" for i in range(USERS))
        self.levels = rng.choice(prior_names, USERS)
        prior = np.array([DEFAULT_LEVEL_PRIOR[level] for level in self.levels])
        self.initial = prior[:, None] + rng.normal(0, .65, (USERS, 1)) + rng.normal(0, .5, (USERS, SKILL_COUNT))
        self.learning = rng.uniform(.004, .045, (USERS, SKILL_COUNT))
        self.time_drift = rng.normal(0, .012, (USERS, SKILL_COUNT))
        self.testlet_sd = 0.0 if scenario == "matched_1pl" else .65
        self.testlet = rng.normal(0, self.testlet_sd, (USERS, PASSAGES))
        self.available = np.ones((USERS, PASSAGES), dtype=bool)
        if scenario == "drift_sparse":
            self.available[:, 26:] = rng.random((USERS, 10)) < .55
        self.passages = []
        train = []
        for index in range(PASSAGES):
            skip = index % SKILL_COUNT
            if scenario == "drift_sparse" and index < 26:
                skip = SKILLS.index("vocab")
            ids = [f"p{index:03d}-q{slot}" for slot in range(3)]
            skills = [skill for skill in range(SKILL_COUNT) if skill != skip]
            items = self.items(rng, ids, skills, is_passage=True)
            train.extend(items)
            self.passages.append(PassageCandidate(f"p{index:03d}", tuple(
                PassageQuestion(item.item_id, SKILLS[item.skill]) for item in items
            )))
        self.train = tuple(train)
        self.heldout = self.items(rng, [f"h{i:03d}" for i in range(HELDOUT)],
                                  [i % SKILL_COUNT for i in range(HELDOUT)])
        self.heldout_skills = np.array([item.skill for item in self.heldout])
        random = np.random.default_rng([seed, 901])
        self.draws = random.random((ROUNDS, USERS, PASSAGES, 3))
        self.probe_draws = random.random((USERS, HELDOUT))
        self.random_priority = random.random((ROUNDS, USERS, PASSAGES, 3))

    def items(self, rng, ids, skills, *, is_passage=False):
        b = rng.normal(0, 1.05, len(ids))
        if is_passage:
            b += rng.normal(0, .45)
        stars = lambda z: int(np.clip(np.rint(3 + z / .8), 1, 5))
        shared_hint = stars(b.mean() + rng.normal(0, 1.1))
        source = rng.choice(("item", "shared", "wrong", "missing"), p=(.35, .35, .15, .15)) if is_passage else "item"
        result = []
        for item_id, skill, difficulty in zip(ids, skills, b, strict=True):
            if self.scenario == "matched_1pl":
                hint, hint_source = stars(difficulty), "item"
                discrimination, guess, slip = 1., 0., 0.
            else:
                hint_source = source if source in ("item", "shared") else "missing" if source == "missing" else "shared"
                if source == "shared":
                    hint = shared_hint
                elif source == "wrong":
                    hint = 6 - stars(difficulty)
                elif source == "missing":
                    hint = None
                else:
                    hint = stars(difficulty + rng.normal(0, .65))
                discrimination, guess, slip = rng.uniform(.55, 1.8), rng.uniform(.1, .24), rng.uniform(.02, .16)
            result.append(Item(item_id, skill, hint, hint_source, difficulty, discrimination, guess, slip))
        return tuple(result)

    def probability(self, theta, item, effect=0.):
        p = expit(item.discrimination * (theta - item.difficulty + effect))
        return item.guess + (1. - item.guess - item.slip) * p

    def probe_probabilities(self, theta):
        values = [
            self.probability(theta[item.skill], item, np.sqrt(2.) * self.testlet_sd * NODES)
            for item in self.heldout
        ]
        return np.array(values) @ WEIGHTS / np.sqrt(np.pi)
