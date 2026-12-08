"""Research-only estimator variants with the same predict and update contract."""
from collections import defaultdict
from dataclasses import replace

from neuroknot_ml.elo import DEFAULT_ITEM_K, DEFAULT_LEVEL_PRIOR, DEFAULT_STAR_PRIOR, DEFAULT_USER_K, EloModel
from neuroknot_ml.skills import SKILLS

MODELS = ("v1", "user_k020", "item_k_half", "hint_confidence", "onboarding_half", "shrinkage", "uncertainty")


class Shrinkage(EloModel):
    """Blend the skill rating toward a leave-one-skill-out residual with prior mass."""
    def __init__(self):
        super().__init__()
        self.counts = defaultdict(int)

    def user_rating(self, user_id, skill):
        own = super().user_rating(user_id, skill)
        prior = self._user_prior.get(user_id, 0.)
        other = sum(
            self.counts.get((user_id, s), 0) * (super(Shrinkage, self).user_rating(user_id, s) - prior)
            for s in SKILLS if s != skill
        )
        total = sum(self.counts.get((user_id, s), 0) for s in SKILLS if s != skill)
        pooled = prior + other / (total + 4)
        count = self.counts.get((user_id, skill), 0)
        return (count * own + 4 * pooled) / (count + 4)

    def update(self, user_id, item_id, is_correct):
        p = super().update(user_id, item_id, is_correct)
        self.counts[user_id, self.item_skill(item_id)] += 1
        return p


class Uncertainty(EloModel):
    """Count-based joint update gates as a heuristic for relative certainty."""
    def update(self, user_id, item_id, is_correct):
        p = self.predict(user_id, item_id)
        user = self._user(user_id, self.item_skill(item_id))
        item = self._item(item_id)
        user_uncertainty = 1. / (1. + user[1] / 8.)
        item_uncertainty = 1. / (1. + item[1] / 8.)
        denom = user_uncertainty + item_uncertainty
        err = float(is_correct) - p
        user[0] += self.user_k(user[1]) * err * (2 * user_uncertainty / denom)
        item[0] -= self.item_k(item[1]) * err * (2 * item_uncertainty / denom)
        user[1] += 1
        item[1] += 1
        return p


def model_for(name, world):
    if name == "user_k020":
        model = EloModel(user_k=replace(DEFAULT_USER_K, decay=.2))
    elif name == "item_k_half":
        model = EloModel(item_k=replace(DEFAULT_ITEM_K, k0=.2, k_min=.025))
    elif name == "onboarding_half":
        model = EloModel(level_prior={k: v * .5 for k, v in DEFAULT_LEVEL_PRIOR.items()})
    elif name == "shrinkage":
        model = Shrinkage()
    elif name == "uncertainty":
        model = Uncertainty()
    else:
        model = EloModel()
    for user, level in zip(world.users, world.levels, strict=True):
        model.register_user(user, level)
    for item in (*world.train, *world.heldout):
        if name == "hint_confidence":
            model.star_prior = {k: v * (.75 if item.hint_source == "item" else .35)
                                for k, v in DEFAULT_STAR_PRIOR.items()}
        model.register_item(item.item_id, SKILLS[item.skill], item.stars)
    if name == "hint_confidence":
        model.star_prior = dict(DEFAULT_STAR_PRIOR)
    return model
