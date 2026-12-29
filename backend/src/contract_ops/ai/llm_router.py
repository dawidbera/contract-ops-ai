"""Multi-provider LLM router supporting OpenAI, Anthropic, Azure OpenAI, and mock."""

from decimal import Decimal
from typing import Any, Literal, cast

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import AzureChatOpenAI, ChatOpenAI
from pydantic import BaseModel, Field

from contract_ops.core.config import Settings


class RedlineProposal(BaseModel):
    """Structured redline recommendation emitted by the legal drafting agent."""

    redline_id: str
    clause_id: str
    clause_ref: str
    severity: Literal["HIGH", "MEDIUM", "LOW"]
    risk_category: str
    original_text: str
    proposed_text: str
    rationale: str
    status: Literal["PROPOSED", "APPROVED", "REJECTED"] = "PROPOSED"


class WorkflowAnalysisOutput(BaseModel):
    """Structured output contract returned by `LLMRouter.analyze_clauses`."""

    summary: str
    redlines: list[RedlineProposal] = Field(default_factory=list)
    provider: str = "mock"
    model: str = "mock-legal-v1"
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: Decimal = Decimal("0.000000")


def _mock_analyze(
    *,
    workflow_type: str,
    anonymized_clauses: list[dict[str, Any]],
    playbook_rules: dict[str, Any],
    precedents: list[str],
    target_language: str | None,
) -> WorkflowAnalysisOutput:
    """Deterministic zero-cost legal analyzer used in `LLM_PROVIDER=mock` mode."""
    redlines: list[RedlineProposal] = []
    cap_months = int(playbook_rules.get("max_liability_cap_months", 12))

    for idx, clause in enumerate(anonymized_clauses, start=1):
        text = str(clause.get("text", ""))
        lower = text.lower()
        clause_id = str(clause.get("clause_id", f"c-{idx}"))
        clause_ref = str(clause.get("clause_ref", f"1.{idx}"))

        if "uncapped" in lower or "unlimited" in lower or "liability" in lower:
            redlines.append(
                RedlineProposal(
                    redline_id=f"rl-{idx}",
                    clause_id=clause_id,
                    clause_ref=clause_ref,
                    severity="HIGH",
                    risk_category="Limitation of Liability",
                    original_text=text,
                    proposed_text=(
                        f"Aggregate liability of either party under this Agreement shall not "
                        f"exceed fees paid or payable during the preceding {cap_months} months."
                    ),
                    rationale=(
                        f"Playbook caps total aggregate liability at {cap_months} months of fees "
                        "to eliminate uncapped balance-sheet exposure."
                    ),
                )
            )
        elif "indemnif" in lower:
            redlines.append(
                RedlineProposal(
                    redline_id=f"rl-{idx}",
                    clause_id=clause_id,
                    clause_ref=clause_ref,
                    severity="MEDIUM",
                    risk_category="Indemnification",
                    original_text=text,
                    proposed_text=(
                        f"{text} Indemnification obligations are conditioned on prompt written "
                        "notice and sole defense control by the indemnifying party."
                    ),
                    rationale="Adds standard procedural safeguards for third-party claims.",
                )
            )

    if (
        not redlines
        and workflow_type in ("playbook_review", "draft_redlines")
        and anonymized_clauses
    ):
        first = anonymized_clauses[0]
        first_text = str(first.get("text", ""))
        redlines.append(
            RedlineProposal(
                redline_id="rl-1",
                clause_id=str(first.get("clause_id", "c-1")),
                clause_ref=str(first.get("clause_ref", "1.1")),
                severity="HIGH",
                risk_category="Compliance & Confidentiality",
                original_text=first_text,
                proposed_text=(
                    f"{first_text} Obligations survive termination for three (3) years and "
                    "require industry-standard encryption at rest."
                ),
                rationale="Enforces explicit survival period and security baseline per playbook.",
            )
        )

    lang_note = f" Target language: {target_language}." if target_language else ""
    summary = (
        f"Completed {workflow_type} across {len(anonymized_clauses)} anonymized clause(s) "
        f"with {len(precedents)} retrieved precedent(s) and {len(redlines)} proposed redline(s)."
        f"{lang_note}"
    )
    in_tok = max(80, sum(len(str(c.get("text", "")).split()) for c in anonymized_clauses) * 2)
    out_tok = max(40, len(redlines) * 45 + 30)
    return WorkflowAnalysisOutput(
        summary=summary,
        redlines=redlines,
        provider="mock",
        model="mock-legal-v1",
        input_tokens=in_tok,
        output_tokens=out_tok,
        estimated_cost_usd=Decimal("0.000000"),
    )


class LLMRouter:
    """Routes legal analysis and drafting to Anthropic, OpenAI, Azure OpenAI, or mock."""

    def __init__(self, settings: Settings) -> None:
        """Initialize the router with configured API keys and defaults.

        Args:
            settings: Application settings containing provider selection and keys.
        """
        self._settings = settings

    def analyze_clauses(
        self,
        *,
        workflow_type: str,
        anonymized_clauses: list[dict[str, Any]],
        playbook_rules: dict[str, Any],
        precedents: list[str],
        provider_override: str | None = None,
        target_language: str | None = None,
    ) -> WorkflowAnalysisOutput:
        """Analyze anonymized contract clauses and emit structured redline proposals.

        Args:
            workflow_type: Requested workflow mode (`playbook_review`, etc.).
            anonymized_clauses: Clauses with PII already masked.
            playbook_rules: Tenant playbook JSON rules.
            precedents: Retrieved precedent excerpts from pgvector.
            provider_override: Optional per-request LLM provider override.
            target_language: Optional target language for contract translation.

        Returns:
            WorkflowAnalysisOutput: Structured summary, redlines, and token telemetry.
        """
        provider = provider_override or self._settings.llm_provider
        if provider == "mock":
            return _mock_analyze(
                workflow_type=workflow_type,
                anonymized_clauses=anonymized_clauses,
                playbook_rules=playbook_rules,
                precedents=precedents,
                target_language=target_language,
            )

        if provider == "anthropic" and self._settings.anthropic_api_key:
            model_name = self._settings.anthropic_model
            llm: Any = ChatAnthropic(
                model=model_name,
                api_key=self._settings.anthropic_api_key,
                temperature=0.0,
            )
        elif provider == "openai" and self._settings.openai_api_key:
            model_name = self._settings.openai_model
            llm = ChatOpenAI(
                model=model_name,
                api_key=self._settings.openai_api_key,
                temperature=0.0,
            )
        elif (
            provider == "azure_openai"
            and self._settings.azure_openai_api_key
            and self._settings.azure_openai_endpoint
        ):
            model_name = self._settings.azure_openai_deployment
            llm = AzureChatOpenAI(
                azure_deployment=model_name,
                azure_endpoint=self._settings.azure_openai_endpoint,
                api_key=self._settings.azure_openai_api_key,
                api_version=self._settings.azure_openai_api_version,
                temperature=0.0,
            )
        else:
            # Fail safely to deterministic offline mode when cloud keys are omitted locally.
            return _mock_analyze(
                workflow_type=workflow_type,
                anonymized_clauses=anonymized_clauses,
                playbook_rules=playbook_rules,
                precedents=precedents,
                target_language=target_language,
            )

        structured_llm = llm.with_structured_output(WorkflowAnalysisOutput)
        sys_msg = SystemMessage(
            content=(
                "You are a senior commercial contracts counsel. Review the anonymized clauses "
                "against the tenant playbook and precedents, and produce structured redline "
                "proposals. Preserve all PII placeholders such as <PERSON_1> verbatim."
            )
        )
        human_msg = HumanMessage(
            content=(
                f"Workflow: {workflow_type}\n"
                f"Target language: {target_language or 'same'}\n"
                f"Playbook rules: {playbook_rules}\n"
                f"Precedents: {precedents}\n"
                f"Clauses: {anonymized_clauses}"
            )
        )
        result = cast(WorkflowAnalysisOutput, structured_llm.invoke([sys_msg, human_msg]))
        result.provider = provider
        result.model = model_name
        return result
