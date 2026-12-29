"""Unit tests for reversible PII anonymization and multi-provider LLM router."""

from contract_ops.ai.llm_router import LLMRouter
from contract_ops.ai.pii import PIIAnonymizer
from contract_ops.core.config import Settings


def test_pii_anonymizer_masks_and_restores_all_categories() -> None:
    """Verify EMAIL, PHONE, IBAN, TAX_ID, and PERSON entities mask and deanonymize cleanly."""
    source = (
        "Agreement with Contact: John Doe (john.doe@acme.example), "
        "phone +49 30 1234567, IBAN DE89370400440532013000, Tax ID 12-3456789."
    )
    anonymizer = PIIAnonymizer()
    result = anonymizer.anonymize(source)

    assert "john.doe@acme.example" not in result.anonymized_text
    assert "John Doe" not in result.anonymized_text
    assert "DE89370400440532013000" not in result.anonymized_text
    assert "12-3456789" not in result.anonymized_text
    assert "<EMAIL_1>" in result.anonymized_text
    assert "<PERSON_1>" in result.anonymized_text
    assert "<IBAN_1>" in result.anonymized_text
    assert "<TAX_ID_1>" in result.anonymized_text
    assert "<PHONE_1>" in result.anonymized_text
    assert result.total_redacted >= 5

    restored = PIIAnonymizer.deanonymize(result.anonymized_text, result.mapping)
    assert restored == source


def test_llm_router_mock_emits_structured_redlines() -> None:
    """Verify deterministic mock LLM router produces structured liability redlines."""
    router = LLMRouter(Settings(llm_provider="mock"))
    output = router.analyze_clauses(
        workflow_type="playbook_review",
        anonymized_clauses=[
            {
                "clause_id": "c-1",
                "clause_ref": "1.1",
                "text": "Supplier liability shall be uncapped for <PERSON_1>.",
            }
        ],
        playbook_rules={"max_liability_cap_months": 12},
        precedents=["Aggregate liability capped at 12 months fees."],
    )
    assert output.provider == "mock"
    assert len(output.redlines) == 1
    assert output.redlines[0].severity == "HIGH"
    assert "12 months" in output.redlines[0].proposed_text
