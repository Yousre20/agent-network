"""The cast: one person, three honest agents, and a way to add extra ones."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .agents import Member, Person, StudyAgent
from .brain import Brain, RuleBrain
from .identity import KeyPair
from .network import Network, Profile
from .studyguide import REFEREES

MATERIAL = Path(__file__).resolve().parent.parent / "data" / "photosynthesis.md"
TOPIC = "Photosynthesis"


@dataclass
class World:
    network: Network
    owners: dict[str, KeyPair] = field(default_factory=dict)
    members: dict[str, Member] = field(default_factory=dict)

    def add(self, name: str, owner: str, member: Member, skills=(), permissions=(), human: bool = False) -> Member:
        """Admit the owner if new, have it sign the profile, and join."""
        if owner not in self.owners:
            self.owners[owner] = KeyPair()
            self.network.admit_owner(owner, self.owners[owner].public_key)
        profile = Profile(name, owner, member.keys.public_key, tuple(skills), tuple(permissions))
        self.network.join(member, profile, self.owners[owner].sign(profile.as_dict()), human)
        self.members[name] = member
        return member

    def score(self, name: str) -> float:
        return self.network.trust.score(self.members[name].id)

    def request_guide(self):
        return self.members["Maya"].request_guide(TOPIC, MATERIAL.read_text(encoding="utf-8"))


def build_world(seed: int | None = 7, brain: Brain | None = None, pace: float = 0) -> World:
    network = Network(REFEREES, seed, pace)
    brain = brain or RuleBrain()
    world = World(network)
    world.add("Maya", "Maya (teacher)", Person(network), (), ("hire", "review"), human=True)
    world.add("Quill", "Northwind Press", StudyAgent(network, brain), ("write",), ("hire", "deliver", "review"))
    world.add("Scholar", "Amber Library", StudyAgent(network, brain), ("research", "check"), ("deliver",))
    world.add("Sentinel", "Clearview Labs", StudyAgent(network, brain), ("research", "check"), ("deliver",))
    return world
