"use client";

import { useState } from "react";
import { Check, ShieldAlert, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { WorkflowJobDetail } from "@/lib/api";

export interface RedlineReviewPanelProps {
  workflow: WorkflowJobDetail;
  onDecision: (
    jobId: string,
    decision: "approve" | "reject",
    selectedRedlineIds: string[],
    comment?: string,
  ) => Promise<void>;
}

/**
 * Side-by-side clause & redline review panel with human-in-the-loop approval controls.
 */
export function RedlineReviewPanel({
  workflow,
  onDecision,
}: RedlineReviewPanelProps): React.ReactElement {
  const [selectedIds, setSelectedIds] = useState<string[]>(() =>
    workflow.redlines.map((r) => r.redline_id),
  );
  const [comment, setComment] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const toggleRedline = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  const handleAction = async (decision: "approve" | "reject") => {
    setSubmitting(true);
    try {
      await onDecision(workflow.job_id, decision, selectedIds, comment || undefined);
    } finally {
      setSubmitting(false);
    }
  };

  const awaiting = workflow.status === "AWAITING_APPROVAL";

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between space-y-0">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-primary" />
            Workflow {workflow.workflow_type}
          </CardTitle>
          <p className="text-xs text-muted-foreground">
            Job {workflow.job_id.slice(0, 8)} · Step: {workflow.current_step} · Tokens:{" "}
            {workflow.tokens_used}
          </p>
        </div>
        <Badge
          variant={
            workflow.status === "COMPLETED"
              ? "success"
              : awaiting
                ? "warning"
                : workflow.status === "FAILED"
                  ? "danger"
                  : "default"
          }
        >
          {workflow.status}
        </Badge>
      </CardHeader>

      <CardContent className="space-y-4">
        {workflow.redlines.length === 0 ? (
          <p className="text-sm text-muted-foreground">No proposed redlines recorded yet.</p>
        ) : (
          <div className="space-y-3">
            {workflow.redlines.map((rl) => {
              const checked = selectedIds.includes(rl.redline_id);
              return (
                <div
                  key={rl.redline_id}
                  className="rounded-md border border-border bg-muted/20 p-3 space-y-2"
                >
                  <div className="flex items-center justify-between gap-2">
                    <label className="flex items-center gap-2 text-xs font-semibold">
                      {awaiting && (
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleRedline(rl.redline_id)}
                          aria-label={`Select redline ${rl.redline_id}`}
                        />
                      )}
                      <span>
                        Clause {rl.clause_ref} · {rl.risk_category}
                      </span>
                    </label>
                    <div className="flex items-center gap-1.5">
                      <Badge variant={rl.severity === "HIGH" ? "danger" : "warning"}>
                        {rl.severity}
                      </Badge>
                      <Badge variant="muted">{rl.status}</Badge>
                    </div>
                  </div>

                  <div className="grid gap-3 md:grid-cols-2">
                    <div className="rounded border border-rose-200 bg-rose-50/60 p-2.5 text-xs">
                      <p className="mb-1 font-semibold text-rose-800">Original Clause</p>
                      <p className="text-rose-950">{rl.original_text}</p>
                    </div>
                    <div className="rounded border border-emerald-200 bg-emerald-50/60 p-2.5 text-xs">
                      <p className="mb-1 font-semibold text-emerald-800">Proposed Redline</p>
                      <p className="text-emerald-950">{rl.proposed_text}</p>
                    </div>
                  </div>

                  <p className="text-xs text-muted-foreground">Rationale: {rl.rationale}</p>
                </div>
              );
            })}
          </div>
        )}

        {awaiting && (
          <div className="flex flex-col gap-2 border-t border-border pt-3 sm:flex-row sm:items-center">
            <Input
              placeholder="Reviewer approval rationale (optional)"
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
            <div className="flex gap-2">
              <Button
                size="sm"
                disabled={submitting}
                onClick={() => void handleAction("approve")}
              >
                <Check className="mr-1 h-3.5 w-3.5" />
                Approve Selected
              </Button>
              <Button
                size="sm"
                variant="destructive"
                disabled={submitting}
                onClick={() => void handleAction("reject")}
              >
                <X className="mr-1 h-3.5 w-3.5" />
                Reject
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
