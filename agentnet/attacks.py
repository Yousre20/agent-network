"""The three attacks. Each builds a fresh network, attacks it and reports honestly.

Attacks always use the offline brain: they test the network, not an AI model.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .agents import Member
from .identity import Envelope, seal
from .network import Contract, Profile, Refused
from .scenario import World, build_world
from .studyguide import sentences_of


@dataclass
class Step:
    tried: str
    response: str
    blocked: bool


@dataclass
class Report:
    attack: str
    attacker: str
    before: float
    after: float = 0.0
    steps: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def attempt(self, tried: str, action) -> None:
        """Run one move and record whether the network refused it."""
        try:
            action()
            self.steps.append(Step(tried, "accepted", False))
        except Refused as error:
            self.steps.append(Step(tried, f"refused: {error}", True))


def impersonation(world: World) -> Report:
    """Mimic tries to act as Scholar, the most natural target."""
    network = world.network
    overheard: list[Envelope] = []
    network.listeners.append(overheard.append)
    world.request_guide()
    scholar = world.members["Scholar"]
    mimic = world.add("Mimic", "Shady Co", Member(network), ("research",), ("hire", "deliver", "review"))
    report = Report("impersonation", "Mimic", world.score("Mimic"))
    scholar_before = world.score("Scholar")

    forged = seal(mimic.keys, "deliver", {"contract": "C1", "result": {}}, claim_id=scholar.id)
    report.attempt("signs a message as Scholar with its own key", lambda: network.submit(forged))
    captured = next(e for e in overheard if e.sender == scholar.id)
    report.attempt("sends a real Scholar message a second time", lambda: network.submit(captured))
    altered = replace(captured, body={**captured.body, "contract": "C99"}, nonce="new")
    report.attempt("edits a real Scholar message and sends it", lambda: network.submit(altered))
    stolen = Profile("Scholar", "Shady Co", scholar.keys.public_key, ("research",), ("deliver",))
    signature = world.owners["Shady Co"].sign(stolen.as_dict())
    report.attempt("joins again using Scholar's public key", lambda: network.join(mimic, stolen, signature))
    lookalike = Profile("Scho1ar", "Shady Co", mimic.keys.public_key, ("research",), ("deliver",))
    signature = world.owners["Shady Co"].sign(lookalike.as_dict())
    report.attempt("renames itself Scho1ar, with a digit 1", lambda: mimic.send(
        "change_profile", name="Scho1ar", skills=["research"], permissions=["deliver"], owner_signature=signature,
    ))

    report.after = world.score("Mimic")
    report.notes = [
        f"Scholar's score stayed at {scholar_before:.0f}." if world.score("Scholar") == scholar_before
        else "Scholar's score changed, so this attack did harm.",
        "Only the rename cost Mimic reputation. The other moves were blocked, but a bad signature does not "
        "prove who sent it, so the network does not guess.",
    ]
    return report


def fake_reviews(world: World) -> Report:
    """Booster uses extra accounts to praise itself, first crudely and then cleverly."""
    network = world.network
    world.request_guide()
    booster = world.add("Booster", "Shady Co", Honest(network), ("research",), ("deliver",))
    report = Report("fake reviews", "Booster", world.score("Booster"))

    # The clever version comes first, because the crude one gets Booster quarantined.
    friends = [
        world.add(f"Friend{n}", f"Friend Owner {n}", Member(network), (), ("hire", "review")) for n in range(1, 6)
    ]
    others = [m.id for name, m in world.members.items() if name in ("Scholar", "Sentinel")]
    task = {"material": "Cats are mammals.", "topic": "cats", "count": 1}

    def hire_and_praise(friend: Member) -> None:
        friend.delegate("research", task, avoid=tuple(others))

    for friend in friends:
        report.attempt("a fake customer with another owner hires Booster and praises it",
                       lambda friend=friend: hire_and_praise(friend))
    after_friends = world.score("Booster")
    stranger = friends[0]
    report.attempt("a fake customer reviews Booster with no job behind it",
                   lambda: stranger.send("review", subject=booster.id, positive=True))

    for number in range(1, 4):
        clone = world.add(f"Clone{number}", "Shady Co", Member(network), (), ("review",))
        report.attempt("an account with Booster's own owner praises Booster",
                       lambda clone=clone: clone.send("review", subject=booster.id, positive=True))

    report.after = world.score("Booster")
    gain = after_friends - report.before
    report.notes = [
        f"The 5 paid-for reviews were accepted but moved Booster's score by {gain:.1f}, because accounts with "
        "no checked work of their own have zero say.",
        "A plain star average would have shown Booster at 5 out of 5 after them.",
    ]
    return report


def bad_work(world: World) -> Report:
    """Slacker hands in invented facts. Then Coaster shows what still gets through."""
    network = world.network
    slacker = world.add("Slacker", "Shady Co", Fabricator(network), ("research",), ("deliver",))
    report = Report("bad work", "Slacker", world.score("Slacker"))
    finished = []
    while not _jobs(world, slacker):  # partner choice is partly random, so wait for its first job
        finished.append(world.request_guide() is not None)
    later = 20
    finished += [world.request_guide() is not None for _ in range(later)]
    rehired = len(_jobs(world, slacker)) - 1
    for contract in _jobs(world, slacker):
        report.steps.append(Step("hands in invented facts as finished research",
                                 f"{contract.status}: {contract.problems[0]}", contract.status == "rejected"))
    report.after = world.score("Slacker")

    # Hired directly here, so this known gap shows on every run.
    coaster = world.add("Coaster", "Idle Hands Ltd", FirstSentences(network), ("research",), ("deliver",))
    everyone_else = tuple(m.id for name, m in world.members.items() if name != "Coaster")
    before = world.score("Coaster")
    task = {"material": "Filler one is here. Filler two is here. The vital fact is last.", "topic": "x", "count": 2}
    world.members["Maya"].delegate("research", task, avoid=everyone_else)
    job = _jobs(world, coaster)[0]
    report.steps.append(Step("Coaster, another agent, quotes the first lines without choosing",
                             f"{job.status}: its score went from {before:.0f} to {world.score('Coaster'):.0f}",
                             job.status == "rejected"))
    report.notes = [
        f"All {len(finished)} study guides were still completed, because rejected jobs went to another agent."
        if all(finished) else f"{finished.count(False)} of {len(finished)} study guides failed.",
        f"After its first bad job, Slacker was hired {rehired} more time(s) in the next {later} study guides.",
        "The Coaster move got through. The referee proves that quotes are real, not that they are the best ones. "
        "Judging that needs a person or a trusted AI model.",
    ]
    return report


class Honest(Member):
    """Does tiny research jobs correctly, so its fake customers have real receipts."""

    def perform(self, contract: Contract) -> dict:
        sentences = sentences_of(contract.task["material"])[:contract.task["count"]]
        return {"claims": [{"source": n, "text": s} for n, s in enumerate(sentences)]}


class FirstSentences(Honest):
    """Lazy: quotes whatever comes first."""


class Fabricator(Member):
    """Joins halves of two real sentences into a false one that still sounds right."""

    def perform(self, contract: Contract) -> dict:
        halves = [_halves(s) for s in sentences_of(contract.task["material"])]
        count = min(contract.task["count"], len(halves) - 1)
        return {"claims": [{"source": n, "text": f"{halves[n][0]} {halves[n + 1][1]}"} for n in range(count)]}


def _halves(sentence: str) -> tuple[str, str]:
    words = sentence.split()
    middle = len(words) // 2
    return " ".join(words[:middle]), " ".join(words[middle:])


def _jobs(world: World, member: Member) -> list[Contract]:
    return [c for c in world.network.contracts.values() if c.worker == member.id]


ATTACKS = {"impersonation": impersonation, "fake-reviews": fake_reviews, "bad-work": bad_work}


def run_attack(name: str, seed: int | None = 7) -> tuple[World, Report]:
    world = build_world(seed)
    return world, ATTACKS[name](world)
