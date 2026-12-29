"""Reversible PII detection and tenant-scoped token vault anonymization."""

import json
import re
from dataclasses import dataclass

import redis

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,28}\b")
_TAX_ID_RE = re.compile(r"\b(?:\d{3}-\d{2}-\d{4}|\d{2}-\d{7}|(?:DE|PL|GB|FR)\d{9,11})\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.-]?\d{3,4}[\s.-]?\d{3,4}(?!\w)"
)
_PERSON_CONTEXT_RE = re.compile(
    r"\b(?:Mr\.|Mrs\.|Ms\.|Dr\.|Signer:|Contact:|Representative:|Attention:|By:)\s*"
    r"([A-Z][a-z]{1,20}(?:\s+[A-Z][a-z]{1,20}){1,2})\b"
)
_PERSON_INLINE_RE = re.compile(
    r"\b([A-Z][a-z]{2,15}\s+[A-Z][a-z]{2,15})(?=\s*\(<EMAIL_|\s*\([A-Za-z0-9._%+-]+@)"
)

# Common capitalized legal terms/entities excluded to prevent false-positive PERSON masking.
_NON_PERSON_TERMS = {
    "Confidential Information",
    "Receiving Party",
    "Disclosing Party",
    "Service Provider",
    "Limitation Liability",
    "Governing Law",
    "Master Services",
    "Data Processing",
    "Effective Date",
    "Intellectual Property",
    "Northstar GmbH",
    "Acme Corp",
}


@dataclass(frozen=True, slots=True)
class AnonymizationResult:
    """Output of PII anonymization containing redacted text and reversible map."""

    anonymized_text: str
    mapping: dict[str, str]
    entity_counts: dict[str, int]

    @property
    def total_redacted(self) -> int:
        """Return total count of PII replacements applied."""
        return sum(self.entity_counts.values())


class PIIAnonymizer:
    """Detects and reversibly masks PII (`EMAIL`, `IBAN`, `TAX_ID`, `PHONE`, `PERSON`)."""

    def anonymize(
        self, text: str, existing_mapping: dict[str, str] | None = None
    ) -> AnonymizationResult:
        """Replace sensitive PII entities in `text` with deterministic indexed tokens.

        Args:
            text: Source legal text potentially containing PII.
            existing_mapping: Optional prior `{placeholder: original}` map to keep
                placeholder numbering consistent across multiple clauses.

        Returns:
            AnonymizationResult: Masked text, bidirectional mapping, and category counts.
        """
        mapping: dict[str, str] = dict(existing_mapping or {})
        reverse: dict[str, str] = {orig: tok for tok, orig in mapping.items()}
        counts: dict[str, int] = {"EMAIL": 0, "IBAN": 0, "TAX_ID": 0, "PHONE": 0, "PERSON": 0}
        counters: dict[str, int] = {
            cat: sum(1 for k in mapping if k.startswith(f"<{cat}_")) for cat in counts
        }

        def _token_for(category: str, value: str) -> str:
            """Return an existing placeholder for `value` or allocate the next index."""
            if value in reverse:
                return reverse[value]
            counters[category] += 1
            placeholder = f"<{category}_{counters[category]}>"
            mapping[placeholder] = value
            reverse[value] = placeholder
            counts[category] += 1
            return placeholder

        # Mask emails before inline person names so _PERSON_INLINE_RE can match (<EMAIL_N>).
        redacted = _EMAIL_RE.sub(lambda m: _token_for("EMAIL", m.group(0)), text)
        redacted = _IBAN_RE.sub(lambda m: _token_for("IBAN", m.group(0)), redacted)
        redacted = _TAX_ID_RE.sub(lambda m: _token_for("TAX_ID", m.group(0)), redacted)
        redacted = _PHONE_RE.sub(lambda m: _token_for("PHONE", m.group(0)), redacted)

        def _replace_context_person(match: re.Match[str]) -> str:
            """Mask person names following honorific or signature labels."""
            full = match.group(0)
            name = match.group(1)
            if name in _NON_PERSON_TERMS:
                return full
            prefix = full[: full.index(name)]
            return f"{prefix}{_token_for('PERSON', name)}"

        redacted = _PERSON_CONTEXT_RE.sub(_replace_context_person, redacted)

        def _replace_inline_person(match: re.Match[str]) -> str:
            """Mask person names immediately preceding an email or <EMAIL_N> token."""
            name = match.group(1)
            if name in _NON_PERSON_TERMS:
                return name
            return _token_for("PERSON", name)

        redacted = _PERSON_INLINE_RE.sub(_replace_inline_person, redacted)
        return AnonymizationResult(
            anonymized_text=redacted,
            mapping=mapping,
            entity_counts=counts,
        )

    @staticmethod
    def deanonymize(text: str, mapping: dict[str, str]) -> str:
        """Restore original PII values from placeholders using the scoped token map.

        Args:
            text: Anonymized text containing `<CATEGORY_N>` tokens.
            mapping: Dictionary mapping placeholders back to original strings.

        Returns:
            str: Restored text.
        """
        restored = text
        for placeholder, original in mapping.items():
            restored = restored.replace(placeholder, original)
        return restored


class PIITokenVault:
    """Tenant- and job-scoped Redis vault storing reversible PII mappings."""

    def __init__(self, redis_url: str, ttl_seconds: int = 7 * 24 * 3600) -> None:
        """Initialize the Redis token vault client.

        Args:
            redis_url: Redis connection URL.
            ttl_seconds: Retention TTL for stored PII token maps.
        """
        self._redis_url = redis_url
        self._ttl_seconds = ttl_seconds

    @staticmethod
    def _key(tenant_id: str, job_id: str) -> str:
        """Build the tenant- and job-scoped Redis key for PII token storage."""
        return f"pii_vault:{tenant_id}:{job_id}"

    def save_mapping(self, *, tenant_id: str, job_id: str, mapping: dict[str, str]) -> None:
        """Persist a PII placeholder mapping strictly scoped to `(tenant_id, job_id)`."""
        client = redis.from_url(self._redis_url, decode_responses=True)
        try:
            client.set(
                self._key(tenant_id, job_id),
                json.dumps(mapping),
                ex=self._ttl_seconds,
            )
        finally:
            client.close()

    def load_mapping(self, *, tenant_id: str, job_id: str) -> dict[str, str]:
        """Load the PII placeholder mapping for `(tenant_id, job_id)`."""
        client = redis.from_url(self._redis_url, decode_responses=True)
        try:
            raw = client.get(self._key(tenant_id, job_id))
            if not raw:
                return {}
            parsed = json.loads(str(raw))
            return {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}
        finally:
            client.close()
