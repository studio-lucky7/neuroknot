"""Guard the synthetic evaluation boundary and the production policy comparison."""
import numpy as np
import pytest

from finalization import provenance
from finalization.benchmark import CHECKPOINTS, Selector, evaluate, run_loop
from finalization.models import model_for
from finalization.world import SCENARIOS, World
from neuroknot_ml.elo import EloModel
from neuroknot_ml.selection import SelectionConfig, select_passage
from neuroknot_ml.skills import SKILLS


@pytest.mark.parametrize("n", [1, 2, 3])
@pytest.mark.parametrize("policy", ["combined", "coverage"])
@pytest.mark.parametrize(("seed", "scenario", "variant"), [
    (1301, "noisy_testlet", "v1"),
    (1409, "matched_1pl", "v1"),
    (1601, "drift_sparse", "hint_confidence"),
    (1627, "noisy_testlet", "hint_confidence"),
])
def test_benchmark_selector_matches_production_for_prior_and_updated_state(n, policy, seed, scenario, variant):
    world = World(seed, scenario)
    model = model_for(variant, world)
    selector = Selector(world, n)
    config = SelectionConfig(partial_coverage_first=policy == "coverage")
    for u in range(8):
        user = world.users[u]
        available = world.available[u].copy()
        seen = {passage.passage_id for passage, allowed in zip(world.passages, available, strict=True) if not allowed}
        counts = dict.fromkeys(SKILLS, 0)
        for r in range(9):
            pick = select_passage(model, user, world.passages, question_count=n,
                                  seen_passage_ids=seen, skill_attempts=counts, config=config)
            estimate = np.array([model.user_rating(user, s) for s in SKILLS])
            difficulty = np.array([model.item_difficulty(i.item_id) for i in world.train]).reshape(-1, 3)
            passage, slots, p, target = selector.pick(
                policy, estimate, difficulty, np.array(list(counts.values())), available,
                selector.ranks[u], selector.item_ranks[u], world.random_priority[r, u],
            )
            assert pick.passage == world.passages[passage]
            assert pick.selected_questions == tuple(pick.passage.questions[slot] for slot in slots)
            assert pick.scores.probabilities == pytest.approx(p)
            assert pick.scores.target_p == target
            for item in pick.selected_questions:
                model.update(user, item.item_id, counts[item.skill] % 2 == 0)
                counts[item.skill] += 1
            available[passage] = False
            seen.add(pick.passage.passage_id)


@pytest.mark.parametrize("n", [1, 2, 3])
@pytest.mark.parametrize("counts", [(0, 0, 0, 0), (2, 1, 1, 1), (2, 2, 1, 1), (6, 3, 0, 0)])
def test_research_and_production_agree_on_ties_and_last_candidate(n, counts):
    world = World(1607, "drift_sparse")
    user = world.users[0]
    model = EloModel()
    for passage in world.passages:
        for question in passage.questions:
            model.register_item(question.item_id, question.skill, 3)
    selector = Selector(world, n)
    for indices in ((), (3,), (3, 9, 15), range(len(world.passages))):
        allowed = np.zeros(len(world.passages), dtype=bool)
        allowed[list(indices)] = True
        seen = {passage.passage_id for passage, keep in zip(world.passages, allowed, strict=True) if not keep}
        for policy in ("combined", "coverage"):
            wanted = select_passage(
                model, user, reversed(world.passages), seen_passage_ids=seen, question_count=n,
                skill_attempts=dict(zip(SKILLS, counts, strict=True)),
                config=SelectionConfig(partial_coverage_first=policy == "coverage"),
            )
            result = selector.pick(
                policy, np.zeros(len(SKILLS)), np.zeros((len(world.passages), 3)), np.array(counts), allowed,
                selector.ranks[0], selector.item_ranks[0], world.random_priority[0, 0],
            )
            if result is None:
                assert wanted.passage is None
            else:
                passage, slots, _, target = result
                assert wanted.passage == world.passages[passage]
                assert wanted.selected_questions == tuple(wanted.passage.questions[slot] for slot in slots)
                assert wanted.scores.target_p == target


def test_permuted_distances_use_production_tie_break_instead_of_vector_roundoff():
    world = World(1607, "drift_sparse")
    selector = Selector(world, 3)
    allowed = np.zeros(len(world.passages), dtype=bool)
    allowed[:2] = True
    preferred, other = sorted((0, 1), key=lambda index: selector.ranks[0, index])
    margins = np.zeros((len(world.passages), 3))
    margins[preferred] = [-5.681916226287365, -8.73189149831582, -0.5196018799717059]
    margins[other] = margins[preferred, [0, 2, 1]]
    result = selector.pick(
        "combined", np.zeros(len(SKILLS)), -margins, np.zeros(len(SKILLS), dtype=int),
        allowed, selector.ranks[0], selector.item_ranks[0], world.random_priority[0, 0],
    )
    assert result[0] == preferred


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_world_generation_is_seeded_and_heldout_is_disjoint(scenario):
    first, second = World(1301, scenario), World(1301, scenario)
    assert first.train == second.train
    assert first.heldout == second.heldout
    np.testing.assert_array_equal(first.draws, second.draws)
    assert {item.item_id for item in first.train}.isdisjoint(item.item_id for item in first.heldout)


def test_replay_reproduces_live_elo_without_training_heldout():
    world = World(1303, "drift_sparse")
    model = model_for("v1", world)
    log = run_loop(world, 2, "combined", model)
    metrics, reliability, state, _ = evaluate(world, "v1", log)
    assert state == model.to_state()
    assert set(metrics) == set(reliability) == set(CHECKPOINTS)
    assert sum(state["items"][i.item_id]["attempts"] for i in world.heldout) == 0
    assert metrics["answers_6"]["common_n"] == len(world.users) * len(world.heldout)
    for checkpoint, expected in (("answers_6", 6), ("sessions_6", 12), ("answers_18", 18), ("sessions_18", 36)):
        assert sum(metrics[checkpoint][f"n_{skill}"] for skill in SKILLS) == pytest.approx(expected)


def test_production_difficulty_scale_matches_research_candidate():
    world = World(1307, "noisy_testlet")
    research = model_for("hint_confidence", world)
    production = EloModel()
    for user, level in zip(world.users, world.levels, strict=True):
        production.register_user(user, level)
    for item in (*world.train, *world.heldout):
        scale = .75 if item.hint_source == "item" else .35
        production.register_item(item.item_id, SKILLS[item.skill], item.stars, difficulty_scale=scale)
    assert research.to_state() == production.to_state()
    for i, item in enumerate(world.train):
        user = world.users[i % len(world.users)]
        answer = i % 2 == 0
        assert research.update(user, item.item_id, answer) == production.update(user, item.item_id, answer)
    assert research.to_state() == production.to_state()


def test_provenance_only_normalizes_line_endings(tmp_path):
    path = tmp_path / "source.py"
    path.write_bytes(b"line1\nline2\n")
    expected = provenance.digest(path)
    for newline in (b"line1\r\nline2\r\n", b"line1\nline2\r\n"):
        path.write_bytes(newline)
        assert provenance.digest(path) == expected
    path.write_bytes(b"line1\nline2 \n")
    assert provenance.digest(path) != expected


def test_archive_requires_explicit_source_commit(monkeypatch, tmp_path):
    monkeypatch.setattr(provenance, "git", lambda *_: str(tmp_path).encode("utf-8"))
    with pytest.raises(ValueError, match="Git archive requires"):
        provenance.source_revision()
    with pytest.raises(ValueError, match="full lowercase"):
        provenance.source_revision("0f5257f")
    sha = "01" * 20
    assert provenance.source_revision(sha) == {"commit": sha, "origin": "archive-asserted"}
