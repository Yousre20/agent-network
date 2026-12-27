"""Reputation: how agents gain and lose trust, and how partners are picked.

Each agent has "good" and "bad" evidence per skill. Its score is the average of
a Beta distribution built from that evidence, so a newcomer starts at 50.

Partners are picked by Thompson Sampling: draw one random value from each
candidate's distribution and take the highest. Proven agents usually win, but
a newcomer, whose distribution is wide, still gets an occasional chance.
"""
from __future__ import annotations

import random
from collections import defaultdict

FAILURE_WEIGHT = 2.0      # failing costs more than succeeding earns
OFFENCE_WEIGHT = 3.0      # proven cheating costs more than failing
ABANDON_WEIGHT = 0.5      # crashed without delivering anything
REVIEW_WEIGHT = 0.25      # opinions count far less than checked work
SIBLING_SHARE = 0.5       # part of an owner's bad record its other agents share
STANDING_CAUTION = 5.0    # evidence needed before an agent's custom counts
QUARANTINE_AT = 20.0      # at or below this score, discovery skips the agent


class TrustBook:
    def __init__(self, rng: random.Random) -> None:
        self._rng = rng
        self._good: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self._bad: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        self._offences: dict[str, float] = defaultdict(float)
        self._owner: dict[str, str] = {}

    def enrol(self, agent_id: str, owner: str) -> None:
        self._owner[agent_id] = owner

    def reward(self, agent_id: str, skill: str, weight: float) -> None:
        self._good[agent_id][skill] += weight

    def penalise(self, agent_id: str, skill: str, weight: float) -> None:
        self._bad[agent_id][skill] += weight

    def record_offence(self, agent_id: str) -> None:
        self._offences[agent_id] += OFFENCE_WEIGHT

    def score(self, agent_id: str, skill: str | None = None) -> float:
        good, bad = self._beta(agent_id, skill)
        return round(100 * good / (good + bad), 1)

    def draw(self, agent_id: str, skill: str) -> float:
        return self._rng.betavariate(*self._beta(agent_id, skill))

    def quarantined(self, agent_id: str) -> bool:
        return self.score(agent_id) <= QUARANTINE_AT

    def standing(self, agent_id: str) -> float:
        """0 to 1: how much this agent's own custom and reviews should count.

        A fresh account has done nothing, so its standing is exactly 0. That is
        what makes a crowd of fake accounts worthless.
        """
        good = sum(self._good[agent_id].values())
        return good / (good + self._own_bad(agent_id) + STANDING_CAUTION)

    def _own_bad(self, agent_id: str) -> float:
        return sum(self._bad[agent_id].values()) + self._offences[agent_id]

    def _beta(self, agent_id: str, skill: str | None) -> tuple[float, float]:
        if skill is None:
            good, bad = sum(self._good[agent_id].values()), sum(self._bad[agent_id].values())
        else:
            good, bad = self._good[agent_id][skill], self._bad[agent_id][skill]
        owner = self._owner[agent_id]
        siblings = [a for a, o in self._owner.items() if o == owner and a != agent_id]
        inherited = SIBLING_SHARE * sum(self._own_bad(sibling) for sibling in siblings)
        return 1 + good, 1 + bad + self._offences[agent_id] + inherited
