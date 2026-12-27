"""Who is speaking: Ed25519 keys and signed messages.

An agent's id is a hash of its public key, so nobody can claim an id without
holding the matching private key.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


def canonical(value: Any) -> bytes:
    """One exact byte form per value, so both sides sign the same thing."""
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def agent_id_for(public_key: str) -> str:
    return "agent-" + hashlib.sha256(bytes.fromhex(public_key)).hexdigest()[:20]


class KeyPair:
    def __init__(self) -> None:
        self._private = Ed25519PrivateKey.generate()
        self.public_key = self._private.public_key().public_bytes_raw().hex()

    @property
    def agent_id(self) -> str:
        return agent_id_for(self.public_key)

    def sign(self, value: Any) -> str:
        return self._private.sign(canonical(value)).hex()


def signature_ok(public_key: str, value: Any, signature: str) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
        key.verify(bytes.fromhex(signature), canonical(value))
        return True
    except (InvalidSignature, ValueError):
        return False


@dataclass(frozen=True)
class Envelope:
    """A signed request. The nonce makes each one usable only once."""

    sender: str
    action: str
    body: dict
    nonce: str
    sent_at: float
    signature: str

    def signed_part(self) -> dict:
        return {
            "sender": self.sender,
            "action": self.action,
            "body": self.body,
            "nonce": self.nonce,
            "sent_at": self.sent_at,
        }


def seal(keys: KeyPair, action: str, body: dict, claim_id: str | None = None) -> Envelope:
    """Sign a request. `claim_id` lets the impersonation attack lie about the sender."""
    draft = Envelope(claim_id or keys.agent_id, action, body, secrets.token_hex(16), time.time(), "")
    return Envelope(**{**draft.__dict__, "signature": keys.sign(draft.signed_part())})
