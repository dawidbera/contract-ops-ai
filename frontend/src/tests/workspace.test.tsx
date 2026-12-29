import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RedlineReviewPanel } from "@/components/RedlineReviewPanel";
import { WorkflowProgressBar } from "@/components/WorkflowProgressBar";
import { WorkflowJobDetail } from "@/lib/api";
import { useWorkflowStreamStore } from "@/store/useWorkflowStreamStore";
import { DEFAULT_TENANT_ID, useWorkspaceStore } from "@/store/useWorkspaceStore";

describe("Zustand workflow stream store", () => {
  beforeEach(() => {
    useWorkflowStreamStore.getState().clearEvents();
    useWorkflowStreamStore.getState().setConnected(false);
    useWorkspaceStore.setState({ tenantId: DEFAULT_TENANT_ID, matters: [], error: null });
  });

  it("tracks WebSocket step progress and SSE RAG tokens/citations", () => {
    const store = useWorkflowStreamStore.getState();
    store.setConnected(true);
    store.pushEvent({
      event: "workflow.step.started",
      tenant_id: DEFAULT_TENANT_ID,
      matter_id: "m-1",
      step: "anonymize_pii",
      status: "RUNNING",
    });
    store.resetRag();
    store.addRagCitation({
      chunk_id: "c-1",
      document_id: "d-1",
      clause_ref: "2.1",
      page_number: 1,
      excerpt: "Liability is capped at twelve months of fees.",
      score: 0.032,
    });
    store.appendRagToken("Liability ");
    store.appendRagToken("is capped.");
    store.setRagStreaming(false);

    const next = useWorkflowStreamStore.getState();
    expect(next.connected).toBe(true);
    expect(next.currentStep).toBe("anonymize_pii");
    expect(next.events).toHaveLength(1);
    expect(next.ragCitations).toHaveLength(1);
    expect(next.ragAnswer).toBe("Liability is capped.");
    expect(next.ragStreaming).toBe(false);
  });

  it("renders WorkflowProgressBar with active pipeline step", () => {
    render(
      <WorkflowProgressBar
        connected={true}
        currentStep="analyze_and_draft"
        currentStatus="RUNNING"
        events={[
          {
            event: "workflow.step.started",
            tenant_id: DEFAULT_TENANT_ID,
            matter_id: "m-1",
            step: "analyze_and_draft",
            status: "RUNNING",
          },
        ]}
      />,
    );
    expect(screen.getByText(/WS Connected/i)).toBeInTheDocument();
    expect(screen.getByText("Analyze & Draft")).toBeInTheDocument();
  });

  it("submits HITL approval from RedlineReviewPanel", async () => {
    const onDecision = vi.fn().mockResolvedValue(undefined);
    const workflow: WorkflowJobDetail = {
      job_id: "job-12345678",
      tenant_id: DEFAULT_TENANT_ID,
      matter_id: "matter-1",
      document_id: "doc-1",
      workflow_type: "playbook_review",
      status: "AWAITING_APPROVAL",
      current_step: "human_approval_gate",
      thread_id: "t:job",
      tokens_used: 180,
      estimated_cost_usd: "0.000000",
      redlines: [
        {
          redline_id: "rl-1",
          clause_id: "c-1",
          clause_ref: "2.1",
          severity: "HIGH",
          risk_category: "Limitation of Liability",
          original_text: "Supplier liability shall be uncapped.",
          proposed_text: "Aggregate liability shall not exceed 12 months fees.",
          rationale: "Playbook caps liability at 12 months.",
          status: "PROPOSED",
        },
      ],
      created_at: "2026-12-28T00:00:00Z",
      updated_at: "2026-12-28T00:00:00Z",
    };

    render(<RedlineReviewPanel workflow={workflow} onDecision={onDecision} />);
    expect(screen.getByText(/Original Clause/i)).toBeInTheDocument();
    expect(screen.getByText(/Proposed Redline/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Approve Selected/i }));
    await waitFor(() => {
      expect(onDecision).toHaveBeenCalledWith("job-12345678", "approve", ["rl-1"], undefined);
    });
  });
});
