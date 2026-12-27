"""What happened and why: an append-only log where each entry seals the last."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from .identity import canonical


class Ledger:
    def __init__(self) -> None:
        self.entries: list[dict] = []

    def add(self, kind: str, actor: str, what: str, why: str = "", **data) -> dict:
        entry = {
            "seq": len(self.entries) + 1,
            "time": time.time(),
            "kind": kind,
            "actor": actor,
            "what": what,
            "why": why,
            "data": data,
            "previous": self.entries[-1]["hash"] if self.entries else "start",
        }
        entry["hash"] = self._digest(entry)
        self.entries.append(entry)
        return entry

    def intact(self) -> bool:
        """False if any entry was edited, removed from the middle or reordered."""
        previous = "start"
        for entry in self.entries:
            if entry["previous"] != previous or entry["hash"] != self._digest(entry):
                return False
            previous = entry["hash"]
        return True

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = (json.dumps(entry, ensure_ascii=False) for entry in self.entries)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    @staticmethod
    def _digest(entry: dict) -> str:
        body = {key: value for key, value in entry.items() if key != "hash"}
        return hashlib.sha256(canonical(body)).hexdigest()
