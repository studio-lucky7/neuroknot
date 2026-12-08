"""Integrity-protected, restart-safe plans bound to a single account and exposure."""

import base64
import binascii
import hashlib
import hmac
import json
import time
from dataclasses import asdict, dataclass
from uuid import uuid4


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


@dataclass(frozen=True)
class Plan:
    account: str
    exposure_id: str
    passage_id: str
    quiz_version: str
    item_ids: tuple[str, ...]
    expires_at: int


class Plans:
    def __init__(self, secret: bytes, ttl_seconds: int = 300):
        if len(secret) < 32 or ttl_seconds not in range(1, 3601):
            raise ValueError("Prediction plan key must have at least 32 bytes and TTL within 1–3600 seconds")
        self.secret = secret
        self.ttl_seconds = ttl_seconds

    def _mac(self, label: bytes, data: bytes) -> str:
        return _encode(hmac.digest(self.secret, label + b"\0" + data, hashlib.sha256))

    def issue(self, user_id: str, quiz: dict) -> str:
        plan = Plan(
            self._mac(b"prediction-account-v1", user_id.encode()),
            str(uuid4()), quiz["passage_id"], quiz["quiz_version"],
            tuple(question["item_id"] for question in quiz["questions"]),
            int(time.time()) + self.ttl_seconds,
        )
        payload = _encode(json.dumps(asdict(plan), separators=(",", ":")).encode())
        return payload + "." + self._mac(b"prediction-plan-v1", payload.encode())

    def read(self, token: str, user_id: str) -> Plan:
        try:
            payload, signature = token.split(".")
            expected = self._mac(b"prediction-plan-v1", payload.encode("ascii"))
            if not hmac.compare_digest(expected, signature):
                raise ValueError
            raw = base64.b64decode(payload + "=" * (-len(payload) % 4), altchars=b"-_", validate=True)
            plan = Plan(**json.loads(raw))
            if not hmac.compare_digest(plan.account, self._mac(b"prediction-account-v1", user_id.encode())):
                raise ValueError
        except (ValueError, TypeError, binascii.Error, UnicodeError) as error:
            raise ValueError("invalid recommendation plan") from error
        return plan
