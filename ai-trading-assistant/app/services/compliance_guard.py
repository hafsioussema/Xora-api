from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any


class ComplianceGuardService:
    EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
    PHONE_RE = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{2,4}\)?[-.\s]?)\d{3,4}[-.\s]?\d{3,4}\b")
    WALLET_RE = re.compile(r"\b0x[a-fA-F0-9]{40}\b")
    TOKEN_RE = re.compile(r"\b(?:bearer\s+)?eyJ[A-Za-z0-9_\-\.]{10,}\b")

    def classify_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        text = str(payload)
        classes: list[str] = []
        if self.EMAIL_RE.search(text):
            classes.append("pii_email")
        if self.PHONE_RE.search(text):
            classes.append("pii_phone")
        if self.WALLET_RE.search(text):
            classes.append("sensitive_wallet")
        if self.TOKEN_RE.search(text):
            classes.append("secret_token")
        return {
            "classification": "restricted" if classes else "internal",
            "tags": classes,
            "checked_at": datetime.now(timezone.utc).isoformat(),
        }

    def scrub_text(self, value: str) -> str:
        scrubbed = value or ""
        scrubbed = self.EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
        scrubbed = self.PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
        scrubbed = self.WALLET_RE.sub("[REDACTED_WALLET]", scrubbed)
        scrubbed = self.TOKEN_RE.sub("[REDACTED_TOKEN]", scrubbed)
        return scrubbed

    def scrub_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        redacted: dict[str, Any] = {}
        for k, v in payload.items():
            if isinstance(v, str):
                redacted[k] = self.scrub_text(v)
            elif isinstance(v, dict):
                redacted[k] = self.scrub_payload(v)
            elif isinstance(v, list):
                redacted[k] = [self.scrub_payload(x) if isinstance(x, dict) else (self.scrub_text(x) if isinstance(x, str) else x) for x in v]
            else:
                redacted[k] = v
        return redacted

    def hash_record(self, payload: dict[str, Any], previous_hash: str | None = None) -> str:
        source = f"{previous_hash or ''}|{payload}"
        return hashlib.sha256(source.encode("utf-8")).hexdigest()

    def pii_inventory(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "domains": [
                {"field": "chat_history.content", "classification": "restricted", "reason": "may contain free-form user input"},
                {"field": "chat_history.user_id", "classification": "internal", "reason": "user linkage identifier"},
                {"field": "decision_history.recommendation", "classification": "internal", "reason": "model-driven decision artifacts"},
                {"field": "request_traces.correlation_id", "classification": "internal", "reason": "traceability metadata"},
                {"field": "llm_usage_ledger.*", "classification": "internal", "reason": "operational metering"},
            ],
        }
