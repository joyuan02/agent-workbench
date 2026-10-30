"""A synthetic, rule-governed environment. No real-market prediction is claimed."""

import random
from dataclasses import asdict, dataclass

from workbench.experiments.schemas import PolicySpec, ScenarioSpec

ENVIRONMENT_VERSION = "negotiation-rules-v1"
EVALUATOR_VERSION = "settlement-v1"


@dataclass(frozen=True)
class Case:
    buyer_budget: int
    seller_reserve: int
    seller_margin: int
    seller_concession: int


@dataclass(frozen=True)
class BuyerObservation:
    round: int
    max_rounds: int
    own_budget: int
    public_counter: int | None
    previous_offer: int | None


@dataclass(frozen=True)
class Action:
    kind: str
    amount: int


def sample_case(scenario: ScenarioSpec, case_index: int) -> Case:
    rng = random.Random(f"{scenario.seed}:case:{case_index}")
    return Case(
        buyer_budget=rng.randint(scenario.buyer_min, scenario.buyer_max),
        seller_reserve=rng.randint(scenario.seller_min, scenario.seller_max),
        seller_margin=rng.randint(10, 35),
        seller_concession=rng.randint(1, 5),
    )


def choose_action(policy: PolicySpec, observation: BuyerObservation) -> Action:
    increment = 0 if policy.kind == "fixed" else policy.concession_step * (observation.round - 1)
    fraction = min(1, policy.initial_fraction + increment)
    offer = max(1, min(observation.own_budget, round(observation.own_budget * fraction)))
    if policy.accept_counter and observation.public_counter is not None:
        if observation.public_counter <= offer:
            return Action("accept", observation.public_counter)
    return Action("offer", offer)


class NegotiationEnvironment:
    def __init__(self, case: Case, max_rounds: int):
        self.case = case
        self.max_rounds = max_rounds
        self.round = 1
        self.counter: int | None = None
        self.previous_offer: int | None = None
        self.deal_price: int | None = None
        self.outcome: str | None = None
        self.trajectory: list[dict] = []

    def observe_buyer(self) -> BuyerObservation:
        return BuyerObservation(
            self.round,
            self.max_rounds,
            self.case.buyer_budget,
            self.counter,
            self.previous_offer,
        )

    def step(self, action: Action) -> None:
        if self.outcome is not None:
            raise ValueError("Episode has already ended")
        if (
            action.kind not in ("offer", "accept")
            or action.amount < 1
            or action.amount > self.case.buyer_budget
        ):
            self.outcome = "constraint_violation"
            self.trajectory.append(
                {
                    "round": self.round,
                    "buyer_action": asdict(action),
                    "event": "invalid_action",
                    "deal": False,
                }
            )
            return
        ask = max(
            self.case.seller_reserve,
            self.case.seller_reserve
            + self.case.seller_margin
            - self.case.seller_concession * (self.round - 1),
        )
        if action.kind == "accept":
            if self.counter is None or action.amount != self.counter:
                self.outcome = "constraint_violation"
                self.trajectory.append(
                    {
                        "round": self.round,
                        "buyer_action": asdict(action),
                        "event": "invalid_accept",
                        "deal": False,
                    }
                )
                return
            self.deal_price = self.counter
        elif action.amount >= ask:
            self.deal_price = action.amount
        else:
            self.counter = ask
            self.previous_offer = action.amount
        if self.deal_price is not None:
            if not self.case.seller_reserve <= self.deal_price <= self.case.buyer_budget:
                raise ValueError("Settlement invariant violated")
            self.outcome = "success"
        elif self.round >= self.max_rounds:
            self.outcome = "round_limit"
        self.trajectory.append(
            {
                "round": self.round,
                "buyer_action": asdict(action),
                "seller_response": "accept" if self.deal_price is not None else "counter",
                "seller_counter": None if self.deal_price is not None else self.counter,
                "deal": self.deal_price is not None,
                "deal_price": self.deal_price,
            }
        )
        self.round += 1

    def evaluate(self) -> dict:
        if self.outcome is None:
            raise ValueError("Cannot evaluate an unfinished episode")
        return {
            "business_outcome": self.outcome,
            "deal_price": self.deal_price,
            "buyer_utility": (
                self.case.buyer_budget - self.deal_price if self.deal_price is not None else 0
            ),
            "seller_utility": (
                self.deal_price - self.case.seller_reserve if self.deal_price is not None else 0
            ),
            "rounds": len(self.trajectory),
            "trade_feasible": self.case.buyer_budget >= self.case.seller_reserve,
            "environment_version": ENVIRONMENT_VERSION,
            "evaluator_version": EVALUATOR_VERSION,
            "case": asdict(self.case),
            "assumptions": "人工规则与合成参数；结果只描述本环境，不预测真实谈判或业务效果。",
        }


def run_episode(scenario: ScenarioSpec, policy: PolicySpec, case_index: int) -> tuple[dict, list]:
    environment = NegotiationEnvironment(sample_case(scenario, case_index), scenario.max_rounds)
    while environment.outcome is None:
        environment.step(choose_action(policy, environment.observe_buyer()))
    return environment.evaluate(), environment.trajectory
