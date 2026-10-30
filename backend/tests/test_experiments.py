import asyncio
from dataclasses import asdict

import pytest

from workbench.experiments.models import Episode, ExperimentRun
from workbench.experiments.negotiation import (
    Action,
    BuyerObservation,
    Case,
    NegotiationEnvironment,
    choose_action,
    run_episode,
    sample_case,
)
from workbench.experiments.schemas import PolicySpec, ScenarioSpec
from workbench.runtime.store import Lease
from workbench.worker import Worker


def experiment_payload(cases=8):
    return {
        "title": "paired experiment",
        "cases": cases,
        "scenario": {
            "buyer_min": 80,
            "buyer_max": 140,
            "seller_min": 65,
            "seller_max": 125,
            "max_rounds": 8,
            "seed": 42,
        },
        "policies": [
            {"key": "baseline", "name": "fixed", "kind": "fixed", "initial_fraction": 0.55},
            {
                "key": "candidate",
                "name": "concession",
                "kind": "concession",
                "initial_fraction": 0.55,
                "concession_step": 0.1,
            },
        ],
    }


async def complete_experiment(database, settings, identifier):
    worker = Worker(database, settings)
    try:
        for _ in range(200):
            await worker.tick()
            with database.transaction() as session:
                complete = session.get(ExperimentRun, identifier).status in (
                    "succeeded",
                    "failed",
                    "cancelled",
                )
            if complete and all(task.done() for task in worker.tasks):
                await worker.tick()
                return
            await asyncio.sleep(0.01)
        raise AssertionError("Experiment did not complete")
    finally:
        for task in worker.tasks:
            task.cancel()
        await asyncio.gather(*worker.tasks, return_exceptions=True)


def test_buyer_observation_does_not_contain_seller_private_state():
    env = NegotiationEnvironment(Case(100, 80, 15, 2), 5)
    observation = asdict(env.observe_buyer())
    assert set(observation) == {
        "round",
        "max_rounds",
        "own_budget",
        "public_counter",
        "previous_offer",
    }
    assert "seller_reserve" not in observation


def test_action_and_settlement_constraints():
    env = NegotiationEnvironment(Case(100, 80, 10, 2), 5)
    env.step(Action("offer", 101))
    assert env.evaluate()["business_outcome"] == "constraint_violation"
    assert env.deal_price is None
    with pytest.raises(ValueError):
        env.step(Action("offer", 90))
    env = NegotiationEnvironment(Case(100, 80, 10, 2), 5)
    env.step(Action("accept", 90))
    assert env.evaluate()["business_outcome"] == "constraint_violation"


def test_evaluator_rejects_unfinished_episode():
    env = NegotiationEnvironment(Case(100, 80, 10, 2), 5)
    with pytest.raises(ValueError):
        env.evaluate()


def test_sampled_cases_and_policies_are_reproducible_and_isolated():
    scenario = ScenarioSpec()
    assert sample_case(scenario, 3) == sample_case(scenario, 3)
    policy = PolicySpec(key="test", name="test")
    first = run_episode(scenario, policy, 3)
    assert first == run_episode(scenario, policy, 3)
    observation = BuyerObservation(3, 8, 100, None, 50)
    assert choose_action(policy, observation).amount <= observation.own_budget
    assert observation.public_counter is None


def test_paired_experiment_results_are_actual_state_outcomes(client, database, settings):
    response = client.post("/api/experiments", json=experiment_payload())
    assert response.status_code == 202
    identifier = response.json()["id"]
    asyncio.run(complete_experiment(database, settings, identifier))
    detail = client.get(f"/api/experiments/{identifier}").json()
    assert detail["status"] == "succeeded"
    assert detail["completed_episodes"] == detail["total_episodes"] == 16
    for index in range(8):
        pair = [e for e in detail["episodes"] if e["case_index"] == index]
        assert pair[0]["result"]["case"] == pair[1]["result"]["case"]
    for episode in detail["episodes"]:
        result = episode["result"]
        if result["business_outcome"] == "success":
            assert (
                result["case"]["seller_reserve"]
                <= result["deal_price"]
                <= result["case"]["buyer_budget"]
            )
            assert result["buyer_utility"] >= 0
        trajectory = client.get(f"/api/episodes/{episode['id']}").json()["trajectory"]
        assert len(trajectory) == result["rounds"]
    for stat in detail["statistics"]:
        assert stat["completed"] == 8
        assert stat["success_rate"] == stat["successes"] / stat["completed"]


def test_failed_strategy_is_still_successfully_executed_experiment(client, database, settings):
    body = experiment_payload(cases=3)
    body["scenario"].update(buyer_min=50, buyer_max=50, seller_min=100, seller_max=100)
    identifier = client.post("/api/experiments", json=body).json()["id"]
    asyncio.run(complete_experiment(database, settings, identifier))
    detail = client.get(f"/api/experiments/{identifier}").json()
    assert detail["status"] == "succeeded"
    assert all(stat["successes"] == 0 for stat in detail["statistics"])
    assert all(e["business_outcome"] == "round_limit" for e in detail["episodes"])


def test_cancel_before_claim_and_validate_ranges(client, database, settings):
    run = client.post("/api/experiments", json=experiment_payload()).json()
    cancelled = client.post(f"/api/experiments/{run['id']}/cancel", json={}).json()
    assert cancelled["status"] == "cancelled"
    assert cancelled["finished_at"] is not None
    asyncio.run(complete_experiment(database, settings, run["id"]))
    assert client.get(f"/api/experiments/{run['id']}").json()["completed_episodes"] == 0
    invalid = experiment_payload()
    invalid["scenario"].update(buyer_min=200, buyer_max=100)
    assert client.post("/api/experiments", json=invalid).status_code == 422


def test_resume_skips_already_persisted_episode(client, database, settings):
    body = experiment_payload(cases=2)
    identifier = client.post("/api/experiments", json=body).json()["id"]
    worker = Worker(database, settings)
    lease = worker.experiments.claim("interrupted")
    scenario = ScenarioSpec.model_validate(body["scenario"])
    policy = PolicySpec.model_validate(body["policies"][0])
    result, trajectory = run_episode(scenario, policy, 0)
    with database.transaction() as session:
        session.add(
            Episode(
                experiment_run_id=identifier,
                case_index=0,
                policy_key="baseline",
                business_outcome=result["business_outcome"],
                result=result,
                trajectory=trajectory,
            )
        )
        session.get(ExperimentRun, identifier).lease_expires_at = 0
    next_lease = worker.experiments.claim("recovered")
    assert next_lease.token > lease.token
    from workbench.errors import LeaseLost

    with pytest.raises(LeaseLost), database.transaction() as session:
        worker.experiments.guard(session, Lease(identifier, "interrupted", lease.token))
    asyncio.run(worker.experiments.execute(next_lease))
    detail = client.get(f"/api/experiments/{identifier}").json()
    assert detail["completed_episodes"] == 4
    assert detail["status"] == "succeeded"
