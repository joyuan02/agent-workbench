from collections import Counter
from statistics import mean

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.common import fingerprint
from workbench.experiments.models import Episode, ExperimentRun
from workbench.experiments.negotiation import ENVIRONMENT_VERSION, EVALUATOR_VERSION
from workbench.experiments.schemas import ExperimentCreate


def create_experiment(session: Session, data: ExperimentCreate) -> dict:
    config = {
        **data.model_dump(),
        "environment_version": ENVIRONMENT_VERSION,
        "evaluator_version": EVALUATOR_VERSION,
    }
    experiment = ExperimentRun(title=data.title, config=config, config_hash=fingerprint(config))
    session.add(experiment)
    session.flush()
    return describe_experiment(session, experiment)


def describe_episode(episode: Episode, include_trajectory: bool = False) -> dict:
    result = {
        "id": episode.id,
        "case_index": episode.case_index,
        "policy_key": episode.policy_key,
        "status": episode.status,
        "business_outcome": episode.business_outcome,
        "result": episode.result,
    }
    if include_trajectory:
        result["trajectory"] = episode.trajectory
    return result


def describe_experiment(session: Session, experiment: ExperimentRun, detail: bool = False) -> dict:
    episodes = list(
        session.scalars(
            select(Episode)
            .where(Episode.experiment_run_id == experiment.id)
            .order_by(Episode.case_index, Episode.policy_key)
        )
    )
    stats = []
    for policy in experiment.config["policies"]:
        samples = [episode for episode in episodes if episode.policy_key == policy["key"]]
        completed = len(samples)
        successes = sum(episode.business_outcome == "success" for episode in samples)
        stats.append(
            {
                "key": policy["key"],
                "name": policy["name"],
                "completed": completed,
                "successes": successes,
                "success_rate": successes / completed if completed else None,
                "mean_buyer_utility": mean(s.result["buyer_utility"] for s in samples)
                if samples
                else None,
                "mean_rounds": mean(s.result["rounds"] for s in samples) if samples else None,
                "outcomes": dict(Counter(s.business_outcome for s in samples)),
            }
        )
    result = {
        "id": experiment.id,
        "title": experiment.title,
        "status": experiment.status,
        "config_hash": experiment.config_hash,
        "config": experiment.config,
        "completed_episodes": len(episodes),
        "total_episodes": experiment.config["cases"] * len(experiment.config["policies"]),
        "statistics": stats,
        "error": experiment.error,
        "created_at": experiment.created_at,
        "finished_at": experiment.finished_at,
    }
    if detail:
        result["episodes"] = [describe_episode(episode) for episode in episodes]
    return result
