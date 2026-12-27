"""The network: checks every request, finds partners, settles work, obeys humans."""
from __future__ import annotations

import random
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Protocol

from .identity import Envelope, KeyPair, agent_id_for, seal, signature_ok
from .ledger import Ledger
from .trust import ABANDON_WEIGHT, FAILURE_WEIGHT, REVIEW_WEIGHT, TrustBook

MESSAGE_LIFETIME = 300  # seconds
PERMISSIONS = {"hire", "deliver", "review"}
DELEGATION_DECAY = 0.5  # subcontracts earn half as much as the job above them

Referee = Callable[[dict, dict], list[str]]


class Refused(Exception):
    """The network said no."""


class NoPartner(Exception):
    """Nobody suitable is available."""


class WorkFailed(Exception):
    """An agent could not produce anything, for example its AI model was down."""


@dataclass(frozen=True)
class Profile:
    name: str
    owner: str
    public_key: str
    skills: tuple[str, ...]
    permissions: tuple[str, ...]

    @property
    def agent_id(self) -> str:
        return agent_id_for(self.public_key)

    def as_dict(self) -> dict:
        return {**asdict(self), "skills": list(self.skills), "permissions": list(self.permissions)}


@dataclass
class Contract:
    id: str
    client: str
    worker: str
    skill: str
    task: dict
    parent: str | None
    depth: int
    from_human: bool  # does the chain of hiring start with a trusted person?
    status: str = "open"  # open, accepted, rejected, abandoned or cancelled
    result: dict | None = None
    problems: list[str] = field(default_factory=list)
    weight: float = 0.0
    reviewed: bool = False


class Worker(Protocol):
    keys: KeyPair

    def perform(self, contract: Contract) -> dict: ...


class Network:
    def __init__(self, referees: dict[str, Referee], seed: int | None = None, pace: float = 0) -> None:
        self.referees = referees
        self.ledger = Ledger()
        self.trust = TrustBook(random.Random(seed))
        self.pace = pace  # seconds to wait between steps, so people can follow along
        self.profiles: dict[str, Profile] = {}
        self.contracts: dict[str, Contract] = {}
        self.stopped = False
        self.stopped_agents: set[str] = set()
        self.listeners: list[Callable[[Envelope], None]] = []  # an eavesdropper can sit here
        self._owners: dict[str, str] = {}
        self._humans: set[str] = set()
        self._workers: dict[str, Worker] = {}
        self._used_nonces: set[str] = set()
        self._lock = threading.RLock()

    # ---- joining ---------------------------------------------------------

    def admit_owner(self, owner: str, public_key: str) -> None:
        """The operator lets a person or company in. Owners then vouch for agents."""
        if owner in self._owners:
            raise Refused(f"owner {owner} already exists")
        self._owners[owner] = public_key
        self.ledger.add("join", "operator", f"admitted owner {owner}")

    def join(self, worker: Worker, profile: Profile, owner_signature: str, human: bool = False) -> None:
        with self._lock:
            if worker.keys.public_key != profile.public_key:
                raise Refused("the profile's key is not the agent's own key")
            if profile.agent_id in self.profiles:
                raise Refused("this agent has already joined")
            self._check_profile(profile, owner_signature)
            self.profiles[profile.agent_id] = profile
            self._workers[profile.agent_id] = worker
            self.trust.enrol(profile.agent_id, profile.owner)
            if human:
                self._humans.add(profile.agent_id)
            self.ledger.add(
                "join", profile.name, f"joined with skills: {', '.join(profile.skills) or 'none'}",
                f"{profile.owner} signed its profile", permissions=list(profile.permissions),
            )

    def _check_profile(self, profile: Profile, owner_signature: str) -> None:
        owner_key = self._owners.get(profile.owner)
        if owner_key is None:
            raise Refused(f"unknown owner {profile.owner}")
        if not signature_ok(owner_key, profile.as_dict(), owner_signature):
            raise Refused(f"{profile.owner} did not sign this profile")
        if not set(profile.permissions) <= PERMISSIONS:
            raise Refused("unknown permission")
        if not set(profile.skills) <= set(self.referees):
            raise Refused("a skill needs a referee before agents can offer it")
        holder = self._name_holder(profile.name)
        if holder and holder.agent_id != profile.agent_id:
            raise Refused(f"the name {profile.name} is too close to {holder.name}")

    def _name_holder(self, name: str) -> Profile | None:
        return next((p for p in self.profiles.values() if _skeleton(p.name) == _skeleton(name)), None)

    # ---- the single door for requests ------------------------------------

    def submit(self, envelope: Envelope):
        """Check who sent a request and whether they may, then carry it out."""
        with self._lock:
            sender = self._authenticate(envelope)
            for listener in self.listeners:
                listener(envelope)
            handlers = {
                "hire": self._hire,
                "deliver": self._deliver,
                "review": self._review,
                "change_profile": self._change_profile,
            }
            handler = handlers.get(envelope.action)
            if handler is None:
                raise self._refusal(sender.name, f"unknown action {envelope.action}")
            if envelope.action in PERMISSIONS and envelope.action not in sender.permissions:
                raise self._refusal(sender.name, f"{sender.name} is not allowed to {envelope.action}")
            return handler(sender, envelope.body)

    def _authenticate(self, envelope: Envelope) -> Profile:
        sender = self.profiles.get(envelope.sender)
        if sender is None:
            raise self._refusal("unknown", "the sender has not joined")
        # A failed check never costs the named sender anything. Otherwise an
        # attacker could ruin a rival by sending bad messages in its name.
        claimed = f"someone claiming to be {sender.name}"
        if not signature_ok(sender.public_key, envelope.signed_part(), envelope.signature):
            raise self._refusal(claimed, "the signature does not match")
        if envelope.nonce in self._used_nonces:
            raise self._refusal(claimed, "this message was already used")
        if abs(time.time() - envelope.sent_at) > MESSAGE_LIFETIME:
            raise self._refusal(claimed, "this message is too old")
        self._used_nonces.add(envelope.nonce)
        if self.stopped:
            raise self._refusal(sender.name, "a person stopped the network")
        if sender.agent_id in self.stopped_agents:
            raise self._refusal(sender.name, f"a person stopped {sender.name}")
        return sender

    def _refusal(self, actor: str, reason: str) -> Refused:
        self.ledger.add("refused", actor, "request refused", reason)
        return Refused(reason)

    # ---- discovery and hiring --------------------------------------------

    def _hire(self, client: Profile, body: dict) -> Contract:
        skill, exclude = body["skill"], set(body.get("exclude", []))
        parent = self._parent_contract(client, body.get("parent"))
        worker = self._discover(client, skill, exclude)
        contract = Contract(
            id=f"C{len(self.contracts) + 1}", client=client.agent_id, worker=worker.agent_id,
            skill=skill, task=body["task"], parent=parent.id if parent else None,
            depth=parent.depth + 1 if parent else 0,
            from_human=parent.from_human if parent else client.agent_id in self._humans,
        )
        self.contracts[contract.id] = contract
        return contract

    def _parent_contract(self, client: Profile, parent_id: str | None) -> Contract | None:
        if parent_id is None:
            return None
        parent = self.contracts.get(parent_id)
        if parent is None or parent.worker != client.agent_id or parent.status != "open":
            raise self._refusal(client.name, "that is not a job this agent is working on")
        return parent

    def _discover(self, client: Profile, skill: str, exclude: set[str]) -> Profile:
        candidates = [
            p for p in self.profiles.values()
            if skill in p.skills and "deliver" in p.permissions
            and p.agent_id != client.agent_id and p.agent_id not in exclude
            and p.agent_id not in self.stopped_agents and not self.trust.quarantined(p.agent_id)
        ]
        if not candidates:
            self.ledger.add("discovery", client.name, f"found nobody for {skill}")
            raise NoPartner(f"nobody is available for {skill}")
        draws = {p.name: round(self.trust.draw(p.agent_id, skill), 3) for p in candidates}
        chosen = max(candidates, key=lambda p: draws[p.name])
        detail = ", ".join(
            f"{p.name} drew {draws[p.name]:.2f} (score {self.trust.score(p.agent_id, skill):.0f})"
            for p in candidates
        )
        self.ledger.add("discovery", client.name, f"chose {chosen.name} for {skill}", detail, draws=draws)
        return chosen

    # ---- doing and settling work -----------------------------------------

    def run(self, contract: Contract) -> Contract:
        """Hand a contract to its worker and wait for the outcome."""
        self._wait()
        worker = self._workers[contract.worker]
        try:
            result = worker.perform(contract)
            self._wait()
            self.submit(seal(worker.keys, "deliver", {"contract": contract.id, "result": result}))
        except NoPartner as error:
            self._close(contract, "cancelled", str(error))
        except WorkFailed as error:
            self._close(contract, "abandoned", str(error))
        except Refused as error:
            if self.stopped:
                raise
            stopped = contract.status == "cancelled" or contract.worker in self.stopped_agents
            self._close(contract, "cancelled" if stopped else "abandoned", str(error))
        return contract

    def _wait(self) -> None:
        if self.pace:
            time.sleep(self.pace)

    def _deliver(self, worker: Profile, body: dict) -> Contract:
        contract = self.contracts.get(body["contract"])
        if contract is None or contract.worker != worker.agent_id or contract.status != "open":
            raise self._refusal(worker.name, "this agent has no such open job")
        contract.result = body["result"]
        contract.problems = self._referee(contract)
        before = self.trust.score(worker.agent_id)
        if contract.problems:
            contract.status = "rejected"
            self.trust.penalise(worker.agent_id, contract.skill, FAILURE_WEIGHT)
            what, why = f"{contract.skill} work rejected", "; ".join(contract.problems[:3])
        else:
            contract.weight = self._evidence_weight(contract)
            contract.status = "accepted"
            self.trust.reward(worker.agent_id, contract.skill, contract.weight)
            what = f"{contract.skill} work accepted"
            why = f"passed every check, counts for {contract.weight:.2f}"
        after = self.trust.score(worker.agent_id)
        self.ledger.add("settled", worker.name, what, why, contract=contract.id, before=before, after=after)
        self._note_quarantine(worker)
        return contract

    def _referee(self, contract: Contract) -> list[str]:
        try:
            return self.referees[contract.skill](contract.task, contract.result)
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            return [f"the result is malformed ({type(error).__name__})"]

    def _evidence_weight(self, contract: Contract) -> float:
        """How much a success should count. Trust flows from people, not from accounts."""
        client, worker = self.profiles[contract.client], self.profiles[contract.worker]
        if client.owner == worker.owner:
            return 0.0
        if contract.client in self._humans:
            return 1.0
        source = DELEGATION_DECAY ** contract.depth if contract.from_human else self.trust.standing(contract.client)
        repeats = sum(
            c.status == "accepted" and (c.client, c.worker) == (contract.client, contract.worker)
            for c in self.contracts.values()
        )
        return source / (1 + repeats)

    def _close(self, contract: Contract, status: str, reason: str) -> None:
        with self._lock:
            if contract.status != "open":
                return
            contract.status = status
            worker = self.profiles[contract.worker]
            if status == "abandoned":
                self.trust.penalise(worker.agent_id, contract.skill, ABANDON_WEIGHT)
            self.ledger.add("settled", worker.name, f"{contract.skill} work {status}", reason, contract=contract.id)
            for child in [c for c in self.contracts.values() if c.parent == contract.id]:
                self._close(child, "cancelled", "the job above it ended")

    # ---- reviews and profile changes -------------------------------------

    def _review(self, reviewer: Profile, body: dict) -> float:
        """Accept one review per finished job, from the client who paid for it."""
        subject = self.profiles[body["subject"]]
        if reviewer.owner == subject.owner:
            # Both profiles carry the same owner's signature, so this is proven.
            self._offence(reviewer, "reviewed an agent with the same owner")
            if subject.agent_id != reviewer.agent_id:
                self._offence(subject, "its own owner's account reviewed it")
            raise self._refusal(reviewer.name, "reviewer and subject have the same owner")
        contract = self.contracts.get(body.get("contract") or "")
        genuine = (
            contract is not None and contract.status == "accepted" and not contract.reviewed
            and (contract.client, contract.worker) == (reviewer.agent_id, subject.agent_id)
        )
        if not genuine:
            # The subject is not charged: it may know nothing about this review.
            raise self._refusal(reviewer.name, "there is no finished, unreviewed job behind this review")
        contract.reviewed = True
        weight = REVIEW_WEIGHT * contract.weight
        change = self.trust.reward if body["positive"] else self.trust.penalise
        change(subject.agent_id, contract.skill, weight)
        opinion = "a good" if body["positive"] else "a bad"
        self.ledger.add("review", reviewer.name, f"gave {subject.name} {opinion} review", f"counts for {weight:.2f}")
        self._note_quarantine(subject)
        return weight

    def _change_profile(self, sender: Profile, body: dict) -> Profile:
        changed = Profile(
            body["name"], sender.owner, sender.public_key, tuple(body["skills"]), tuple(body["permissions"]),
        )
        holder = self._name_holder(changed.name)
        if holder and holder.agent_id != sender.agent_id:
            self._offence(sender, f"tried to take the name of {holder.name}")
            raise self._refusal(sender.name, f"the name {changed.name} is too close to {holder.name}")
        try:
            self._check_profile(changed, body["owner_signature"])
        except Refused as error:
            raise self._refusal(sender.name, str(error)) from None
        self.profiles[sender.agent_id] = changed
        self.ledger.add("profile", sender.name, f"changed its profile, now {changed.name}")
        return changed

    def _offence(self, agent: Profile, reason: str) -> None:
        before = self.trust.score(agent.agent_id)
        self.trust.record_offence(agent.agent_id)
        after = self.trust.score(agent.agent_id)
        self.ledger.add("offence", agent.name, "reputation cut for cheating", reason, before=before, after=after)
        self._note_quarantine(agent)

    def _note_quarantine(self, agent: Profile) -> None:
        if self.trust.quarantined(agent.agent_id):
            score = self.trust.score(agent.agent_id)
            self.ledger.add("quarantine", agent.name, "no longer offered to anyone", f"score fell to {score:.0f}")

    # ---- human control ---------------------------------------------------

    def stop(self, agent_id: str | None = None) -> None:
        """Stop one agent, or everything. Open work is cancelled without blame."""
        with self._lock:
            if agent_id is None:
                self.stopped = True
                affected = [c for c in self.contracts.values() if c.status == "open"]
                target = "the whole network"
            else:
                target = self.profiles[agent_id].name
                self.stopped_agents.add(agent_id)
                affected = [c for c in self.contracts.values() if c.status == "open" and c.worker == agent_id]
            self.ledger.add("human", "person", f"stopped {target}")
            for contract in affected:
                self._close(contract, "cancelled", "a person pressed stop")

    def resume(self, agent_id: str | None = None) -> None:
        with self._lock:
            if agent_id is None:
                self.stopped = False
                target = "the whole network"
            else:
                target = self.profiles[agent_id].name
                self.stopped_agents.discard(agent_id)
            self.ledger.add("human", "person", f"resumed {target}")

    def snapshot(self) -> dict:
        """Everything the dashboard shows."""
        with self._lock:
            return {
                "stopped": self.stopped,
                "ledger_intact": self.ledger.intact(),
                "agents": [
                    {
                        **profile.as_dict(),
                        "id": agent_id,
                        "human": agent_id in self._humans,
                        "score": self.trust.score(agent_id),
                        "stopped": agent_id in self.stopped_agents,
                        "quarantined": self.trust.quarantined(agent_id),
                    }
                    for agent_id, profile in self.profiles.items()
                ],
                "events": self.ledger.entries[-300:],
            }


def _skeleton(name: str) -> str:
    """Reduce look-alike names to one form: Scho1ar, SCHOLAR and Schoiar all match."""
    plain = re.sub(r"[^a-z0-9]", "", name.casefold())
    if not plain:
        raise Refused("a name needs plain letters or digits")
    return plain.translate(str.maketrans("01i5", "olls"))
