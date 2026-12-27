"""The agents: what each does with a job, and how it asks others for help."""
from __future__ import annotations

from .brain import Brain, fill_the_gap
from .identity import KeyPair, seal
from .network import Contract, Network, NoPartner, WorkFailed
from .studyguide import item_problems, key_words, sentences_of


class Member:
    """Anyone with an account: signs requests and can delegate work."""

    def __init__(self, network: Network) -> None:
        self.network = network
        self.keys = KeyPair()

    @property
    def id(self) -> str:
        return self.keys.agent_id

    def send(self, action: str, **body):
        return self.network.submit(seal(self.keys, action, body))

    def delegate(self, skill: str, task: dict, parent: str | None = None, avoid: tuple[str, ...] = ()) -> Contract:
        """Find a partner and get the job done, trying someone else after a failure."""
        exclude = list(avoid)
        while True:
            contract = self.send("hire", skill=skill, task=task, parent=parent, exclude=exclude)
            self.network.run(contract)
            if contract.status == "accepted":
                self.send("review", subject=contract.worker, contract=contract.id, positive=True)
                return contract
            exclude.append(contract.worker)

    def perform(self, contract: Contract) -> dict:
        raise WorkFailed("this account does not take jobs")


class StudyAgent(Member):
    """Does the skills its profile lists. All three honest agents are this class."""

    def __init__(self, network: Network, brain: Brain) -> None:
        super().__init__(network)
        self.brain = brain

    def perform(self, contract: Contract) -> dict:
        jobs = {"research": self._research, "check": self._check, "write": self._write}
        try:
            return jobs[contract.skill](contract)
        except (KeyError, TypeError, ValueError) as error:
            raise WorkFailed(f"could not make sense of the job ({type(error).__name__})") from error

    def _research(self, contract: Contract) -> dict:
        task = contract.task
        sentences = sentences_of(task["material"])
        numbers = self.brain.pick_facts(task["topic"], sentences, task["count"])
        return {"claims": [{"source": n, "text": sentences[n]} for n in numbers]}

    def _check(self, contract: Contract) -> dict:
        items, sentences = contract.task["items"], sentences_of(contract.task["material"])
        doubts = self.brain.doubts(items, sentences)
        findings = []
        for number, item in enumerate(items):
            reasons = item_problems(item, sentences)
            if doubts.get(number):
                reasons.append(doubts[number])
            findings.append({"item": number, "ok": not reasons, "reason": "; ".join(reasons)})
        return {"findings": findings}

    def _write(self, contract: Contract) -> dict:
        """Lead the job: hire a researcher, draft, hire a checker, fix, hand in."""
        task, log = contract.task, self.network.ledger
        name = self.network.profiles[self.id].name
        research = self.delegate("research", task, contract.id)
        claims = research.result["claims"]
        items = self.brain.write_items(task["topic"], claims)
        log.add("work", name, f"drafted {len(items)} quiz items", f"using {self.brain.label}")

        # The researcher may not check a guide built on its own facts.
        check = self.delegate(
            "check", {"material": task["material"], "items": items}, contract.id, avoid=(research.worker,),
        )
        faults = {f["item"]: f["reason"] for f in check.result["findings"] if not f["ok"]}
        for number, reason in faults.items():
            log.add("work", name, f"rewrote item {number + 1}", reason)
        texts = {claim["source"]: claim["text"] for claim in claims}
        items = [self._plain_item(item, texts) if n in faults else item for n, item in enumerate(items)]
        return {"topic": task["topic"], "items": items}

    @staticmethod
    def _plain_item(item: dict, texts: dict[int, str]) -> dict:
        """Replace a faulty item with one taken straight from the source."""
        text = texts[item["source"]]
        answer = item["answer"].lower() if item["answer"].lower() in key_words(text) else max(key_words(text), key=len)
        question = "Fill the gap: " + fill_the_gap(text, answer, every=True)
        return {"source": item["source"], "explanation": text, "question": question, "answer": answer}


class Person(Member):
    """A human who asks for study guides."""

    def request_guide(self, topic: str, material: str, count: int = 6) -> Contract | None:
        try:
            return self.delegate("write", {"topic": topic, "material": material, "count": count})
        except NoPartner:
            return None
